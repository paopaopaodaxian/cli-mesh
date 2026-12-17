"""Isolated local Git copies, immutable patches and guarded application.

No worktrees or refs are added to the source repository. Each run owns a
private clone. This separates working files, not OS permissions.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess

from . import store


def environment():
    # Do not inherit an index, work tree or object store from the caller.
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(cwd, *args, data=None):
    try:
        proc = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
             "-c", "core.quotePath=false", *args], cwd=cwd, capture_output=True,
            input=data, timeout=120, env=dict(environment(), GIT_TERMINAL_PROMPT="0")
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Git 执行失败：{exc}") from exc
    if proc.returncode:
        msg = (proc.stderr or proc.stdout).decode(errors="replace").strip()
        raise ValueError(f"Git {args[0]} 失败：{msg[:600]}")
    return proc.stdout


def baseline(cwd, expected=None, expected_ref=None):
    root = Path(cwd).resolve()
    if root in (store.get_home(), *store.get_home().parents):
        raise ValueError("CLI Mesh 数据目录必须位于源仓库外")
    top = git(root, "rev-parse", "--show-toplevel").decode().rstrip("\n")
    if Path(top).resolve() != root:
        raise ValueError("请指定 Git 仓库根目录")
    sha = git(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    ref = git(root, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
    if expected_ref and ref != expected_ref:
        raise ValueError("源仓库分支已变化，请重新执行并复验")
    if expected and sha != expected:
        raise ValueError("源仓库基线已变更，请重新执行并复验")
    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("源仓库有未提交改动，请先处理后再执行")
    return sha, ref


def validate(spec):
    mode = spec.get("workspace_mode", "shared")
    if mode not in ("shared", "isolated", "integration"):
        raise ValueError("不支持的工作区模式")
    if type(spec.get("require_review", False)) is not bool:
        raise ValueError("require_review 必须为布尔值")
    if mode == "shared":
        return None, None
    if mode == "integration":
        if (not spec["parent_ids"] or spec["cli"] != "shell" or spec["prompt"].strip() != ":"
                or spec["artifacts"] or not (spec.get("verify_cmd") or "").strip()):
            raise ValueError("集中复验需要上游节点、shell、占位命令 : 和验收命令，不接受额外产物")
        spec["require_review"] = True
    else:
        if not spec["artifacts"]:
            raise ValueError("请声明隔离任务要修改的文件")
        for name in spec["artifacts"]:
            p = Path(name)
            if (p.is_absolute() or not p.parts or ".." in p.parts or name.startswith("~")
                    or ".git" in [part.lower() for part in p.parts] or name.strip() != name):
                raise ValueError(f"隔离任务仅接受仓库内相对路径：{name}")
    return baseline(spec["cwd"])


def delivery_dir(key, run_id):
    return store._node_dir(*key) / "deliveries" / store._safe_id(run_id)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def patch(key, node):
    path = delivery_dir(key, node["run_id"]) / "changes.patch"
    if not path.is_file() or path.is_symlink():
        raise ValueError("未找到本轮补丁")
    data = path.read_bytes()
    if not data or digest(data) != node["workspace"].get("patch_sha256"):
        raise ValueError("补丁与已验收版本不一致，请重新复验")
    return data


def _allowed(repo, names):
    for name in names:
        file = repo / name
        if not file.resolve().is_relative_to(repo.resolve()) or file.is_symlink():
            raise ValueError(f"不支持链接或工作区外文件：{name}")


def prepare(key, meta, parents, folder):
    source = Path(meta["cwd"]).resolve()
    mode = meta["workspace_mode"]
    base, ref = baseline(source, meta["base_sha"], meta["base_ref"])
    repo = folder / "repo"
    info = dict(mode=mode, path=str(repo), base_sha=base, base_ref=ref, changed_files=[])
    store.update_node(*key, workspace=info)
    git(folder, "clone", "--local", "--no-hardlinks", "--no-checkout",
        "--single-branch", "--no-tags", "--", str(source), str(repo))
    git(repo, "checkout", "--detach", base)
    git(repo, "remote", "remove", "origin")
    if mode == "isolated":
        _allowed(repo, meta["artifacts"])
        return repo, info
    seen = set()
    for node in parents:
        ws = node.get("workspace") or {}
        if (node["status"] != "done" or ws.get("mode") != "isolated"
                or ws.get("base_sha") != base or ws.get("base_ref") != ref
                or Path(node["cwd"]).resolve() != source):
            raise ValueError("集中复验仅接受同一仓库、同一基线的成功隔离任务")
        files = set(ws["changed_files"])
        overlap = seen & files
        if overlap:
            raise ValueError("上游改动冲突，请拆分后重试：" + "、".join(sorted(overlap)))
        seen.update(files)
        data = patch((*key[:2], node["node_id"]), node)
        git(repo, "apply", "--index", "--whitespace=nowarn", "-", data=data)
    info["changed_files"] = sorted(seen)
    return repo, info


def capture(repo, base, expected):
    """Capture exactly the declared changes, including newly created files."""
    _allowed(repo, expected)
    git(repo, "add", "-A", "--", ".")
    raw = git(repo, "diff", "--cached", "--name-only", "--no-renames", "-z", base)
    names = sorted(name.decode() for name in raw.split(b"\0") if name)
    expected = sorted({str(Path(p)) for p in expected})
    if names != expected or not names:
        extra = sorted(set(names) - set(expected))
        missing = sorted(set(expected) - set(names))
        raise ValueError(f"变更与声明不符，未声明 {extra}，未变更 {missing}")
    if not all((repo / name).is_file() for name in names):
        raise ValueError("隔离任务仅支持新增或修改普通文件")
    data = git(repo, "diff", "--cached", "--no-ext-diff", "--no-textconv",
               "--no-renames", "--binary", "--full-index", base)
    if not data:
        raise ValueError("没有可复验的变更")
    return names, data


def apply_verified(key, node):
    """Apply the exact verified bytes. Never commit, reset or push the user's repo."""
    data = patch(key, node)
    root = Path(node["cwd"]).resolve()
    baseline(root, node["workspace"]["base_sha"], node["workspace"]["base_ref"])
    _allowed(root, node["workspace"]["changed_files"])
    git(root, "apply", "--check", "--whitespace=nowarn", "-", data=data)
    git(root, "apply", "--whitespace=nowarn", "-", data=data)
