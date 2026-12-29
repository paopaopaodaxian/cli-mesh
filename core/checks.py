"""Content-based artifact verification using only the Python standard library."""

from __future__ import annotations

import hashlib
import os
import stat
from typing import Any, Dict, List, Optional


_READ_SIZE = 1024 * 1024


def _resolve_path(item: str, cwd: str) -> str:
    expanded = os.path.expanduser(item)
    if os.path.isabs(expanded):
        return expanded
    return os.path.join(cwd or os.getcwd(), expanded)


def _sha256(path: str) -> Optional[str]:
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            while True:
                chunk = stream.read(_READ_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    except (OSError, ValueError):
        return None


def snapshot(artifacts: List[str], cwd: str) -> Dict[str, Optional[str]]:
    result: Dict[str, Optional[str]] = {}
    for raw in artifacts or []:
        item = str(raw or "").strip()
        if not item:
            continue
        result[item] = _sha256(_resolve_path(item, cwd))
    return result


def verify(
    artifacts: List[str], cwd: str, before: Dict[str, Optional[str]]
) -> Optional[Dict[str, Any]]:
    current = snapshot(artifacts, cwd)
    missing: List[str] = []
    unchanged: List[str] = []
    verified = 0
    checked = 0
    for raw in artifacts or []:
        item = str(raw or "").strip()
        if not item:
            continue
        checked += 1
        current_hash = current.get(item)
        if current_hash is None:
            missing.append(item)
        elif current_hash == (before or {}).get(item):
            unchanged.append(item)
        else:
            verified += 1
    if checked == 0:
        return None
    return {
        "checked": checked,
        "verified": verified,
        "missing": missing,
        "unchanged": unchanged,
    }


def verification_issue(node):
    """Old records only stored this exact verifier error. Never infer from model output."""
    if node.get("status") != "failed":
        return None
    if node.get("verification_issue"):
        return node["verification_issue"]
    if (node.get("reason") == "验收期间声明产物发生变化，需要重新核查"
            and node.get("exit_code") == node.get("verify_exit_code") == 0
            and node.get("verification") == "failed"):
        return {"kind": "artifacts_changed"}


def can_recheck(node):
    check = node.get("artifact_check") or {}
    return bool(verification_issue(node) and node.get("artifacts") and node.get("verify_cmd")
                and node.get("workspace_mode") == "shared" and node.get("exit_code") == 0
                and node.get("verification") == "failed" and node.get("ended_at")
                and not any(node.get(k) for k in ("require_review", "decision", "recheck", "proof_for"))
                and not (node.get("resolution") or {}).get("resolved")
                and not check.get("unchanged") and not check.get("missing")
                and check.get("verified") == len(node["artifacts"]))
