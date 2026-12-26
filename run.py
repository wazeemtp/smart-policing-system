"""SMART POLICING SYSTEM launcher.

Usage (normally called by START_SMART_POLICING.bat):
    python run.py                 start the server and open the browser
    python run.py --no-browser    start without opening a browser
    python run.py --port 8010     use a different port
    python run.py --stop          stop a running instance started from this computer
    python run.py --check         check the environment and database, then exit
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MIN_PY = (3, 11)


def fail(message: str, code: int = 1) -> NoReturn:
    print("\n[ERROR] " + message, file=sys.stderr)
    sys.exit(code)


if sys.version_info < MIN_PY:
    fail(f"Python {MIN_PY[0]}.{MIN_PY[1]} or newer is required; this is {sys.version.split()[0]}.")

try:
    from app import APP_ID, APP_NAME, APP_VERSION  # noqa: E402
    from app.config import default_data_dir, env_host, env_port, load_dotenv  # noqa: E402
except ImportError as exc:  # pragma: no cover
    fail(f"Could not load the application package: {exc}. Run INSTALL_DEPENDENCIES.bat first.")


def probe_health(host: str, port: int, timeout: float = 1.5) -> dict | None:
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data if data.get("app_id") == APP_ID else {"foreign": True}
    except (urllib.error.URLError, OSError, ValueError):
        return None


def port_in_use(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        if s.connect_ex((probe_host, port)) == 0:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def runtime_file(data_dir: Path | str) -> Path:
    return Path(data_dir) / "runtime.json"


def open_browser_later(url: str, delay: float = 1.2) -> None:
    def _open() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url, new=2)
        except Exception:  # noqa: BLE001
            print(f"Could not open a browser automatically. Open {url} manually.")
    threading.Thread(target=_open, daemon=True).start()


def stop_instance(data_dir: Path | str) -> int:
    path = runtime_file(data_dir)
    if not path.exists():
        print("No running instance was recorded.")
        return 0
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("Runtime file is unreadable; nothing stopped.")
        return 1
    health = probe_health(info.get("host", "127.0.0.1"), int(info.get("port", 8000)))
    if not health or health.get("foreign") or health.get("pid") != info.get("pid"):
        print("The recorded instance is not running.")
        path.unlink(missing_ok=True)
        return 0
    import signal
    try:
        os.kill(int(info["pid"]), signal.SIGTERM)
    except OSError as exc:
        print(f"Could not stop process {info['pid']}: {exc}")
        return 1
    path.unlink(missing_ok=True)
    print(f"Stopped {APP_NAME} (process {info['pid']}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION}")
    parser.add_argument("--host", default=None, help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="port (default 8000)")
    parser.add_argument("--data-dir", default=None, help="data directory (default: per-user app-data folder)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--stop", action="store_true", help="stop a running instance")
    parser.add_argument("--check", action="store_true", help="verify environment and database, then exit")
    args = parser.parse_args(argv)

    if args.data_dir:
        os.environ["SPS_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    data_dir = default_data_dir()
    if args.host:
        os.environ["SPS_HOST"] = args.host
    host = env_host()
    port = args.port or env_port()

    if args.stop:
        return stop_instance(data_dir)

    try:
        import waitress  # noqa: F401

        from app.server import create_app
    except ImportError as exc:
        fail(f"A required package is missing ({exc.name}). Run INSTALL_DEPENDENCIES.bat.")

    try:
        app = create_app({"DATA_DIR": data_dir})
    except Exception as exc:  # noqa: BLE001
        fail(f"Could not initialise the application or database in {data_dir}: {exc}")

    if args.check:
        from app.db import Database
        db = Database(Path(data_dir) / "smart_policing.db")
        print(f"{APP_NAME} {APP_VERSION}: Python {sys.version.split()[0]}, data dir {data_dir}, "
              f"schema v{db.schema_version()}, integrity {'ok' if db.integrity_ok() else 'FAILED'}.")
        return 0

    chosen = None
    for candidate in range(port, port + 11):
        if not port_in_use(host, candidate):
            chosen = candidate
            break
        health = probe_health(host, candidate)
        if health and not health.get("foreign"):
            url = f"http://127.0.0.1:{candidate}/"
            print(f"{APP_NAME} is already running at {url}")
            if not args.no_browser:
                webbrowser.open(url, new=2)
            return 0
        print(f"Port {candidate} is in use by another program; trying the next port...")
    if chosen is None:
        fail(f"No free port found between {port} and {port + 10}. Close other programs or use --port.")

    url_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{url_host}:{chosen}/"
    runtime_file(data_dir).write_text(json.dumps({"pid": os.getpid(), "host": host, "port": chosen}),
                                      encoding="utf-8")
    print("=" * 64)
    print(f"  {APP_NAME} {APP_VERSION}")
    print(f"  Open in your browser:  {url}")
    print(f"  Data folder:           {data_dir}")
    print("  Stop the server:       press Ctrl+C in this window (or close it)")
    print("=" * 64, flush=True)
    if not args.no_browser:
        open_browser_later(url)

    from waitress import serve
    try:
        serve(app, host=host, port=chosen, threads=8, channel_timeout=300, ident=APP_NAME,
              clear_untrusted_proxy_headers=True)
    except OSError as exc:
        fail(f"The server could not start on {host}:{chosen}: {exc}")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            info = json.loads(runtime_file(data_dir).read_text(encoding="utf-8"))
            if info.get("pid") == os.getpid():
                runtime_file(data_dir).unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        print("Server stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
