SMART POLICING SYSTEM - README FIRST
====================================
Local AI crime intelligence and analysis. The app runs on this computer at
http://127.0.0.1:8000 and keeps all records in a local database.
It is not a certified police system and is not connected to any police infrastructure.


1. EXTRACT
----------
Right-click "SMART POLICING SYSTEM.zip" > Extract All... and choose a folder
you can write to, for example Documents or Desktop. Folder names with spaces
are fine. Do not run the app from inside the ZIP window.


2. REQUIREMENTS
---------------
- Windows 10 or 11.
- Python 3.11, 3.12 or 3.13 (64-bit) from https://www.python.org/downloads/windows/
  During installation, tick "Add python.exe to PATH" and keep "py launcher" selected.
- An internet connection for the first start, so Python packages can be
  downloaded, and later for the map background tiles.
- Optional: Ollama (https://ollama.com/download) for local AI features.
  Without it, everything except the AI features works.


3. START
--------
Double-click START_SMART_POLICING.bat.
The first start creates a private ".venv" folder and installs the packages,
which takes one to three minutes. Later starts take a few seconds.
Your browser opens http://127.0.0.1:8000 automatically. If it does not, open
that address yourself. If port 8000 is taken, the window shows the port in use
(8001, 8002, ...). Starting the app a second time just opens the running copy.
Keep the black window open while you use the app.


4. START OLLAMA ON WINDOWS
--------------------------
After installation, Ollama usually runs in the background (llama icon in the
taskbar tray). If it is not running, start "Ollama" from the Start menu, or
open Command Prompt and run:
    ollama serve


5. CHECK THAT OLLAMA IS RUNNING
-------------------------------
In Command Prompt:
    ollama list
or open http://127.0.0.1:11434 in a browser ("Ollama is running").
In the app, the status pill at the top right shows "LOCAL" and the model,
or a clear message such as "Ollama unreachable - AI off".


6. INSTALL A MODEL (IF NONE IS INSTALLED)
-----------------------------------------
Example, in Command Prompt:
    ollama pull llama3.2:3b
Model names change over time and need different amounts of memory. Small
models (1-4 billion parameters) suit most laptops. Larger models need much
more RAM or a capable GPU and may be slow or fail on ordinary hardware. Very
small models such as tinyllama work, but their answers and extractions are
weaker. The app does not need any particular model.


7. SELECT THE MODEL
-------------------
Settings > Local Ollama > Refresh models, choose the model, then click "Use selected model".
"Test connection" confirms that Ollama answers. The default endpoint is http://127.0.0.1:11434.


8. LOAD SYNTHETIC DEMO DATA
---------------------------
Settings > Data > "Load demo data", or "Load synthetic demo data" on the empty dashboard.
Every demo record is labelled "SYNTHETIC DEMO DATA - NOT REAL POLICE RECORDS."
Loading, resetting or removing demo data never changes records you created or imported.
To try the import wizard, use Incidents > "Import CSV/JSON" with
sample_data\sample_import.csv (fictional; one row is rejected on purpose).


9. CREATE AN INCIDENT AND SEE ITS MAP MARKER
--------------------------------------------
Dashboard or Incidents > "Add Incident". Enter a fictional narrative and category.
To add a location, type latitude and longitude, or pick the point on the small
map in the form, then click Save. The record appears in the incident feed, and
because it has coordinates it also appears on the map. Click the record in the
feed to open it and highlight its marker. Records without coordinates are never
given invented ones; they are listed as "without coordinates".


10. GENERATE AND INSPECT HOTSPOTS
---------------------------------
Hotspots are calculated from the coordinates of stored incidents.
- Dashboard map: numbered hotspot circles, the heat layer and the legend.
  Use the Heatmap / Markers / Hotspots toggles and the fit and refresh buttons.
- Hotspots page: choose the method (density clusters or grid), radius or cell
  size, minimum records, intensity thresholds and filters, then click Recalculate.
  Click a hotspot to see the records that make it up.
A hotspot only describes where incidents were recorded. It is not a forecast,
and reporting bias, incomplete coverage and small samples all affect it.


11. ASK THE AI ASSISTANT
------------------------
Dashboard > AI Assistant (right side). Type a question or click an example
such as "Summarize the incidents recorded this week." The app calculates the
figures from the database first; the model only explains them. AI text is
marked as AI-generated. For structured extraction from a fictional complaint,
use the AI Analysis page. Review the result, then click "Save as incident".
Each incident also has an FIR-style draft (academic format, never an official FIR)
that you can print or save as PDF with the browser's print dialog.


12. OPTIONAL CLOUD PROVIDER AND API KEY
---------------------------------------
Settings > Cloud LLM providers > choose the tab (OpenAI-compatible, Anthropic
Claude or NVIDIA):
  1. Check the API base URL and type the model name exactly as the provider names it.
  2. Click "Save URL and model".
  3. Paste your API key and click "Save key". Keys are stored only on this computer,
     never shown again in full, and never sent to the browser.
  4. Click "Test connection".
  5. Under Active AI provider, choose the provider and click "Activate provider".
Before anything is sent to a cloud provider, the app shows what will leave
this computer and where it goes, and waits for your confirmation. Use
synthetic data only. To remove a key, click "Remove stored key". Keys can also
be set as environment variables (see .env.example). Those have to be removed
from Windows itself.


13. WHERE THE DATA IS STORED
----------------------------
    %LOCALAPPDATA%\SmartPolicingSystem\
        smart_policing.db   the database (incidents, settings, FIR drafts)
        secrets.json        API keys, only if you saved one
        logs\app.log        application log (no narratives or keys)
Paste %LOCALAPPDATA%\SmartPolicingSystem into the Explorer address bar to open it.
Settings > System health shows the exact paths. The application folder itself
holds no records, so you can replace it with a newer version safely.


14. BACK UP YOUR DATA
---------------------
- Settings > Data > "Download database backup" saves a copy of the database.
- Or stop the app and copy the whole %LOCALAPPDATA%\SmartPolicingSystem folder.
- Settings > Data > "Export all (CSV)" or "(JSON)" exports the records as files.
To restore a backup, stop the app and replace smart_policing.db with the backup file,
renamed to smart_policing.db.


15. STOP THE APPLICATION
------------------------
Press Ctrl+C in the black window, or close it. You can also double-click
STOP_SMART_POLICING.bat. Your data is kept.


16. TROUBLESHOOTING
-------------------
"Python ... was not found"
    Install Python (section 2) with "Add python.exe to PATH", then start again.
    The "python" command that opens the Microsoft Store is only a shortcut.
Package installation fails
    Check the internet connection or proxy, then run INSTALL_DEPENDENCIES.bat again.
The browser does not open
    Open the address shown in the black window, normally http://127.0.0.1:8000
"Ollama unreachable - AI off"
    Start Ollama (section 4) and check it (section 5). If Ollama uses a different
    address, set it under Settings > Local Ollama > Ollama endpoint.
    Do not open Ollama to the network as a workaround.
"No models are installed" / "Selected model is not installed"
    Run "ollama pull <model>" (section 6), then Settings > Refresh models.
AI requests time out or are very slow
    Use a smaller model, or raise "Inference time limit" under Settings > AI options.
    The first request after starting Ollama takes longer while the model loads.
The AI analysis says the output was invalid
    Small models sometimes return malformed JSON. Retry, use a larger model, or
    enter the fields by hand ("Create incident manually").
Map background is grey / "tiles could not be loaded"
    The tile server needs internet access. Markers, hotspots and charts keep working.
"Security token missing or expired"
    The app was restarted. Reload the page.
Anything else
    Look at %LOCALAPPDATA%\SmartPolicingSystem\logs\app.log


FILES IN THIS FOLDER
--------------------
START_SMART_POLICING.bat   start the app (installs dependencies on first run)
STOP_SMART_POLICING.bat    stop a running app
INSTALL_DEPENDENCIES.bat   (re)install Python packages into .venv
RUN_TESTS.bat              run the automated tests
.env.example               optional settings (port, data folder, Ollama endpoint, keys)
CLAUDE.md / AGENTS.md      guide for editing the code with Claude Code or Codex
TEST_RESULTS.md            what was tested, how, and what still needs a Windows check
sample_data\               a small fictional CSV for trying the import
