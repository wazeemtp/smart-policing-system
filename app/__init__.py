"""SMART POLICING SYSTEM - local AI crime intelligence and analysis application."""

APP_NAME = "SMART POLICING SYSTEM"
APP_ID = "smart-policing-system"
APP_VERSION = "1.0.0"


def create_app(config_overrides: dict | None = None):  # -> flask.Flask
    # Imported lazily so that `import app` stays cheap for scripts and tests.
    from .server import create_app as _create_app

    return _create_app(config_overrides)
