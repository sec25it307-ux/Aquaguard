# AQUAGUARD – Smart Household Greywater Monitoring System (Stages 1–8)

A complete Healthy Village sanitation management web application built with **Python Flask**, **SQLite**, **HTML5/CSS3/JavaScript**, **Chart.js**, and **Leaflet.js (OpenStreetMap)** with **English & Tamil** multilingual support.

> **Important Notices:**
> - **Simulated vs Hardware Data:** Readings from the web simulator or `scripts/simulate_esp32.py` are tagged `SIMULATED`, while physical ESP32 readings via `/api/iot/sensor-data` are tagged `ESP32_HARDWARE`.
> - **Scope Disclaimer:** Default alert thresholds are illustrative and configurable. AQUAGUARD does not diagnose diseases, determine water quality/potability, confirm mosquito breeding, certify treatment effectiveness, or confirm filter blockage from flow readings alone.

---

## Project Structure

```text
AQUAGUARD/
├── app.py                              # Flask backend, SQLite migrations, RBAC, Stages 1–8 routes & APIs
├── wsgi.py                             # Production WSGI entry point (Waitress / Gunicorn)
├── requirements.txt                    # Python dependencies
├── README.md                           # Setup, deployment, backup, and testing guide
├── FINAL_DOCUMENTATION.md              # Full architecture, DB schema, API docs, hardware & limitations
├── HARDWARE_SETUP.md                   # Low-voltage ESP32 hardware & API integration guide
├── database/
│   ├── aquaguard.db                    # SQLite database (auto-created & safely migrated on startup)
│   └── aquaguard.log                   # Rotating warning/error log file
├── scripts/
│   └── simulate_esp32.py               # Standalone simulated ESP32 sender for hardware-free testing
├── tests/
│   └── test_aquaguard.py               # Automated unittest suite covering Stages 1–8
├── templates/
│   ├── base.html                       # Shared portal layout, EN/TA switcher, skip-link & alert badge
│   ├── login.html                      # Role-based sign-in page
│   ├── dashboard.html                  # Community & household dashboard with Chart.js visualizations
│   ├── monitoring.html                 # Live telemetry, Chart.js history, simulator & device status
│   ├── sanitation_overview.html        # Per-household sanitation & monitoring matrix
│   ├── complaints.html                 # Complaint reporting, potential hotspots & worker assignment
│   ├── panchayat_verification.html     # Panchayat Complaint Verification Dashboard & audit log
│   ├── worker_inspections.html         # Sanitation Worker Physical Inspection & photo upload
│   ├── map.html                        # Leaflet.js + OpenStreetMap sanitation map
│   ├── maintenance.html                # Pending & completed maintenance follow-up records
│   ├── treatment.html                  # Stage 7: 5-stage greywater treatment lifecycle overview
│   ├── treatment_detail.html           # Stage 7: Household stage-by-stage inspection & history
│   ├── filter_maintenance.html         # Stage 7: Filter maintenance status overview
│   ├── filter_maintenance_detail.html  # Stage 7: Filter inspection form & history
│   ├── recommendations.html            # Stage 7: Explainable rule-based maintenance recommendations
│   ├── schedules.html                  # Stage 7: Maintenance scheduling calendar (duplicate-safe)
│   ├── reminders.html                  # Household hygiene reminders (publish & view)
│   ├── awareness.html                  # Stage 8: Community awareness, feedback & report status
│   ├── devices.html                    # Admin ESP32 device management & configurable thresholds
│   ├── analytics.html                  # Filtered operational reports & CSV exports
│   ├── impact_dashboard.html           # Stage 8: Healthy Village Impact Dashboard & drill-down
│   ├── insights.html                   # Stage 8: Greywater Management Insights & trends
│   ├── settings.html                   # Stage 8: System settings, backup/download & restore guide
│   ├── demo_mode.html                  # Stage 8: Isolated DEMO-* presentation mode & walkthrough
│   └── notifications.html              # Centralized role-based notification center
└── static/
    ├── css/
    │   └── style.css                   # Healthy Village dark green & blue responsive theme
    └── js/
        └── app.js                      # Live polling, Chart.js, Leaflet.js map, simulator & filters
```

---

## Demo Login Credentials

| Role | Username | Password |
| :--- | :--- | :--- |
| **Panchayat Administrator** | `admin` | `admin123` |
| **Sanitation Worker** | `worker` | `worker123` |
| **Village Resident (`H001`)** | `resident` | `resident123` |

---

## Local Windows Setup & Execution (PowerShell)

```powershell
# 1. Create and activate virtual environment (if not already created)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run in development mode
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000` in your browser.

---

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## Production Deployment Instructions

1. **Set Environment Variables**:
   ```powershell
   $env:AQUAGUARD_SECRET_KEY = "replace-with-a-long-random-secret"
   $env:FLASK_ENV = "production"
   $env:AQUAGUARD_SECURE_COOKIES = "1"   # Enable when serving behind HTTPS
   ```
2. **Serve via Waitress (Windows)**:
   ```powershell
   .\.venv\Scripts\waitress-serve.exe --host=0.0.0.0 --port=5000 wsgi:application
   ```

---

## Hardware vs. Hardware-Free Features

- **Works Without Physical Hardware**: Authentication, RBAC, household registration, sensor simulator, Chart.js graphs, complaint & potential hotspot workflows, Leaflet.js map, treatment lifecycle & filter maintenance logs, rule-based recommendations, maintenance scheduling, Impact Dashboard, Management Insights, Community Awareness, English/Tamil switching, Citizen Onboarding & Voice Guidance, System Settings, CSV exports, SQLite backup/download, Demo Mode (`DEMO-*`), and `scripts/simulate_esp32.py`.
- **Requires Physical ESP32 & Sensors**: Real-world tank water level, outlet flow rate, physical leakage detection, and water temperature measurements streamed from a live ESP32 node via `POST /api/iot/sensor-data` (see [HARDWARE_SETUP.md](HARDWARE_SETUP.md)).

---

## Animated Multilingual Citizen Onboarding & Guidance System

AQUAGUARD includes a mobile-first, animated, bilingual (**English** & **Tamil**) onboarding experience designed for first-time village residents:

- **First-Open & Returning Behaviour**:
  - First-time residents (`onboarding_completed = 0`) are automatically guided through `/onboarding` upon login (and when accessing `/dashboard`) before seeing the citizen dashboard.
  - Administrators (`admin`) and sanitation workers (`worker`) are not forced through the citizen tutorial.
  - Returning residents go straight to `/dashboard` and can replay the guide anytime using the **How to Use AQUAGUARD** button (`GET /onboarding?replay=1`).
- **Language Selection First**:
  - Screen 0 asks *"Which language would you like to use?"* with natural, everyday **Tamil (தமிழ்)** and **English** options, extensible via `SUPPORTED_LANGUAGES` and `ONBOARDING_CONTENT` in `app.py`.
  - Pre-login language choices are retained in the session and synced to `users.preferred_language` upon login.
  - Residents can switch languages anytime from `/resident/settings` (linked as **Settings** in the resident navigation bar) without losing complaint records.
- **5 Animated Step-by-Step Screens**:
  1. **How to Report a Problem** — Animated village house, stagnant greywater, and citizen opening AQUAGUARD with the **Report Problem** button.
  2. **How to Submit a Complaint** — Animated form walkthrough (Category, Short Note, Problem Location, Submit).
  3. **How to Share Photo and Location** — Photo upload + optional GPS sharing (never triggers GPS permission during the tutorial) + manual address fallback.
  4. **How Panchayat Handles the Complaint** — 5-stage animated workflow (`Submit → Panchayat Receives → Reviews Evidence → Worker Assigned → Physical Inspection`), clarifying that submission does not equal automatic verification.
  5. **How to Track Complaint Status** — Mock **My Complaints** card demonstrating reference numbers, Panchayat updates, and `Verified`, `Inspection Pending`, and `Resolved` statuses.
- **Web Speech API Voice Guidance**:
  - Each step includes **Listen**, **Replay**, and **Stop** controls using `window.speechSynthesis` (no microphone activation or audio recording).
  - If a Tamil or English voice is unavailable on the device, the on-screen text remains visible with a clear fallback notice.

