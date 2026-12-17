"""Bounded, sanitized previews for simple read-only shell queries."""

import re
import shlex
from pathlib import Path

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[ -/]*[0-~])")
_SK = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{6,}")
_MAX_LINES, _MAX_LEN = 6, 160
_WORDS = ("password", "passwd", "secret", "authorization", "api_key", "api-key",
          "apikey", "access_token", "token", "private_key", "private key", "bearer ")
_PREFIXES = ("AKIA", "ASIA", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_",
             "xoxb-", "xoxp-", "xoxa-", "xoxr-", "xoxs-", "sk_live_", "sk_test_",
             "rk_live_", "rk_test_", "glpat-", "AIza", "pypi-", "ya29.")


def _simple_kind(command: str):
    if not isinstance(command, str) or not command.strip() or "\n" in command or "\r" in command:
        return None
    quote, i = "", 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = ""
            elif quote == '"' and (ch == "`" or (ch == "$" and command[i + 1:i + 2] == "(")):
                return None
        elif ch in "'\"":
            quote = ch
        elif ch == "`" or ch in ";|&<>()" or (ch == "$" and command[i + 1:i + 2] == "("):
            return None
        i += 1
    if quote:
        return None
    try:
        parts = shlex.split(command)
    except ValueError:
        return None
    if not parts:
        return None
    kind = Path(parts[0]).name
    if kind == "git":
        return "git grep" if len(parts) > 1 and parts[1] == "grep" else None
    return kind if kind in ("rg", "grep", "ls") else None


def _sensitive(text: str) -> bool:
    low = text.lower()
    return (any(word in low for word in _WORDS)
            or any(prefix in text for prefix in _PREFIXES)
            or bool(_SK.search(text)) or ("eyJ" in text and "." in text))


class Preview:
    def __init__(self, command: str):
        self._kind = _simple_kind(command)
        self._lines = []
        self._count = 0
        self._truncated = False
        self._in_key = False

    def feed(self, line: str) -> None:
        if self._kind is None:
            return
        self._count += 1
        if len(self._lines) >= _MAX_LINES:
            self._truncated = True
            return
        if len(line) > 4096:
            self._truncated = True
            self._lines.append("[超长行已省略]")
            return
        text = _ANSI.sub("", line.rstrip("\r\n"))
        text = "".join(ch for ch in text if ch.isprintable())
        self._truncated |= len(text) > _MAX_LEN
        upper = text.upper()
        begin = ("BEGIN" in upper and "PRIVATE KEY" in upper) or "PUTTY-USER-KEY-FILE" in upper
        end = "END" in upper and "PRIVATE KEY" in upper
        redact = self._in_key or begin or _sensitive(text)
        if self._in_key and end:
            self._in_key = False
        elif begin:
            self._in_key = not end
        self._lines.append("[REDACTED]" if redact else text[:_MAX_LEN])

    def finish(self, exit_code: int):
        if self._kind is None:
            return None
        if exit_code == 0:
            return {"kind": self._kind, "lines": list(self._lines),
                    "line_count": self._count, "truncated": self._truncated}
        if self._kind != "ls" and exit_code == 1 and self._count == 0:
            return {"kind": self._kind, "lines": [], "line_count": 0,
                    "truncated": False, "no_match": True}
        return None
