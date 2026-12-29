"""Per-attempt worker metrics. No LLM calls, no user logs in metering responses."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path

from . import history, native_usage, store
from .native_usage import count


def _wire(sid, cwd, base=None, *, active=False):
    if not re.fullmatch(r"session_[0-9a-f-]{36}", sid):
        return None
    base = Path(base or os.environ.get("CLI_MESH_KIMI_SESSIONS") or Path.home()/".kimi-code/sessions")
    matches = list(base.glob("*/" + sid))
    if len(matches) != 1:
        return None
    folder = matches[0]
    state = json.loads((folder/"state.json").read_text())
    if state.get("id") != sid or not state.get("cwd") or Path(state["cwd"]).resolve() != Path(cwd).resolve():
        return None
    if active and state.get("archived"):
        return None
    return folder / "agents/main/wire.jsonl"


def _stamp(stream, size=None):
    st = os.fstat(stream.fileno())
    size = st.st_size if size is None else size
    if size > st.st_size:
        raise ValueError("Kimi log truncated")
    stream.seek(max(0, size-512))
    return [st.st_dev, st.st_ino, size, hashlib.sha256(stream.read(min(size,512))).hexdigest()]


def _records(stream, start, end, *, answer=False):
    tags = (b"usage.record", b"turn.prompt", b"token_counting.measured")
    if answer:
        tags += (b"context.append_loop_event",)
    stream.seek(start)
    while stream.tell() < end:
        line = stream.readline(end-stream.tell())
        if not line or not line.endswith(b"\n"):
            break
        if not any(t in line for t in tags):
            continue
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(rec, dict):
            yield rec


def _kimi(sid, cwd, base=None, meter=None):
    wire = _wire(sid, cwd, base)
    if not wire:
        return None
    inputs = outputs = cached = context = 0
    models = set()
    prompts = []
    parts, answer = [], ""
    prior = meter.start if meter else None
    with wire.open("rb") as f:
        if prior and _stamp(f, prior[2]) != prior:
            return None
        stamp = _stamp(f)
        for rec in _records(f, prior[2] if prior else 0, stamp[2], answer=meter and meter.strict):
            if rec.get("type") == "token_counting.measured":
                context = count(rec.get("tokens"))
            if rec.get("type") == "turn.prompt":
                prompts.append(rec)
            if meter and meter.strict and rec.get("type") == "context.append_loop_event":
                event = rec.get("event") or {}
                if isinstance(event, dict):
                    part = event.get("part") or {}
                    if event.get("type") == "step.begin":
                        parts, answer = [], ""
                    elif (event.get("type") == "content.part" and isinstance(part, dict)
                          and part.get("type") == "text" and isinstance(part.get("text"), str)):
                        parts.append(part["text"])
                    elif event.get("type") == "step.end" and event.get("finishReason") == "end_turn":
                        answer = "".join(parts)
            u = rec.get("usage")
            if rec.get("type") != "usage.record" or not isinstance(u, dict):
                continue
            cached += count(u.get("inputCacheRead"))
            inputs += count(u.get("inputOther")) + count(u.get("inputCacheCreation"))
            outputs += count(u.get("output"))
            if isinstance(rec.get("model"), str):
                models.add(rec["model"])
    if meter and meter.strict:
        # A footer is a hint only. Match the exact dispatched prompt in the
        # current turn, never bind arbitrary IDs printed in generated text.
        if len(prompts) != 1:
            return None
        turn = prompts[0]
        if not prior and (turn.get("turnId", 0) != 0 or count(turn.get("time")) < meter.started_ms-1000):
            return None
        if turn.get("input") != [{"type": "text", "text": meter.prompt}]:
            return None
    if meter:
        meter.answer = answer
        meter.end = stamp
        meter.context = context
    inputs += cached
    if inputs + outputs:
        return dict(model=", ".join(sorted(models)) or "kimi", source="actual",
                    input_tokens=inputs, output_tokens=outputs, cached_tokens=cached,
                    total_tokens=inputs+outputs)


class Meter:
    def __init__(self, cli, prompt, *, strict=False):
        self.strict = strict
        self.prompt = prompt
        self.started_ms = time.time_ns() // 1_000_000
        self.start = self.end = None
        self.context = 0
        self.mismatch = False
        self.cli = cli
        self.input_bytes = len(prompt.encode())
        self.output_bytes = 0
        self.answer = ""
        self.sid = ""

    def resume(self, sid, cwd):
        try:
            wire = _wire(sid, cwd, active=True)
            if wire:
                with wire.open("rb") as f:
                    self.start = _stamp(f)
                    self.sid = sid
                    return True
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            pass
        return False

    def observe(self, line):
        # Local timing/status text is not generated output. Keep the old
        # per-call estimate when native step usage is unavailable.
        if self.cli == "deepseek" and line.startswith("[DeepSeek] "):
            event = re.match(r"^\[DeepSeek\] \d\d:\d\d:\d\d #\d+ ([\w.:-]+) (调用|成功|失败|未知) (\d+ms|-)", line)
            if event:
                if event[3] != "-":
                    return
                line = "[DeepSeek] " + event[1]
        self.output_bytes += len(line.encode()) + 1
        if self.cli == "kimi" and "session_" in line:
            match = re.search(r'(?:kimi -r |"session_id"\s*:\s*")(session_[0-9a-f-]{36})', line)
            if match:
                if self.start:
                    self.mismatch = match[1] != self.sid
                else:
                    self.sid = match[1]

    def finish(self, cwd):
        if self.cli == "shell":
            return None
        if self.cli == "kimi" and self.sid and not self.mismatch:
            try:
                actual = _kimi(self.sid, cwd, meter=self)
                if actual:
                    return actual
            except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                pass
        # Visible text only. Never combine these estimates with reported usage.
        inp, out = (self.input_bytes+2)//3, (self.output_bytes+2)//3
        return dict(model=self.cli, source="estimated", input_tokens=inp,
                    output_tokens=out, total_tokens=inp+out, cached_tokens=0)


@lru_cache(maxsize=256)
def _historical_kimi(sid, cwd, base):
    # Only immutable, finished attempts with an explicit matching resume ID.
    return _kimi(sid, cwd, base)


def _recover(n):
    if (n.get("usage") or str(n.get("cli", "")).lower() in ("shell", "initiator", "review")
            or n.get("status") not in ("done", "failed", "review")
            or (n.get("node_id") == "root" and not n.get("run_id"))):
        return
    try:
        path = store._node_dir(n["session_id"], n["canvas_id"], n["node_id"])
        if not n.get("current", True):
            path = path / "runs" / store._safe_id(n["run_id"])
        log = path / "output.log"
        if n.get("cli") == "kimi" and n.get("run_id") and not n.get("kimi_session"):
            tail = "\n".join(store._read_tail_lines(log, 15))
            refs = re.findall(r"Resume this session: kimi -r (session_[0-9a-f-]{36})", tail, re.I)
            if refs:
                cwd = (n.get("workspace") or {}).get("path") or n["cwd"]
                n["usage"] = _historical_kimi(refs[-1], cwd, os.getenv("CLI_MESH_KIMI_SESSIONS"))
                if n["usage"]:
                    return
        # Old imported tasks only have a prompt and a partial transcript.
        # Never infer a measured amount from this, or charge an empty root.
        if n.get("prompt") and log.is_file() and log.stat().st_size and not n.get("log_pruned"):
            meter = Meter(n["cli"], n["prompt"])
            meter.output_bytes = log.stat().st_size
            n["usage"] = meter.finish(None)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        pass


def report(sid, cid=None):
    from . import rollup
    detail = store.get_session_detail(sid, include_logs=False, canvas_id=cid)
    if cid and not detail["canvases"]:
        raise FileNotFoundError(f"画布不存在：{cid}")
    runs = []
    for canvas in detail["canvases"]:
        for n in canvas["nodes"]:
            if n.get("cli") == "shell":
                continue
            if n.get("attempt", 1) > 1:
                runs.extend(history.list_runs(sid, canvas["canvas_id"], n["node_id"]))
            else:
                runs.append(n)
    for run in runs:
        _recover(run)
    data = rollup.aggregate(detail["session"].get("initiator"), runs)
    if not cid:
        from . import context
        data["controller_only"] = not detail["canvases"] and "controller_usage" in detail["session"]
        data["controller_usage"] = native_usage.for_session(sid)
        data["context"] = context.report(sid, detail)
    return data
