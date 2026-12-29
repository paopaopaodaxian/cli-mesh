"""In-memory change evidence for declared artifact paths.

Only the paths declared to :func:`snapshot` are inspected.  The baseline is
content based and lives in memory, so a dirty working tree is handled exactly
like a clean one and unrelated files are never included.
"""

from __future__ import annotations

import difflib
import errno
import hashlib
import os
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


MAX_DIFF_CHARS = 24000
MAX_FILE_BYTES = 1024 * 1024
MAX_HASH_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_PATHS = 256
_CHUNK_SIZE = 64 * 1024

_CREDENTIAL_NAMES = {
    ".env",
    ".envrc",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".htpasswd",
    "credentials",
    "credentials.json",
    "secrets",
    "secrets.json",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
}
_CREDENTIAL_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
_CREDENTIAL_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")
_CREDENTIAL_DIRS = {".ssh", ".aws", ".gnupg", ".kube"}


def _missing() -> Dict[str, Any]:
    return {"kind": "missing", "sha256": None}


def _rejected() -> Dict[str, Any]:
    return {"kind": "rejected", "sha256": None}


def _unreadable() -> Dict[str, Any]:
    return {"kind": "unreadable", "sha256": None}


def _too_large(sha256: Optional[str] = None) -> Dict[str, Any]:
    return {"kind": "too_large", "sha256": sha256}


def _is_credential(rel: str) -> bool:
    parts = [part.lower() for part in rel.split("/") if part]
    if not parts:
        return False
    if any(part in _CREDENTIAL_DIRS for part in parts):
        return True
    name = parts[-1]
    if name == ".env" or name.startswith(".env."):
        return True
    if name in _CREDENTIAL_NAMES:
        return True
    if any(name.startswith(prefix) for prefix in _CREDENTIAL_PREFIXES):
        return True
    if any(name.endswith(suffix) for suffix in _CREDENTIAL_SUFFIXES):
        return True
    return False


def _root(cwd: Any) -> str:
    try:
        raw = os.fspath(cwd)
        if isinstance(raw, bytes):
            raw = os.fsdecode(raw)
        return os.path.realpath(os.path.abspath(raw)) if raw else ""
    except (TypeError, ValueError, OSError):
        return ""


def _normalize(raw: Any) -> Optional[str]:
    try:
        text = os.fspath(raw)
    except TypeError:
        return None
    if isinstance(text, bytes):
        try:
            text = os.fsdecode(text)
        except (UnicodeError, ValueError):
            return None
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text or "\x00" in text:
        return None
    if os.path.isabs(text) or text.startswith("\\"):
        return None
    drive, _ = os.path.splitdrive(text)
    if drive:
        return None
    if ".." in text.split(os.sep):
        return None
    normalized = os.path.normpath(text)
    if normalized in (".", "..") or normalized.startswith(".." + os.sep):
        return None
    if os.path.isabs(normalized):
        return None
    normalized = normalized.replace(os.sep, "/")
    if normalized.startswith("/") or any(part in ("", ".", "..") for part in normalized.split("/")):
        return None
    return normalized


def _safe_target(root: str, rel: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Walk every component without following links; return target or a state."""
    if not root:
        return None, _rejected()
    try:
        root_info = os.lstat(root)
    except FileNotFoundError:
        return None, _missing()
    except OSError:
        return None, _unreadable()
    if not stat.S_ISDIR(root_info.st_mode):
        return None, _rejected()

    parts = rel.split("/")
    current = root
    for part in parts[:-1]:
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return None, _missing()
        except OSError:
            return None, _unreadable()
        if stat.S_ISLNK(info.st_mode):
            return None, _rejected()
        if not stat.S_ISDIR(info.st_mode):
            return None, _rejected()
    target = os.path.join(current, parts[-1])
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return None, _missing()
    except OSError:
        return None, _unreadable()
    if stat.S_ISLNK(info.st_mode):
        return None, _rejected()
    if not stat.S_ISREG(info.st_mode):
        return None, _rejected()
    return target, None


def _inspect(root: str, rel: str, budget: List[int]) -> Dict[str, Any]:
    target, error = _safe_target(root, rel)
    if error is not None:
        return error
    assert target is not None
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return _missing()
    except OSError:
        return _unreadable()
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        return _rejected()
    size = info.st_size
    if size > MAX_HASH_BYTES or size > budget[0]:
        return _too_large()

    fd = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(target, flags)
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            return _rejected()
        size = opened.st_size
        if size > MAX_HASH_BYTES or size > budget[0]:
            return _too_large()
        with os.fdopen(fd, "rb") as stream:
            fd = None
            if size > MAX_FILE_BYTES:
                digest = hashlib.sha256()
                remaining = size
                while remaining > 0:
                    chunk = stream.read(min(_CHUNK_SIZE, remaining + 1))
                    if not chunk:
                        break
                    if len(chunk) > remaining:
                        # The file grew while being hashed.
                        budget[0] -= max(0, remaining)
                        return _too_large()
                    digest.update(chunk)
                    remaining -= len(chunk)
                    budget[0] -= len(chunk)
                    if budget[0] < 0:
                        return _too_large()
                if remaining > 0:
                    return _too_large()
                if stream.read(1):
                    return _too_large()
                return _too_large(digest.hexdigest())
            raw = stream.read(MAX_FILE_BYTES + 1)
        budget[0] -= len(raw)
        if len(raw) > MAX_FILE_BYTES:
            return _too_large()
    except FileNotFoundError:
        return _missing()
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            return _unreadable()
        if exc.errno == errno.ELOOP:
            return _rejected()
        return _unreadable()
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    digest = hashlib.sha256(raw).hexdigest()
    if b"\x00" in raw:
        return {"kind": "file", "sha256": digest, "text": None, "binary": True}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"kind": "file", "sha256": digest, "text": None, "binary": True}
    return {"kind": "file", "sha256": digest, "text": text, "binary": False}


def _display(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    try:
        return str(raw)
    except Exception:
        return ""


def snapshot(cwd: Any, paths: Any) -> Dict[str, Any]:
    """Capture the in-memory content baseline for declared relative paths."""
    root = _root(cwd)
    if isinstance(paths, (str, bytes, os.PathLike)):
        items = [paths]
    else:
        try:
            items = list(paths or [])
        except TypeError:
            items = []

    truncated = len(items) > MAX_PATHS
    entries: List[Dict[str, Any]] = []
    seen = set()
    budget = [MAX_TOTAL_BYTES]
    for raw in items[:MAX_PATHS]:
        display = _display(raw)
        normalized = _normalize(raw)
        key = normalized if normalized is not None else ("invalid", display)
        if key in seen:
            continue
        seen.add(key)
        if normalized is None:
            state = _rejected()
        elif _is_credential(normalized):
            state = _rejected()
        else:
            state = _inspect(root, normalized, budget)
        entries.append({"path": display if normalized is None else normalized,
                        "norm": normalized, "state": state})
    return {"root": root, "entries": entries, "truncated": truncated}


def _make_diff(path: str, old_text: str, new_text: str) -> str:
    # Compare only the two inspected versions, never HEAD or another writer's
    # files. No repository index, hooks, textconv filters or external diff tools.
    # The private temporary directory is removed before returning the receipt.
    label = path.replace("\n", "\\n").replace("\r", "\\r")
    try:
        with tempfile.TemporaryDirectory(prefix="mesh-diff-") as folder:
            for name, text in (("before", old_text), ("after", new_text)):
                (Path(folder) / name).write_bytes(text.encode())
            proc = subprocess.run(
                ["git", "diff", "--no-index", "--no-color", "--no-ext-diff",
                 "--no-textconv", "--", "before", "after"], cwd=folder,
                env={"PATH": os.defpath + os.pathsep + os.environ.get("PATH", ""),
                     "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                     "GIT_CEILING_DIRECTORIES": str(Path(folder).parent.resolve())},
                capture_output=True, timeout=3)
            if proc.returncode == 1:
                _, marker, hunks = proc.stdout.decode().partition("\n@@ ")
                if marker:
                    return f"--- a/{label}\n+++ b/{label}\n@@ " + hunks
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    # Offline systems without Git still receive readable unified text.
    lines = difflib.unified_diff(old_text.splitlines(True), new_text.splitlines(True),
                                 fromfile="a/" + label, tofile="b/" + label)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                   for line in lines)


def _compare(path: str, old: Dict[str, Any], new: Dict[str, Any]) -> Tuple[str, str, bool]:
    """Return (status, complete_diff_piece, truncated)."""
    old_kind = old.get("kind")
    new_kind = new.get("kind")

    if old_kind == "rejected" or new_kind == "rejected":
        return "rejected", "", True
    if old_kind == "unreadable" or new_kind == "unreadable":
        return "unreadable", "", True
    if old_kind == "missing" and new_kind == "missing":
        return "missing", "", False
    old_binary = bool(old.get("binary"))
    new_binary = bool(new.get("binary"))
    old_hash = old.get("sha256") if old_kind in ("file", "too_large") else None
    new_hash = new.get("sha256") if new_kind in ("file", "too_large") else None

    if old_kind == "too_large" or new_kind == "too_large":
        if new_kind == "missing":
            return "deleted", "", True
        if old_kind == "missing":
            return "too_large", "", True
        if old_hash is not None and old_hash == new_hash:
            return "unchanged", "", False
        if old_kind in ("file", "too_large") and new_kind in ("file", "too_large"):
            if old_hash is not None and new_hash is not None:
                return "too_large", "", True
        return "too_large", "", True

    if old_kind == "missing":
        if new_binary:
            return "binary", "", True
        piece = _make_diff(path, "", new.get("text") or "")
        return "added", piece, False
    if new_kind == "missing":
        if old_binary:
            return "binary", "", True
        piece = _make_diff(path, old.get("text") or "", "")
        return "deleted", piece, False

    if old_hash is not None and old_hash == new_hash:
        return "unchanged", "", False
    if old_binary or new_binary:
        return "binary", "", True
    piece = _make_diff(path, old.get("text") or "", new.get("text") or "")
    return "modified", piece, False


def finish(cwd: Any, before: Any) -> Dict[str, Any]:
    """Compare current content against the snapshot and build unified diffs."""
    result: Dict[str, Any] = {"files": [], "diff": "", "truncated": False}
    if not isinstance(before, dict):
        return result
    entries = before.get("entries")
    if not isinstance(entries, list):
        return result

    root = _root(cwd)
    truncated = bool(before.get("truncated"))
    budget = [MAX_TOTAL_BYTES]
    diff_chunks: List[str] = []
    diff_used = 0

    for item in entries:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        if not isinstance(path, str):
            path = str(path) if path is not None else ""
        normalized = item.get("norm")
        old = item.get("state")
        if not isinstance(old, dict):
            old = _missing()

        if not isinstance(normalized, str):
            new = _rejected()
        elif _is_credential(normalized):
            new = _rejected()
        else:
            new = _inspect(root, normalized, budget)

        status, piece, cut = _compare(path, old, new)
        if cut:
            truncated = True
        if piece:
            remaining = MAX_DIFF_CHARS - diff_used
            if remaining <= 0:
                truncated = True
            else:
                if len(piece) > remaining:
                    piece = piece[:remaining]
                    truncated = True
                if piece:
                    diff_chunks.append(piece)
                    diff_used += len(piece)

        old_hash = old.get("sha256") if old.get("kind") in ("file", "too_large") else None
        new_hash = new.get("sha256") if new.get("kind") in ("file", "too_large") else None
        result["files"].append({
            "path": path,
            "status": status,
            "before_sha256": old_hash,
            "after_sha256": new_hash,
        })

    result["diff"] = "".join(diff_chunks)
    result["truncated"] = bool(truncated)
    return result
