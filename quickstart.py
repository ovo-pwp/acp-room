"""Bootstrap a private environment and open a loopback-only ACP Room."""
from __future__ import annotations

import argparse
import asyncio
import errno
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import webbrowser

ROOT = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
HOST = "127.0.0.1"


def dependencies_ready() -> bool:
    return all(importlib.util.find_spec(module) for module in
               ("fastapi", "uvicorn", "websockets", "pydantic", "httpx"))


def bootstrap() -> None:
    """Never install into a global Python or a pre-existing unrelated environment."""
    if sys.version_info < (3, 10):
        raise SystemExit("需要 Python 3.10 或更高版本。Windows 用户也可以直接使用 x64 便携包。")
    portable = ROOT / "runtime" / "python.exe"
    if WINDOWS and portable.is_file() and Path(sys.executable).samefile(portable):
        if not dependencies_ready():
            raise SystemExit("便携包文件不完整，请完整解压 ZIP 后再启动。")
        return
    env = ROOT / ".venv"
    py = env / ("Scripts/python.exe" if WINDOWS else "bin/python")
    if Path(sys.prefix).resolve() != env.resolve():
        if not py.is_file():
            if sys.prefix != sys.base_prefix and dependencies_ready():
                return
            print("首次启动，正在项目目录准备独立 Python 环境…", flush=True)
            subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
        command = [str(py), "-B", "-X", "utf8", str(Path(__file__).resolve()), *sys.argv[1:]]
        if WINDOWS:
            raise SystemExit(subprocess.call(command))
        os.execv(str(py), command)
    if not dependencies_ready():
        print("首次启动需要联网安装依赖，完成后可离线体验。", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                        "-r", str(ROOT / "requirements.txt")], check=True)


def prepare_real(root: Path) -> bool:
    """Create an empty room once. Never enable example clients automatically."""
    config = root / "config.json"
    if config.exists():
        return False
    defaults = json.loads((root / "config.example.json").read_text(encoding="utf-8-sig"))
    initial = {
        "agents": [], "cwd": "./workspace", "channels": [],
        "skills": {"enabled": True, "roots": ["./skills"]},
        "policy": defaults["policy"], "conversation": defaults["conversation"],
        "bench": {"enabled": False}, "agent_memory": {"auto_promote": False},
    }
    (root / "workspace").mkdir(exist_ok=True)
    with config.open("x", encoding="utf-8") as out:
        json.dump(initial, out, indent=2, ensure_ascii=False)
        out.write("\n")
    return True


@contextmanager
def exclusive_room(root: Path):
    """One real quickstart server per directory, even if the port changes."""
    data = root / "data"
    data.mkdir(exist_ok=True)
    with (data / ".quickstart.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if WINDOWS:
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SystemExit("这个目录的真实房间已在运行。请查看已启动的窗口，或先退出旧服务。") from exc
        yield


def bind_local(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        try:
            sock.bind((HOST, port))
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, 10048, 10013):
                raise
            sock.bind((HOST, 0))
            print(f"端口 {port} 已占用，已分配新端口。")
        return sock
    except BaseException:
        sock.close()
        raise


async def serve(app, port: int, browser: bool) -> None:
    import uvicorn

    with bind_local(port) as sock:
        url = f"http://{HOST}:{sock.getsockname()[1]}/"
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started and not task.done():
                await asyncio.sleep(.05)
            if server.started:
                print(f"\n  ACP Room 已就绪    {url}\n  保持此窗口打开。按 Ctrl+C 退出。\n", flush=True)
                if browser:
                    try:
                        await asyncio.to_thread(webbrowser.open, url)
                    except (OSError, webbrowser.Error):
                        print(f"请手动打开浏览器访问 {url}")
            await asyncio.shield(task)
        finally:
            server.should_exit = True
            await task


def main():
    parser = argparse.ArgumentParser(description="ACP Room 本机快速启动，默认使用临时离线演示。")
    parser.add_argument("--real", action="store_true", help="使用本地配置和持久化房间")
    parser.add_argument("--port", type=int, help="指定优先端口")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--check", action="store_true", help="检查运行依赖后退出")
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("端口须在 1 到 65535 之间")
    bootstrap()
    if args.check:
        import fastapi, httpx, pydantic, uvicorn, websockets
        print(f"ACP Room OK | Python {sys.version.split()[0]} | FastAPI {fastapi.__version__}")
        return
    if args.real:
        with exclusive_room(ROOT):
            if prepare_real(ROOT):
                print("已创建空房间和 workspace 工作目录。请在页面中添加已登录的 ACP 助手。")
            else:
                print("使用此目录已有的 config.json，正在连接已启用的助手。")
            from server import app
            asyncio.run(serve(app, args.port or 8770, not args.no_browser))
    else:
        import demo
        with tempfile.TemporaryDirectory(prefix="acp-room-demo-") as folder:
            demo.prepare(Path(folder))
            sys.path.insert(0, folder)
            from server import app
            asyncio.run(serve(demo.demo_app(app), args.port or 8771, not args.no_browser))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("房间已关闭。")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"依赖准备失败（退出码 {exc.returncode}）。请检查网络以及 Python 的 venv 和 pip 组件。") from exc
    except PermissionError as exc:
        raise SystemExit(f"目录或端口不可用。请把整个压缩包解压到可写目录后重试。{exc}") from exc
    except (ImportError, OSError) as exc:
        raise SystemExit(f"启动失败。请检查文件是否完整并重新运行启动脚本。{exc}") from exc
