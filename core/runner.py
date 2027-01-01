"""CLI Mesh process runner and adapter loader (pure Python standard library)."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from . import store

# Older, already connected MCP clients only watch runner.py and store.py.
# On a live upgrade refresh their dispatch handler before it resolves "auto".
if "run_node" in globals():
    import importlib
    import sys

    _server = sys.modules.get(f"{__package__}.mcp_server")
    if _server and "delivery" not in _server._WATCHED_CORE_FILES:
        for _name in ("native_usage", "usage"):
            _mod = sys.modules.get(f"{__package__}.{_name}")
            if _mod is not None:
                importlib.reload(_mod)
    if _server and "handoff" not in _server._WATCHED_CORE_FILES:
        _handoff = sys.modules.get(f"{__package__}.handoff")
        if _handoff is not None:
            importlib.reload(_handoff)
    if _server and "rollup" not in _server._WATCHED_CORE_FILES:
        for _name in ("context", "rollup"):
            _mod = sys.modules.get(f"{__package__}.{_name}")
            if _mod is not None:
                importlib.reload(_mod)
    if _server and "control" not in _server._WATCHED_CORE_FILES:
        for _name in ("brief", "control", "execution", "scheduler", "mcp_server"):
            _mod = sys.modules.get(f"{__package__}.{_name}")
            if _mod is not None:
                importlib.reload(_mod)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_ADAPTERS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "name": "DeepSeek",
        "color": "#2563eb",
        "cmd": ["dsh", "headless", "--json", "--", "{prompt}"],
        "default_timeout": 1200,
        "default_idle_timeout": 480,
    },
    "kimi": {
        "name": "Kimi Code",
        "color": "#6366f1",
        "cmd": [
            "kimi",
            "-p",
            "{prompt}",
            "--output-format",
            "text",
        ],
        "default_timeout": 1200,
        "default_idle_timeout": 180,
    },
    "agy": {
        "name": "Antigravity",
        "color": "#0ea5e9",
        "cmd": ["agy", "--disable-slash-commands", "--output-format", "text", "-p", "{prompt}"],
        "default_timeout": 1200,
        "default_idle_timeout": 360,
    },
    "codex": {
        "name": "Codex",
        "color": "#10b981",
        "cmd": [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "-s",
            "workspace-write",
            "-C",
            "{cwd}",
            "{prompt}",
        ],
        "default_timeout": 1200,
        "default_idle_timeout": 480,
    },
    "shell": {
        "name": "Shell",
        "color": "#64748b",
        "cmd": [
            "/bin/zsh",
            "-lc",
            "{prompt}",
        ],
        "default_timeout": 600,
        "default_idle_timeout": 120,
    },
}

DEFAULT_DISPLAY_BADGES: Dict[str, Dict[str, Any]] = {
    "Antigravity": {
        "name": "Antigravity",
        "color": "#0ea5e9",
    },
    "subagent:self": {
        "name": "Subagent (Self)",
        "color": "#ec4899",
    },
    "subagent:research": {
        "name": "Subagent (Research)",
        "color": "#14b8a6",
    },
    "subagent:browser": {
        "name": "Subagent (Browser)",
        "color": "#f97316",
    },
}


def get_adapters_path() -> Path:
    env_path = os.environ.get("CLI_MESH_ADAPTERS", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    return PROJECT_ROOT / "config" / "adapters.json"


def load_adapters() -> Dict[str, Dict[str, Any]]:
    path = get_adapters_path()
    if not path.exists():
        return json.loads(json.dumps(DEFAULT_ADAPTERS))
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("adapters"), dict):
            adapters = raw["adapters"]
        elif isinstance(raw, dict):
            adapters = raw
        else:
            return json.loads(json.dumps(DEFAULT_ADAPTERS))
        # Ensure built-in fallback keys exist if missing
        merged = json.loads(json.dumps(DEFAULT_ADAPTERS))
        merged.update(adapters)
        return merged
    except Exception:
        return json.loads(json.dumps(DEFAULT_ADAPTERS))


def load_display_adapters() -> Dict[str, Dict[str, Any]]:
    """Return executable adapters merged with display-only badge colors for the UI."""
    merged = load_adapters()
    badges = json.loads(json.dumps(DEFAULT_DISPLAY_BADGES))
    path = get_adapters_path()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("display_badges"), dict):
                badges.update(raw["display_badges"])
        except Exception:
            pass
    for key, spec in badges.items():
        if key not in merged:
            merged[key] = spec
    return merged


def build_command(
    cli: str,
    prompt: str,
    cwd: str,
    adapters: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[Union[List[str], str], bool, str, int]:
    """Return (popen_args, use_shell, display_command, default_timeout)."""
    table = adapters if adapters is not None else load_adapters()
    if cli not in table:
        raise ValueError(f"Unknown CLI adapter: {cli!r}. Available: {sorted(table)}")
    spec = table[cli]
    template = spec.get("cmd")
    default_timeout = int(spec.get("default_timeout", 300))

    def _subst(text: str) -> str:
        return re.sub(
            r"\{prompt\}|\{cwd\}",
            lambda m: prompt if m.group(0) == "{prompt}" else cwd,
            text,
        )

    if isinstance(template, list):
        argv = [_subst(str(part)) for part in template]
        local_bins = {("kimi", "kimi"): ".kimi-code/bin/kimi",
                      ("deepseek", "dsh"): ".local/bin/dsh",
                      ("agy", "agy"): ".local/bin/agy"}
        if argv and (cli, argv[0]) in local_bins and not shutil.which(argv[0]):
            local = Path.home() / local_bins[cli, argv[0]]
            if local.is_file() and os.access(local, os.X_OK):
                argv[0] = str(local)
        display = " ".join(shlex.quote(a) for a in argv)
        return argv, False, display, default_timeout
    if isinstance(template, str):
        cmd_str = _subst(template)
        return cmd_str, True, cmd_str, default_timeout
    raise ValueError(f"Invalid cmd template for adapter {cli!r}")


def _terminate_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def get_default_idle_timeout(
    cli: str,
    adapters: Optional[Dict[str, Dict[str, Any]]] = None,
) -> int:
    table = adapters if adapters is not None else load_adapters()
    spec = table.get(cli, {})
    return int(spec.get("default_idle_timeout", 180))


def _run_process(
    session_id: str,
    canvas_id: str,
    node_id: str,
    popen_args: Union[List[str], str],
    use_shell: bool,
    cwd: str,
    timeout: Optional[int] = None,
    idle_timeout: Optional[int] = None,
    on_log: Optional[Callable[[str], None]] = None,
    artifacts: Optional[List[str]] = None,
    env: Optional[Dict[str,str]] = None,
    filter_line: Optional[Callable[[str], Optional[str]]] = None,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    last_activity = t0
    activity_lock = threading.Lock()
    stop_event = threading.Event()
    timed_out = False
    timeout_reason = ""
    watchdog: Optional[threading.Thread] = None
    proc: Optional[subprocess.Popen] = None

    def _latest_artifact_mtime() -> float:
        if not artifacts:
            return 0.0
        latest = 0.0
        base = Path(cwd) if cwd else Path.cwd()
        for raw in artifacts:
            if not raw:
                continue
            p = Path(raw)
            if not p.is_absolute():
                p = base / p
            try:
                if p.exists():
                    mt = p.stat().st_mtime
                    if mt > latest:
                        latest = mt
            except OSError:
                continue
        return latest

    last_artifact_mtime = _latest_artifact_mtime()
    extended_logged = False
    hard_cap_sec = max((timeout or 0) * 3, 3600)

    def _watchdog() -> None:
        nonlocal timed_out, timeout_reason, last_activity, last_artifact_mtime, extended_logged
        while not stop_event.wait(0.5):
            now = time.monotonic()
            with activity_lock:
                idle_sec = now - last_activity
            total_sec = now - t0
            if idle_timeout is not None and idle_timeout > 0 and idle_sec >= idle_timeout:
                cur_mtime = _latest_artifact_mtime()
                if cur_mtime > last_artifact_mtime:
                    last_artifact_mtime = cur_mtime
                    with activity_lock:
                        last_activity = now
                    continue
                timed_out = True
                timeout_reason = f"idle for {idle_timeout}s with no output"
                if proc is not None:
                    _terminate_process_group(proc)
                return
            if timeout is not None and timeout > 0 and total_sec >= timeout:
                if idle_timeout is not None and idle_timeout > 0 and total_sec < hard_cap_sec:
                    cur_mtime = _latest_artifact_mtime()
                    if cur_mtime > last_artifact_mtime:
                        last_artifact_mtime = cur_mtime
                        with activity_lock:
                            last_activity = now
                        idle_sec = 0.0
                    if idle_sec < min(idle_timeout, 120):
                        if not extended_logged:
                            extended_logged = True
                            store.append_log(
                                session_id,
                                canvas_id,
                                node_id,
                                f"[cli-mesh] 已运行 {int(total_sec)}s（超过软上限 {timeout}s），但检测到仍在持续输出，自动延期不中断",
                            )
                        continue
                timed_out = True
                timeout_reason = f"total runtime exceeded {timeout}s"
                if proc is not None:
                    _terminate_process_group(proc)
                return

    try:
        proc = subprocess.Popen(
            popen_args,
            shell=use_shell,
            env=env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        store.update_node(session_id, canvas_id, node_id, pid=proc.pid)
        if (timeout is not None and timeout > 0) or (
            idle_timeout is not None and idle_timeout > 0
        ):
            watchdog = threading.Thread(target=_watchdog, daemon=True)
            watchdog.start()

        assert proc.stdout is not None
        for raw_line in proc.stdout:
            with activity_lock:
                last_activity = time.monotonic()
            line = raw_line.rstrip("\r\n")
            if filter_line:
                line = filter_line(line)
                if line is None:
                    continue
            store.append_log(session_id, canvas_id, node_id, line)
            if on_log is not None:
                try:
                    on_log(line)
                except Exception:
                    pass
        proc.wait()
        exit_code = proc.returncode
    except FileNotFoundError as exc:
        msg = f"[cli-mesh] Executable not found: {exc}"
        store.append_log(session_id, canvas_id, node_id, msg)
        if on_log is not None:
            on_log(msg)
        exit_code = 127
    except Exception as exc:
        msg = f"[cli-mesh] Execution error: {exc}"
        store.append_log(session_id, canvas_id, node_id, msg)
        if on_log is not None:
            on_log(msg)
        exit_code = 1
    finally:
        stop_event.set()
        if proc is not None:
            if proc.poll() is None:
                _terminate_process_group(proc)
                proc.wait()
            if proc.stdout:
                proc.stdout.close()
        if watchdog is not None:
            watchdog.join(timeout=2)

    if timed_out:
        detail = timeout_reason or f"after {timeout}s"
        msg = f"[cli-mesh] Process timed out ({detail}) and was terminated."
        store.append_log(session_id, canvas_id, node_id, msg)
        if on_log is not None:
            try:
                on_log(msg)
            except Exception:
                pass
        if exit_code == 0:
            exit_code = 124

    duration = round(time.monotonic() - t0, 3)
    return {
        "exit_code": exit_code,
        "duration_sec": duration,
        "timed_out": timed_out,
        "reason": ("执行超时：" + timeout_reason if timed_out else
                   f"进程退出码 {exit_code}" if exit_code else ""),
    }


def run_node(
    session_id: str,
    canvas_id: str,
    cli: str,
    label: str,
    prompt: str,
    parent_ids: Optional[List[str]] = None,
    cwd: Optional[str] = None,
    layer: Optional[int] = None,
    node_id: Optional[str] = None,
    artifacts: Optional[List[str]] = None,
    timeout: Optional[int] = None,
    idle_timeout: Optional[int] = None,
    on_log: Optional[Callable[[str], None]] = None,
    allow_overlap: bool = False,
    background: bool = False,
    max_retries: int = 0,
    verify_cmd: Optional[str] = None,
    workspace_mode: str = "shared",
    require_review: bool = False,
    kimi_lane: Optional[str] = None,
    kimi_fresh: bool = False,
    deepseek_lane: Optional[str] = None,
    deepseek_fresh: bool = False,
    steps: Optional[List[str]] = None,
    task_type: Optional[str] = None,
    risk_level: Optional[str] = None,
    _proof_for: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    from . import control, scheduler

    if steps is not None:
        prompt = control.goal_prompt(cli, prompt, steps)
    return scheduler.submit(
        session_id, canvas_id, node_id, background=background, on_log=on_log,
        spec=dict(cli=cli, proof_for=_proof_for, task_type=task_type, risk_level=risk_level, label=label, prompt=prompt, parent_ids=parent_ids or [],
                  cwd=os.path.abspath(os.path.expanduser(cwd or os.getcwd())), layer=layer,
                  artifacts=artifacts or [], timeout=timeout, idle_timeout=idle_timeout,
                  allow_overlap=allow_overlap, max_retries=max_retries, verify_cmd=verify_cmd,
                  workspace_mode=workspace_mode, require_review=require_review,
                  kimi_lane=kimi_lane, kimi_fresh=kimi_fresh,
                  deepseek_lane=deepseek_lane, deepseek_fresh=deepseek_fresh),
    )


def rerun_node(
    session_id: str,
    canvas_id: str,
    node_id: str,
    timeout: Optional[int] = None,
    idle_timeout: Optional[int] = None,
    on_log: Optional[Callable[[str], None]] = None,
    blocking: bool = False,
) -> Dict[str, Any]:
    from . import scheduler

    return scheduler.submit(
        session_id, canvas_id, node_id, background=not blocking, on_log=on_log,
        timeout=timeout, idle_timeout=idle_timeout,
    )
