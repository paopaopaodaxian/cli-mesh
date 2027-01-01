"""Start a loopback-only CLI Mesh dashboard and, on macOS, its floating HUD."""
from contextlib import ExitStack
from datetime import datetime
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.getenv("CLI_MESH_HOME") or "~/.cli-mesh").expanduser().resolve()
PORT = int(os.getenv("CLI_MESH_PORT", "3721"))
if not 1 <= PORT <= 65535:
    raise SystemExit("CLI_MESH_PORT 超出有效范围")
BASE = f"http://127.0.0.1:{PORT}"
FRAME_TEST = "--hud-frame-test" in sys.argv
TEST = FRAME_TEST or os.getenv("CLI_MESH_HUD_SELF_TEST") == "1" or "--hud-self-test" in sys.argv
NO_OPEN = os.getenv("CLI_MESH_NO_OPEN") == "1"
WEB_ONLY = os.getenv("CLI_MESH_WEB_ONLY") == "1" or "--web" in sys.argv


def api(path, *, post=False, timeout=2):
    """Never follow redirects, proxy settings or non-loopback endpoints."""
    client = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        client.request("POST" if post else "GET", path, body=b"{}" if post else None)
        response = client.getresponse()
        if response.status != 200:
            return {}
        payload = json.loads(response.read())
        return payload if isinstance(payload, dict) else {}
    except ConnectionRefusedError:
        return None  # Only a refused connection means that the port is free.
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        client.close()


def same_service(health):
    return (bool(health) and health.get("ok") is True
            and isinstance(health.get("code_mtime"), int)
            and isinstance(health.get("version"), str)
            and health.get("home") == str(HOME))


def idle():
    # Unavailable status, malformed counters and unresolved reviews all veto an upgrade.
    sessions = (api("/api/sessions", timeout=5) or {}).get("sessions")
    if not isinstance(sessions, list):
        return False
    for row in sessions:
        if not isinstance(row, dict) or row.get("status") in ("running", "queued", "review"):
            return False
        if any(row.get(key) != 0 for key in ("running_nodes", "queued_nodes", "review_nodes")):
            return False
        if row.get("status") == "unknown":
            # Old imports can remain unknown indefinitely. Require 30 minutes of silence and
            # explicit zero work counters. Missing or unparseable timestamps remain a veto.
            try:
                updated = datetime.fromisoformat(str(row.get("updated_at")).replace("Z", "+00:00"))
            except ValueError:
                return False
            if updated.tzinfo is None or time.time() - updated.timestamp() < 30 * 60:
                return False
    return (api("/api/reviews") or {}).get("items") == []


def start_server():
    log = HOME / "server.log"
    if log.exists() and log.stat().st_size > 5242880:
        # Keep one previous log without reading it into memory.
        log.replace(HOME / "server.previous.log")
    with log.open("ab") as stream:
        server = subprocess.Popen([
            sys.executable, str(ROOT / "cli_mesh.py"), "serve",
            "--host", "127.0.0.1", "--port", str(PORT)
        ], stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, start_new_session=True)
    for _ in range(40):
        if same_service(api("/api/health", timeout=1)):
            return
        if server.poll() is not None:
            break
        time.sleep(0.15)
    raise SystemExit(f"CLI Mesh 服务启动失败，请检查 {log}")


def ensure_server():
    health = api("/api/health")
    if health is None:
        start_server()
        return True
    if not same_service(health):
        raise SystemExit(f"无法确认 {BASE} 是当前数据目录的 CLI Mesh 服务，已保留原有进程。")
    disk_mtime = max(int(p.stat().st_mtime) for p in (ROOT / "core").glob("*.py"))
    if health["code_mtime"] == disk_mtime:
        return True
    if TEST:
        return False
    # The scheduler uses this same lock before accepting work. Do not wait on a busy scheduler.
    with (HOME / ".schedule.lock").open("a") as schedule:
        try:
            fcntl.flock(schedule, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if not idle() or api("/api/health") != health:
            return False
        if (api("/api/shutdown", post=True) or {}).get("ok") is True:
            for _ in range(25):
                time.sleep(0.15)
                if api("/api/health") is None:
                    start_server()
                    return True
    return False


def build():
    # Build for this Mac's native architecture. No toolchain is needed on subsequent launches.
    source = ROOT / "macos" / "MeshHUD.swift"
    # A Python running under Rosetta reports x86_64 even on Apple Silicon.
    arm = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"],
                         capture_output=True, text=True).stdout.strip() == "1"
    arch = "arm64" if arm else platform.machine()
    deployment = min(14, int(platform.mac_ver()[0].split(".")[0]))
    target = f"{arch}-apple-macos{deployment}.0"
    digest = hashlib.sha256(source.read_bytes() + target.encode()).hexdigest()[:16]
    cache = HOME / "cache" / "macos"
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    binary = cache / f"MeshHUD-{arch}-{digest}"
    if binary.is_file() and os.access(binary, os.X_OK):
        return binary
    # Avoid invoking the developer-tools installation prompt if no toolchain is selected.
    subprocess.run(["/usr/bin/xcode-select", "-p"], stdout=subprocess.DEVNULL, check=True)
    with tempfile.TemporaryDirectory(dir=cache) as work:
        output = Path(work) / "MeshHUD"
        subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "swiftc",
                        "-swift-version", "5", "-target", target, str(source),
                        "-o", str(output)], check=True)
        output.replace(binary)
    return binary


def browser(path="/"):
    if not NO_OPEN and not TEST:
        subprocess.run(["/usr/bin/open", BASE + path], check=True)


def main():
    HOME.mkdir(parents=True, exist_ok=True)
    with ExitStack() as files:
        guard = files.enter_context((HOME / f".launcher-{PORT}.lock").open("a"))
        fcntl.flock(guard, fcntl.LOCK_EX)
        if not ensure_server():
            message = "旧版服务仍有任务或无法确认空闲状态。已保留原进程，请稍后重新打开 CLI Mesh。"
            print(message, file=sys.stderr)
            if TEST:
                raise SystemExit(1)
            if not NO_OPEN:
                subprocess.run(["/usr/bin/osascript", "-e",
                                f'display notification "{message}" with title "CLI Mesh"'], check=False)
            browser()
            return
        if NO_OPEN:
            return
        if WEB_ONLY:
            browser()
            return
        if not TEST:
            # os.execv keeps this lock for the life of the HUD. Closing the HUD never stops the server.
            owner = files.enter_context((HOME / f".hud-{PORT}.lock").open("a"))
            try:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            os.set_inheritable(owner.fileno(), True)
        try:
            binary = build()
            test_args = ["--frame-test" if FRAME_TEST else "--self-test"] if TEST else []
            os.execv(binary, [str(binary), str(PORT)] + test_args)
        except (OSError, subprocess.CalledProcessError) as error:
            if TEST:
                raise
            print(f"无法启动原生悬浮栏，使用浏览器打开 HUD。{error}", file=sys.stderr)
            browser("/hud")


if __name__ == "__main__":
    main()
