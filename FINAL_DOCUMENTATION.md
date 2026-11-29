# AQUAGUARD – Final System Documentation (Stages 1–8)

## 1. System Architecture

AQUAGUARD is a modular **Flask + SQLite** web application designed for rural Gram Panchayat greywater monitoring, sanitation operations, and community participation.

- **Presentation Layer**: Jinja2 server-rendered templates (`templates/*.html`) styled with a responsive dark-green and blue government portal theme (`static/css/style.css`), enhanced with Chart.js visualizations and Leaflet.js (OpenStreetMap) geospatial mapping (`static/js/app.js`).
- **Application & Security Layer (`app.py`)**:
  - Session-based authentication using `werkzeug.security` password hashing (`generate_password_hash`, `check_password_hash`).
  - Role-Based Access Control (RBAC) via `@login_required` and `@roles_required(...)` for three roles: `admin` (Panchayat Administrator), `worker` (Sanitation Worker), and `resident` (Village Resident).
  - Rotating file error logging (`database/aquaguard.log`).
  - Multilingual context processor (`inject_language`) supporting English (`en`) and Tamil (`ta`).
- **Data Layer (`database/aquaguard.db`)**:
  - SQLite with `PRAGMA foreign_keys = ON` and safe, non-destructive startup migrations (`_ensure_column`, `_migrate_sensor_readings_if_needed`, `_migrate_recommendations_if_needed`).
  - Strict separation between simulated readings (`source = 'SIMULATED'`) and physical hardware telemetry (`source = 'ESP32_HARDWARE'`), and between real village households and presentation demo records (`house_id LIKE 'DEMO%'`).

---

## 2. Functional Modules (Stages 1–8)

| Stage | Module | Key Capabilities |
| :--- | :--- | :--- |
| **1** | Auth & Household Registry | Login/logout, RBAC, household registration (`H001`+) |
| **2** | Sensor Monitoring & Alerts | Water level & flow monitoring, simulator, threshold classification, auto-created maintenance records |
| **3** | Complaints & Hotspots | Resident complaint & potential mosquito-risk hotspot reporting, worker assignment, admin verification |
| **4** | Community Dashboard & Map | Panchayat KPIs, Leaflet.js map, hygiene reminders |
| **5** | IoT ESP32 Integration | Device registration with one-time `X-Device-Token`, online/offline tracking, configurable thresholds |
| **6** | Notifications & Analytics | Role-based alert center, sanitation overview matrix, filtered analytics & CSV exports |
| **7** | Treatment Lifecycle & Smart Maintenance | 5-stage treatment lifecycle tracking, filter maintenance & replacement tracking, explainable rule-based recommendation engine, duplicate-safe maintenance scheduling calendar |
| **8** | Impact, Insights, Accessibility & Demo | Healthy Village Impact Dashboard with household drill-down, Greywater Management Insights, Public Awareness & resident feedback, English/Tamil UI, System Settings, SQLite backup/download, isolated `DEMO-*` Presentation Mode |

---

## 3. Database Design (SQLite)

Core tables in `database/aquaguard.db`:
- `households`: Registered households (`house_id`, `owner_name`, `ward`, `address`, `phone`, `tank_capacity_liters`, `latitude`, `longitude`).
- `users`: Portal accounts (`username`, `password_hash`, `role`, `name`, `household_id`).
- `sensor_readings`: Telemetry records (`household_id`, `water_level`, `flow_rate`, `leakage_detected`, `temperature_c`, `status`, `is_alert`, `source`, `device_id`, `recorded_at`).
- `iot_devices`: Registered ESP32 nodes (`device_id`, `household_id`, `device_token_hash`, `is_active`, `connection_status`, `last_seen_at`).
- `alert_thresholds`: Singleton (`id=1`) configurable thresholds (`high_water_level_pct`, `no_flow_lpm`, `low_flow_ratio`, `offline_minutes`).
- `complaints` & `hotspot_reports`: Resident-submitted issues, worker assignments, and admin verification.
- `maintenance_records`: Reactive maintenance tasks linked to sensor alerts or complaints.
- `treatment_lifecycle_stages` & `treatment_inspections`: 5-stage household treatment status and worker inspection logs.
- `filter_maintenance`: Physical filter inspection dates, condition, maintenance performed, replacement flags, and next due dates.
- `maintenance_recommendations`: Rule-based recommendations with worker statuses (`Open`, `Accepted`, `Inspection Scheduled`, `Completed`, `Not Required`).
- `maintenance_schedules`: Planned inspections with worker assignment, due dates, auto-overdue detection, and duplicate prevention.
- `awareness_posts`, `sanitation_feedback`, `hygiene_reminders`, `notifications`, `system_settings`.

---

## 4. API Documentation

| Endpoint | Method | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `/api/iot/sensor-data` | `POST` | `X-Device-Token` | Ingest live ESP32 telemetry (`source='ESP32_HARDWARE'`) |
| `/api/simulator/readings` | `POST` | Admin / Worker | Submit simulated reading (`source='SIMULATED'`) |
| `/api/monitoring/latest` | `GET` | Login required | Latest readings per accessible household |
| `/api/households/<house_id>/readings` | `GET` | Login required | Historical readings for a household |
| `/api/map/markers` | `GET` | Login required | Geospatial markers for households & hotspots |
| `/api/community-stats` | `GET` | Login required | Summary KPIs for dashboard polling |
| `/api/recommendations/generate` | `POST` | Admin | Trigger rule-based recommendations for a `house_id` |
| `/api/panchayat/complaints` | `POST` | Resident | Submit complaint (JSON or `multipart/form-data` with photo & optional GPS) |
| `/api/panchayat/complaints` | `GET` | Admin / Worker | List all complaints (Admin) or assigned inspections (Worker) |
| `/api/panchayat/complaints/<id>` | `GET` | Authorized role | View complaint details, photo URLs, and inspection reports |
| `/api/panchayat/complaints/<id>/verification` | `PATCH` | Admin | Verify, Reject (`Not Verified`), Request Info, or Mark Resolved |
| `/api/panchayat/complaints/<id>/assign-inspection` | `POST` | Admin | Assign sanitation worker for physical inspection |
| `/api/panchayat/complaints/<id>/inspection-report` | `POST` | Worker / Admin | Submit field inspection report & optional inspection photo |
| `/api/resident/my-complaints` | `GET` | Resident | List resident's own complaints with verification & resolution status |

---

## 5. Hardware Requirements vs. Simulation

- **Hardware Mode**: Requires an ESP32 microcontroller connected to an ultrasonic water-level sensor, hall-effect water flow sensor, optional leakage/moisture sensor, and optional DS18B20 temperature sensor (see `HARDWARE_SETUP.md`).
- **Simulation Mode (No Hardware Required)**: All dashboards, alerts, treatment lifecycle, filter maintenance, recommendations, schedules, Impact Dashboard, Insights, Awareness, Tamil translation, CSV exports, and `DEMO-*` mode work without physical hardware using the built-in web simulator or `scripts/simulate_esp32.py`.

---

## 6. Setup Instructions (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Run tests:
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 7. System Limitations & Scientific Honesty

- **No Water-Quality / Potability Testing**: AQUAGUARD does not measure BOD, COD, turbidity, E. coli, or chemical contaminants and never claims to certify treatment effectiveness or potability.
- **Filter Blockage**: Unusual flow rates trigger an inspection recommendation only; physical inspection by a sanitation worker is required to confirm filter condition.
- **Health Outcomes**: The Impact Dashboard reports measurable operational database records only and does not claim reductions in mosquito populations or waterborne diseases without independent field surveys.
- **Water Savings**: Historical water-level and flow trends are arithmetic averages of recorded readings; actual volume reused or saved is not calculated without dedicated reuse flow meters.
