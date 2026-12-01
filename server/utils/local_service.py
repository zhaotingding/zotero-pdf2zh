"""Per-user Windows registration and console startup for the local PDF2zh backend."""

import argparse
import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

SERVER = Path(__file__).resolve().parents[1] / "server.py"


def console_python():
    # 虚拟环境的解释器可以是链接，启动时仍须使用该环境里的入口。
    executable = Path(sys.executable).absolute()
    if executable.name.lower() == "pythonw.exe":
        return executable.with_name("python.exe")
    return executable


def registration_file():
    return Path(os.environ["LOCALAPPDATA"]) / "Zotero" / "PDF2zh" / "local-service.json"


def remember_service(server, data_dir, arguments, cwd, desktop=False):
    path = registration_file()
    record = {
        "python": str(console_python()),
        "server": str(Path(server).resolve()),
        "dataDir": str(Path(data_dir).resolve()),
        "cwd": str(Path(cwd).resolve()),
        "arguments": list(arguments),
        "desktop": desktop,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # 读者可能正在点翻译。临时文件与登记文件位于同一目录，替换时不会读到半份 JSON。
    with TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)


def port_in_use():
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", 8890)) == 0


def launch_service(server, data_dir, arguments, cwd, desktop):
    python = console_python()
    prefix = (
        python.parent.parent
        if python.parent.name.lower() == "scripts"
        else python.parent
    )
    env = os.environ.copy()
    env.update(
        {
            "PATH": os.pathsep.join(
                [
                    str(prefix),
                    str(prefix / "Scripts"),
                    str(prefix / "Library" / "bin"),
                    env.get("PATH", ""),
                ]
            ),
            "PYTHONUTF8": "1",
            "ZOTERO_PDF2ZH_DATA_DIR": str(data_dir),
        }
    )
    if desktop:
        env["ZOTERO_PDF2ZH_DESKTOP"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
    else:
        env.pop("ZOTERO_PDF2ZH_DESKTOP", None)
    env.pop("ZOTERO_PDF2ZH_SOURCE_REVISION", None)
    checkout = Path(server).parent.parent
    if (checkout / ".git").exists():
        try:
            env["ZOTERO_PDF2ZH_SOURCE_REVISION"] = subprocess.check_output(
                ["git", "describe", "--always", "--dirty"],
                cwd=checkout,
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 1
    subprocess.Popen(
        [str(python), str(server), *arguments],
        cwd=cwd,
        env=env,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        startupinfo=info,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["register", "start"])
    if parser.parse_args().action == "register":
        path = registration_file()
        if path.is_file():
            try:
                previous = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, UnicodeError):
                previous = {}
            if (
                isinstance(previous, dict)
                and isinstance(previous.get("server"), str)
                and Path(previous["server"]).resolve() == SERVER.resolve()
                and previous.get("cwd")
                and Path(previous["cwd"]).is_dir()
                and isinstance(previous.get("arguments"), list)
                and previous.get("dataDir")
            ):
                remember_service(
                    SERVER,
                    previous["dataDir"],
                    previous["arguments"],
                    previous["cwd"],
                    previous.get("desktop", False),
                )
                return
        # 已装好引擎的 Python 可直接运行；仅装了 Server 的环境沿用其托管引擎。
        args = ["--check_update=False"]
        if importlib.util.find_spec("pdf2zh_next") is not None:
            args.append("--enable_venv=False")
        remember_service(SERVER, SERVER.parent, args, SERVER.parent)
        return
    record = json.loads(registration_file().read_text(encoding="utf-8"))
    if Path(record["server"]).resolve() != SERVER.resolve() or Path(record["python"]) != console_python():
        raise ValueError("本地 PDF2zh 登记位置已改变，请在 Zotero 设置中重新选择服务。")
    if not port_in_use():
        launch_service(
            SERVER,
            record["dataDir"],
            record["arguments"],
            record["cwd"],
            record["desktop"],
        )


if __name__ == "__main__":
    main()
