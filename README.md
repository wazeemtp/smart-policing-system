# Smart Policing System

Local AI crime intelligence and analysis. The app runs on your own computer at
`http://127.0.0.1:8000` and keeps all records in a local database.

This is a student/academic project. It is **not** a certified police system and
is not connected to any police infrastructure. All demo data is synthetic.

## Features

- Incident records with map markers
- Hotspot detection (density clusters or grid) with heatmap overlay
- CSV / JSON import wizard
- AI assistant for summaries and structured extraction (local Ollama, or cloud
  providers like OpenAI, Anthropic, NVIDIA)
- FIR-style draft generation for each incident (academic format, not an
  official FIR)
- CSV / JSON export and database backup

## Requirements

- Windows 10 or 11
- Python 3.11, 3.12 or 3.13 (64-bit) from
  [python.org](https://www.python.org/downloads/windows/)
  During installation, tick **Add python.exe to PATH**.
- Internet connection for the first run (to install Python packages) and later
  for map tiles.
- Optional: [Ollama](https://ollama.com/download) for local AI features.

## Quick start

1. Clone or download this repository.
2. Double-click `START_SMART_POLICING.bat`.
   The first run creates a `.venv` folder and installs the packages, which
   takes one to three minutes. Later runs take a few seconds.
3. Your browser opens `http://127.0.0.1:8000` automatically.

To stop the app, press `Ctrl+C` in the console window or double-click
`STOP_SMART_POLICING.bat`.

See [README_FIRST.txt](README_FIRST.txt) for the full walkthrough, including
Ollama setup, cloud provider configuration, and troubleshooting.

## Project layout

```
app/              Flask application code
config/           configuration files
sample_data/      fictional sample CSV for testing imports
static/           CSS, JS, images
templates/        Jinja2 HTML templates
tests/            automated tests
run.py            app entry point
```

## Running the tests

Double-click `RUN_TESTS.bat`, or from a terminal:

```
.venv\Scripts\python -m pytest
```

## Configuration

Copy `.env.example` to `.env` and uncomment the lines you want to change.
Common settings: port, data folder location, Ollama endpoint, cloud API keys.

Where the data lives:

```
%LOCALAPPDATA%\SmartPolicingSystem\
    smart_policing.db   the database
    secrets.json        API keys (only if you saved one)
    logs\app.log        application log
```

## Third-party notices

See [LICENSES_AND_THIRD_PARTY_NOTICES.txt](LICENSES_AND_THIRD_PARTY_NOTICES.txt).

## Disclaimer

This project is for learning and demonstration. Do not use it to store real
investigative data, personal information about real people, or anything you
would not want sitting in a local SQLite file on an ordinary laptop.
