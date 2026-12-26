"""Runtime configuration: data directory, host/port and environment overrides.

Nothing in this module hardcodes a machine-specific path. The data directory is
resolved from SPS_DATA_DIR, otherwise from the per-user application-data folder
of the operating system (``%LOCALAPPDATA%`` on Windows).
"""
import os
import sys
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DATA_DIR_NAME = "SmartPolicingSystem"

# Request/inference limits.
MAX_REQUEST_BYTES = 6 * 1024 * 1024        # import files up to ~6 MB
MAX_NARRATIVE_CHARS = 8000
MAX_CHAT_MESSAGE_CHARS = 2000
MAX_IMPORT_ROWS = 5000


def project_root() -> Path:
    """Folder that contains app/, static/, templates/ (the extracted release)."""
    return Path(__file__).resolve().parent.parent


def load_dotenv(path=None):
    """Minimal .env loader (KEY=VALUE lines). Existing environment wins."""
    path = Path(path) if path else project_root() / ".env"
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ and value:
                os.environ[key] = value
    except OSError:
        pass


def default_data_dir() -> Path:
    override = os.environ.get("SPS_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / DATA_DIR_NAME
        return Path.home() / "AppData" / "Local" / DATA_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / DATA_DIR_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / DATA_DIR_NAME


def env_host() -> str:
    return os.environ.get("SPS_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST


def env_port() -> int:
    try:
        port = int(os.environ.get("SPS_PORT", DEFAULT_PORT))
        if 1 <= port <= 65535:
            return port
    except ValueError:
        pass
    return DEFAULT_PORT


def env_ollama_url() -> str:
    return os.environ.get("SPS_OLLAMA_URL", "").strip() or DEFAULT_OLLAMA_URL
