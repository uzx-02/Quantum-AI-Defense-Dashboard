# Quantum-AI Hybrid Defense Dashboard

An interactive Streamlit cybersecurity and Quantum Key Distribution (QKD) simulation dashboard. It demonstrates entropy-backed symmetric encryption, brute-force lockout and SQL-injection defenses, and the BB84 quantum protocol—running completely in software simulation mode without requiring any external hardware.

## Features

- **Live Entropy Monitor:** Generates cryptographic keys and visualizes real-time entropy streams. Automatically runs in **PRNG simulation mode** when no hardware serial device is attached.
- **Authentication Sentinel:**
  - Portal login with rate-limiting lockout (`> 5` failed attempts within 2 seconds).
  - **Brute Force Attack Simulator** using `passwords.txt` to demonstrate automatic lockout.
  - Regex-based SQL-injection detection on login and transaction inputs.
- **BB84 Quantum Key Distribution & Secure Chat:**
  - Interactive Alice → Bob encrypted messaging using `Fernet` keys.
  - Visual BB84 photon polarization & basis-matching table (`+` / `x` bases).
  - **Eve (Man-in-the-Middle)** toggle showing eavesdropper basis errors, QBER (Quantum Bit Error Rate) spike, and channel compromise alerts.
- **Quantum Banking Tab:** Simulated secure transaction form protected by input sanitization.
- **UI Controls:** Hacker (Dark) and Standard (Light) themes, live execution log viewer (`system_debug.log`), and one-click **System Reset**.

---

## Prerequisites

- **Python 3.10+** (tested on Python 3.14) with `pip` and `venv`
- No database, API keys, or external hardware required

---

## Quick Start

### Windows

Run the setup script (by double-clicking `setup_project.bat` or running it in PowerShell/Command Prompt):

```bat
setup_project.bat
```

> **Note on Windows 260-character path limit:** If you cloned this repo into a deeply nested folder and Windows Long Paths are disabled, `setup_project.bat` automatically retries `pip install` using a temporary `subst` drive letter and cleans it up afterward.

Then activate the virtual environment and start the app:

```powershell
.\quantum_env\Scripts\Activate.ps1
python -m streamlit run app.py
```

### macOS / Linux

```bash
chmod +x setup_project.sh
./setup_project.sh
```

Then activate the virtual environment and start the app:

```bash
source quantum_env/bin/activate
python -m streamlit run app.py
```

Open the local URL printed in the terminal (by default **http://localhost:8501**).

### Windows desktop installer

The desktop build opens in its own Windows window; users do not need to open a browser. On a Windows build machine, first create the virtual environment as above, then run:

```powershell
.\build_windows.ps1 -Installer
```

This produces `release\QuantumAIDefenseDashboard-Setup.exe`. Run that file on a Windows 10/11 64-bit PC to install the app, including a Start-menu shortcut and an optional desktop shortcut. The build uses PyInstaller and Inno Setup; install Inno Setup before using the `-Installer` switch. The desktop app uses Microsoft Edge WebView2 (included on most current Windows installations), starts its Streamlit server on a private localhost port, and closes it when the app window closes.

---

## Login Credentials

- **Username:** `admin`
- **Password:** `1234`

> **Tip:** Clicking **Simulate Brute Force Attack** on the login page intentionally triggers the security lockout after repeated failed attempts. If you get locked out, click **System Reset** in the sidebar (or refresh/restart the app) to reset the session.

---

## Project Structure

| File | Purpose |
| --- | --- |
| `app.py` | Main Streamlit dashboard application (`EntropyManager`, `AuthGuard`, `QKDSimulator`, `DashboardApp`) |
| `requirements.txt` | Pinned Python dependencies |
| `setup_project.bat` | Windows setup script (handles venv creation, dependency install, and `MAX_PATH` fallback) |
| `setup_project.sh` | macOS / Linux setup script |
| `passwords.txt` | Wordlist used by the Brute Force Attack simulation button |
| `debug_serial.py` | Optional standalone serial port test script (only needed if using hardware TRNG on `COM5`) |

---

## Notes

- **No Hardware Needed:** The sidebar displays `Hardware Status: DISCONNECTED` and the entropy chart runs in `SIMULATED NOISE (PRNG FALLBACK)` mode automatically when no serial device is attached—this is expected behavior.
- **Running Streamlit:** Prefer `python -m streamlit run app.py` after activating `quantum_env` (this avoids path issues if `setup_project.bat` used a temporary drive mapping during installation).
