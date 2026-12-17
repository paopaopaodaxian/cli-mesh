"""Run a local review workflow on a disposable repository without any AI CLI."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from core import runner, server, store


def prepare(root: Path) -> Path:
    """Create an isolated example. Use only the bundled shell adapter."""
    os.environ.update(CLI_MESH_HOME=str(root / "mesh"),
                      CLI_MESH_ADAPTERS=str(PROJECT / "config/adapters.json"),
                      CLI_MESH_MAX_CONCURRENT="3", CLI_MESH_DISABLE_AGY_SYNC="1")
    repo = root / "orders"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=CLI Mesh Demo", "-c",
                        "user.email=demo@example.invalid", "-c", "commit.gpgsign=false",
                        "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})

    git("init", "-q", "-b", "main")
    (repo / "export.py").write_text('columns = ["id", "amount"]\n')
    (repo / "labels.py").write_text('headers = ["订单号", "金额"]\n', encoding="utf-8")
    git("add", "export.py", "labels.py")
    git("commit", "-qm", "Initial export")

    store.create_or_get_session("demo", "订单导出 · 审核代码变更", "shell")
    store.create_canvas("demo", "隔离修改与集中验收", canvas_id="orders")
    common = dict(session_id="demo", canvas_id="orders", cli="shell", cwd=str(repo))
    store.create_node(**common, node_id="root", label="为订单导出增加状态列", status="done")
    for node, label, path, content in [
        ("fields", "增加订单状态字段", "export.py", 'columns = ["id", "amount", "status"]'),
        ("labels", "增加中文表头", "labels.py", 'headers = ["订单号", "金额", "状态"]'),
    ]:
        runner.run_node(**common, node_id=node, label=label, parent_ids=["root"],
                        workspace_mode="isolated", artifacts=[path], background=True,
                        prompt=f"echo '{content}' > {path}", verify_cmd=f"test -s {path}")

    review = runner.run_node(
        **common, node_id="check", label="核对导出字段与中文表头", parent_ids=["fields", "labels"],
        workspace_mode="integration", prompt=":",
        verify_cmd="grep -q status export.py && grep -q 状态 labels.py")
    if review["status"] != "review":
        raise RuntimeError(review.get("reason") or "未进入待确认状态，请检查 Git 和 /bin/zsh")
    return repo


def main():
    if not shutil.which("git") or not Path("/bin/zsh").is_file():
        sys.exit("请先安装 Git 和 /bin/zsh。")
    with tempfile.TemporaryDirectory(prefix="cli-mesh-demo-") as directory:
        repo = prepare(Path(directory).resolve())
        with server.create_server("127.0.0.1", 0) as httpd:
            print(f"演示地址 http://127.0.0.1:{httpd.server_port}/", flush=True)
            print("选择「待确认」→「核对导出字段与中文表头」→「查看并确认」。")
            print(f"批准后可在另一终端运行 git -C '{repo}' diff")
            print("按 Ctrl+C 退出并清理演示目录。", flush=True)
            try:
                httpd.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
