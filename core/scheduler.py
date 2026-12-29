"""Local job scheduler. One owner per job, independent of the MCP/HTTP connection.

The scheduling lock serializes admission (including retries and reruns), never
the commands. File descriptors used as concurrency slots die with the owner.
"""
from __future__ import annotations

from contextlib import ExitStack
import fcntl
import os
import subprocess
import sys
import threading
import time
import uuid

from . import control, deepseek_sessions, execution, history, kimi_sessions, runner, store, task_events, workspace


def _lock():
    return store._file_lock(store.get_home() / ".schedule.lock")


def _limit():
    source = "CLI_MESH_MAX_CONCURRENT"
    value = os.environ.get(source)
    if value is None:
        source = store.get_home() / "max_concurrent"
        try:
            value = source.read_text(encoding="utf-8").removesuffix("\n")
        except FileNotFoundError:
            return 3
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"{source} 无法读取：{exc}") from exc
        digits = value[1:] if value[:1] in ("+", "-") else value
        if not digits.isascii() or not digits.isdigit():
            raise ValueError(f"{source} 必须是单个整数")
    try:
        limit = int(value)
    except ValueError:
        raise ValueError(f"{source} 必须是 1 到 32 之间的整数") from None
    if not 1 <= limit <= 32:
        raise ValueError(f"{source} 取值须在 1 到 32 之间")
    return limit


def _slot():
    for i in range(_limit()):
        fp = (store.get_home() / f".slot-{i}").open("a")
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fp.close()
        else:
            return fp
    return None


def _dependencies(key, parents):
    sid, cid, nid = key
    pending, failed, reviews = [], [], []
    for parent in parents:
        if parent == nid:
            raise ValueError("节点不能依赖自己")
        upstream = store.get_node(sid, cid, parent)
        name = upstream.get('label') or parent
        status = upstream['status']
        check = upstream.get('artifact_check') or {}
        if status == 'review':
            reviews.append(name)
        elif status in ('queued', 'running'):
            owner = upstream.get("worker_pid")
            if owner and not store._is_pid_alive(owner):
                store.reap_stale_running_nodes()
                if store.get_node(sid, cid, parent)['status'] == 'failed':
                    failed.append(name)
                    continue
            if not owner and not upstream.get('pid') and status == 'queued':
                raise ValueError(f"上游 {parent} 未提交执行")
            pending.append(name)
        elif (status != 'done' or upstream.get('verification') == 'failed'
              or check.get('missing') or check.get('unchanged')):
            failed.append(name)
    if failed:
        return 'blocked', '上游未通过：' + ', '.join(failed)
    if reviews:
        return 'waiting_review', '等待人工确认：' + '、'.join(reviews)
    if pending:
        return 'queued', '等待上游：' + ', '.join(pending)
    return 'ready', ''


def _conflict(meta):
    if meta.get('workspace_mode', 'shared') != 'shared':
        return ''
    if meta.get('allow_overlap') or not meta.get('artifacts'):
        return ''
    conflicts = store.find_running_artifact_conflicts(meta['artifacts'], meta['cwd'])
    if not conflicts:
        return ''
    return '产物冲突：' + '、'.join(f"{c['file']}（节点 {c['node_id']}）" for c in conflicts)


def _attempt(number, owner):
    return dict(run_id=uuid.uuid4().hex, attempt=number, worker_pid=owner,
                status="queued", reason="等待执行", verification="pending",
                pid=None, exit_code=None, started_at=None, ended_at=None,
                artifact_check=None, verification_issue=None, proof_hashes=None, partial_check=None,
                verify_exit_code=None, timed_out=False,
                duration_sec=None, log_truncated=False, log_pruned=False,
                handoff=None, delivery=None, inputs=[], input_runs={}, workspace=None, decision=None,
                review_hashes={}, recheck=None, resolution=None, executed_command=None, usage=None,
                kimi_session=None, deepseek_session=None)


def _launch(key, meta):
    # Use the installed code directory even when called from another workspace.
    env = dict(os.environ, CLI_MESH_HOME=str(store.get_home()),
               CLI_MESH_ADAPTERS=str(runner.get_adapters_path()))
    proc = subprocess.Popen(
        [sys.executable, "-m", "core.scheduler", *key, meta["run_id"]],
        cwd=runner.PROJECT_ROOT, env=env, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    # A persistent MCP server must also reap the independent child after exit.
    threading.Thread(target=proc.wait, daemon=True).start()
    return store.update_node(*key, worker_pid=proc.pid)


def prepare_spec(spec, requested):
    """Validate and resolve a draft without creating or launching a node."""
    spec["cli"] = control.route(requested, spec["prompt"])
    from . import delivery
    delivery.validate(spec)
    kimi_sessions.validate(spec)
    deepseek_sessions.validate(spec)
    if not isinstance(spec.get('allow_overlap'), bool):
        raise ValueError('allow_overlap 必须为布尔值')
    retries = spec['max_retries']
    if type(retries) is not int or not 0 <= retries <= 2:
        raise ValueError('max_retries 必须为 0、1 或 2')
    if spec.get('verify_cmd') is not None and not isinstance(spec['verify_cmd'], str):
        raise ValueError('verify_cmd 必须是字符串')
    for field in ('parent_ids', 'artifacts'):
        if not isinstance(spec[field], list) or not all(isinstance(v, str) and v.strip() for v in spec[field]):
            raise ValueError(f'{field} 必须是非空字符串组成的列表')
    if not spec['cwd'] or not os.path.isdir(spec['cwd']):
        raise ValueError(f"工作目录不存在：{spec['cwd']}")
    spec['base_sha'], spec['base_ref'] = workspace.validate(spec)
    if len(spec['parent_ids']) != len(set(spec['parent_ids'])):
        raise ValueError('上游节点不能重复')
    adapters = runner.load_adapters()
    _, _, command, default = runner.build_command(spec['cli'], spec['prompt'], spec['cwd'], adapters)
    if spec['timeout'] is None:
        spec['timeout'] = default
    if spec['idle_timeout'] is None:
        spec['idle_timeout'] = runner.get_default_idle_timeout(spec['cli'], adapters)
    if any(type(spec[k]) is not int or spec[k] < 0 for k in ('timeout', 'idle_timeout')):
        raise ValueError('超时时间必须为非负整数')
    return command


def submit(sid, cid, nid, *, background, on_log, spec=None, timeout=None, idle_timeout=None):
    sid = store.resolve_effective_session_id(sid, cid)
    key = (sid, cid, nid or store._gen_id('node'))
    _limit()
    if not isinstance(background, bool):
        raise ValueError('background 必须为布尔值')
    with _lock():
        store.reap_stale_running_nodes()
        meta, inline = _enqueue(key, background, spec, timeout, idle_timeout)
    return work(key, meta['run_id'], on_log, inline=True) if inline else meta


def _rerun_spec(prev):
    spec = {k: prev.get(k) for k in ('cli', 'prompt', 'label', 'parent_ids',
            'cwd', 'artifacts', 'verify_cmd', 'timeout', 'idle_timeout')}
    spec.update(proof_for=prev.get("proof_for"), task_type=prev.get("task_type"), risk_level=prev.get("risk_level"),
                kimi_lane=prev.get('kimi_lane'), kimi_fresh=prev.get('kimi_fresh', False),
                deepseek_lane=prev.get('deepseek_lane'),
                deepseek_fresh=prev.get('deepseek_fresh', False),
                max_retries=prev.get('max_retries', 0), allow_overlap=False,
                workspace_mode=prev.get('workspace_mode','shared'),
                require_review=prev.get('require_review',False))
    return spec


def _enqueue(key, background, spec=None, timeout=None, idle_timeout=None):
    """Caller holds the scheduling lock. Run inline only after releasing it."""
    sid, cid, _ = key
    rerun = spec is None
    attempt = 1
    if rerun:
        prev = store.get_node(*key)
        if prev['status'] == 'review':
            raise ValueError('请先处理本轮人工确认')
        if prev['status'] in ('running', 'queued'):
            raise ValueError('节点已排队或正在运行')
        attempt = int(prev.get('attempt', 1)) + 1
        spec = _rerun_spec(prev)
        if timeout is not None:
            spec['timeout'] = timeout
        if idle_timeout is not None:
            spec['idle_timeout'] = idle_timeout
    requested = (prev.get("requested_cli") or prev["cli"]) if rerun else spec["cli"]
    command = prepare_spec(spec, requested)
    dep, reason = _dependencies(key, spec['parent_ids'])
    if dep == 'ready':
        conflict = _conflict(spec)
        if conflict:
            raise ValueError(conflict)
    if rerun:
        history.archive(*key)
        store.clear_log(*key)
    else:
        store.create_node(sid, cid, node_id=key[2], command=command,
                          batch_fingerprint=spec.get("batch_fingerprint"),
                          **{k: spec[k] for k in ('cli', 'prompt', 'label', 'parent_ids',
                                                  'cwd', 'artifacts', 'layer')})
    fields = _attempt(attempt, os.getpid())
    fields.update(proof_for=spec.get("proof_for"), task_type=spec.get("task_type"), risk_level=spec.get("risk_level"),
                  cli=spec["cli"], requested_cli=requested, fallback_from=None,
                  fallback_reason=None, initial_hashes=None, command=command, retry_index=0, **{k: spec[k] for k in (
        'timeout', 'idle_timeout', 'verify_cmd', 'max_retries', 'allow_overlap',
        'workspace_mode', 'require_review', 'base_sha', 'base_ref', 'kimi_lane', 'kimi_fresh',
        'deepseek_lane', 'deepseek_fresh')})
    if reason:
        fields['reason'] = reason
    if dep == 'blocked':
        fields.update(status='blocked', worker_pid=None, verification='skipped',
                      ended_at=store.utc_now_iso())
    meta = store.update_node(*key, **fields)
    if dep == 'blocked':
        return meta, False
    if background or dep == 'waiting_review':
        try:
            return _launch(key, meta), False
        except Exception as exc:
            _fail(key, exc)
            raise
    return meta, True


def _fail(key, exc):
    return store.update_node(*key, status='failed', reason=f'调度异常：{exc}',
                             verification='skipped', worker_pid=None, pid=None,
                             ended_at=store.utc_now_iso())


def _claim(key, run_id, inline):
    with task_events.subscribe(store._canvas_dir(*key[:2])) as wait:
        return _await_slot(key, run_id, inline, wait)


def _await_slot(key, run_id, inline, wait):
    while True:
        with _lock():
            meta = store.get_node(*key)
            if meta.get('run_id') != run_id or meta.get('worker_pid') != os.getpid():
                raise ValueError('任务已被其他进程接管')
            dep, reason = _dependencies(key, meta['parent_ids'])
            if dep == 'waiting_review' and inline:
                return None, _launch(key, store.update_node(*key, reason=reason))
            if dep == 'ready':
                slot = _slot()
                if slot:
                    locks = ExitStack()
                    locks.enter_context(slot)
                    try:
                        conflict = _conflict(meta)
                        if not conflict:
                            parents = [store.get_node(*key[:2], p) for p in meta['parent_ids']]
                            runs = {n['node_id']: n.get('run_id') for n in parents}
                            cli = meta['cli']
                            lane = None
                            if cli in ('kimi', 'deepseek'):
                                template = runner.load_adapters()[cli]['cmd']
                                reserve = kimi_sessions.reserve if cli == 'kimi' else deepseek_sessions.reserve
                                lane = reserve(locks, key[0], meta, parents, template)
                            if lane is not False:
                                active = store.update_node(*key, status='running', reason='',
                                                           started_at=store.utc_now_iso(), input_runs=runs)
                                return locks, (active, parents, lane)
                            reason = '等待 Kimi 工作线'
                        else:
                            dep, reason = 'blocked', conflict
                    except BaseException:
                        locks.close()
                        raise
                    locks.close()
                else:
                    reason = '等待并发名额'
            if dep == 'blocked':
                return None, store.update_node(*key, status='blocked', reason=reason,
                                              verification='skipped', worker_pid=None,
                                              ended_at=store.utc_now_iso())
            if meta.get('reason') != reason:
                store.update_node(*key, reason=reason)
        if dep in ("waiting_review", "queued"):
            wait(5)  # recovery for interrupted or legacy workers
        else:
            time.sleep(.2)  # global slots can be released by other canvases


def work(key, run_id, on_log=None, inline=False):
    try:
        while True:
            slot, meta = _claim(key, run_id, inline)
            if not slot:
                return meta
            with slot:
                meta, parents, lane = meta
                result = execution.execute(key, meta, on_log, parents, lane)
                with _lock():
                    # Only executed attempts can be handed over. Never route around
                    # a review, a dependency, or a workspace/adapter preflight failure.
                    # Replaying the same unsafe verifier would invalidate the next delivery too.
                    failed = result["status"] == "failed" and not result.get("verification_issue")
                    retry = (failed and not result["timed_out"] and not meta.get("fallback_from")
                             and meta["retry_index"] < meta["max_retries"])
                    fallback = (failed and not retry and meta.get("requested_cli") == "auto"
                                and meta["cli"] == "deepseek" and result["exit_code"] is not None)
                    if not retry and not fallback:
                        done = store.update_node(*key, **result)
                        if lane and done["status"] == "done":
                            try:
                                lane.save(result)
                            except OSError:
                                store.append_log(*key, "[cli-mesh] 会话索引无法保存，下次将新开")
                        return done
                    # Archive the failed attempt without publishing a transient
                    # failure to dependents while retries are still available.
                    history.archive(*key, result=result)
                    store.clear_log(*key)
                    fields = _attempt(meta['attempt'] + 1, os.getpid())
                    if fallback:
                        command = runner.build_command("kimi", meta["prompt"], meta["cwd"])[2]
                        fields.update(cli="kimi", command=command, fallback_from="deepseek",
                                      fallback_reason=result["reason"][:240], reason="等待 Kimi 接手")
                    else:
                        fields.update(retry_index=meta["retry_index"] + 1, reason="等待重试")
                    if result.get("initial_hashes") is not None:
                        fields["initial_hashes"] = result["initial_hashes"]
                    run_id = fields['run_id']
                    store.update_node(*key, **fields)
    except Exception as exc:
        with _lock():
            current = store.get_node(*key)
            if current.get('worker_pid') != os.getpid():
                raise
            return _fail(key, exc)


if __name__ == '__main__':
    work(tuple(sys.argv[1:4]), sys.argv[4])
