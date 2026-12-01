"""Start the local Zotero PDF2zh service using this project's Conda runtime."""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "server"))
from utils.local_service import launch_service, port_in_use, remember_service


def main():
    parser = argparse.ArgumentParser(
        description="启动当前源码目录的 Zotero PDF2zh 翻译服务"
    )
    parser.add_argument(
        "--data-dir", type=Path, help="包含 config 和 translated 的服务数据目录"
    )
    parser.add_argument(
        "--register-only", action="store_true", help="为 Zotero 登记实际安装位置后退出"
    )
    args = parser.parse_args()
    server_dir = ROOT / "server"
    arguments = [
        "--host=127.0.0.1",
        "--port=8890",
        "--enable_venv=False",
        "--check_update=False",
    ]
    data_dir = Path(
        args.data_dir or os.environ.get("ZOTERO_PDF2ZH_DATA_DIR", server_dir)
    ).resolve()
    if args.register_only:
        remember_service(
            server_dir / "server.py", data_dir, arguments, server_dir, desktop=True
        )
        return 0
    if port_in_use():
        from tkinter import Tk, messagebox

        window = Tk()
        window.withdraw()
        window.attributes("-topmost", True)
        try:
            messagebox.showinfo(
                "Zotero PDF2zh", "本机 8890 端口已在使用。", parent=window
            )
        finally:
            window.destroy()
        return 1
    launch_service(
        server_dir / "server.py", data_dir, arguments, server_dir, desktop=True
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
