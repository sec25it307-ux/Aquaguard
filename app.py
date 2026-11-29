"""
AQUAGUARD – Smart Household Greywater Monitoring System
Stages 1–8:
  - Stage 1: Authentication, RBAC (Admin, Worker, Resident), Household Registration
  - Stage 2: Sensor Monitoring, Simulator, Demonstration Alerts, Maintenance Queue
  - Stage 3: Household Complaints, Potential Mosquito-Risk Hotspots, Worker Assignment
  - Stage 4: Panchayat Community Dashboard, Sanitation Map, Hygiene Reminders
  - Stage 5: IoT ESP32 Hardware Integration, Device Management, Configurable Thresholds
  - Stage 6: Centralized Role-Based Notifications, Advanced Analytics & CSV Export,
             Household Sanitation Overview, Security & Deployment Readiness
  - Stage 7: Greywater Treatment Lifecycle, Filter Maintenance Tracking,
             Smart Rule-Based Maintenance Recommendations, Maintenance Scheduling
  - Stage 8: Healthy Village Impact Dashboard, Greywater Management Insights,
             Community Awareness, Multilingual Support (EN/TA), System Settings,
             Demo Mode, Final Documentation

Note: Simulated sensor values are strictly separated from ESP32 hardware telemetry
via `source` ('SIMULATED' vs 'ESP32_HARDWARE').
Filter disclaimer: Unusual flow rates may indicate a need for inspection.
AQUAGUARD does not confirm filter blockage from sensor readings alone.
"""

import csv
from datetime import datetime, timedelta, timezone
from functools import wraps
import io
import logging
from logging.handlers import RotatingFileHandler
import os
import secrets
import sqlite3
from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("AQUAGUARD_SECRET_KEY", "aquaguard-gov-dev-secret-2026")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("AQUAGUARD_SECURE_COOKIES", "0") == "1"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_DIR = os.path.join(BASE_DIR, "database")
DATABASE_PATH = os.environ.get("AQUAGUARD_DB_PATH", os.path.join(DATABASE_DIR, "aquaguard.db"))
COMPLAINT_UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "complaints")
os.makedirs(COMPLAINT_UPLOAD_DIR, exist_ok=True)
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024  # 5 MB
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

os.makedirs(DATABASE_DIR, exist_ok=True)
if not app.logger.handlers:
    _log_handler = RotatingFileHandler(
        os.path.join(DATABASE_DIR, "aquaguard.log"), maxBytes=512 * 1024, backupCount=3, encoding="utf-8"
    )
    _log_handler.setLevel(logging.WARNING)
    _log_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    app.logger.addHandler(_log_handler)

ROLE_LABELS = {
    "admin": "Panchayat Administrator",
    "worker": "Sanitation Worker",
    "resident": "Village Resident",
}

COMPLAINT_CATEGORIES = [
    "Stagnant Greywater",
    "Wastewater Overflow",
    "Drainage Blockage",
    "Improper Greywater Disposal",
    "Potential Mosquito-Risk Conditions",
    "Other Sanitation Problems",
]

COMPLAINT_STATUSES = [
    "Pending",
    "Assigned",
    "In Progress",
    "Resolved",
    "Submitted",
    "Awaiting Panchayat Review",
    "Inspection Assigned",
    "Inspection In Progress",
    "Inspection Completed",
    "Verified",
    "Not Verified",
    "More Information Required",
]

VERIFICATION_STATUSES = [
    "Awaiting Panchayat Review",
    "Inspection Assigned",
    "Inspection In Progress",
    "Inspection Completed",
    "Verified",
    "Not Verified",
    "More Information Required",
]

RESOLUTION_STATUSES = ["Open", "In Progress", "Resolved"]

HOTSPOT_CONDITIONS = [
    "Standing Greywater Pool",
    "Blocked Open Drain",
    "Overflowing Soak Pit",
    "Damp Uncovered Channel",
]

HOTSPOT_STATUSES = [
    "Awaiting Inspection",
    "Inspection Completed",
    "Action Required",
    "Resolved",
]

PRIORITIES = ["Low", "Medium", "High"]

DEMO_THRESHOLD_NOTE = (
    "Illustrative Thresholds Only: Default rules (Water Level >= 90%, Flow Rate <= 0.1 L/min, "
    "Low Flow < 50% of previous 2-reading average, Leakage when sensor reports wet) are configurable "
    "demonstration values. They do not confirm filter blockage, water quality, or treatment effectiveness."
)


# ---------------------------------------------------------------------------
# Database Helpers & Safe Schema Migrations
# ---------------------------------------------------------------------------
def get_db():
    """Return a SQLite connection with row factory and foreign keys enabled."""
    db_dir = os.path.dirname(DATABASE_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _get_columns(cursor, table_name):
    cursor.execute(f"PRAGMA table_info({table_name})")
    return {row["name"] for row in cursor.fetchall()}


def _ensure_column(cursor, table_name, column_name, column_def):
    if column_name not in _get_columns(cursor, table_name):
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


def _migrate_sensor_readings_if_needed(cursor):
    """Safely upgrade sensor_readings CHECK constraint to allow 'Possible Leakage' without data loss."""
    row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='sensor_readings'"
    ).fetchone()
    if not row or not row["sql"]:
        return
    if "Possible Leakage" in row["sql"]:
        return

    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.executescript(
        """
        CREATE TABLE sensor_readings_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            water_level REAL NOT NULL,
            flow_rate REAL NOT NULL,
            leakage_detected INTEGER,
            temperature_c REAL,
            status TEXT NOT NULL CHECK(status IN ('Normal', 'High Water Level', 'Low Flow', 'No Flow', 'Possible Leakage')),
            is_alert INTEGER NOT NULL DEFAULT 0,
            alert_message TEXT,
            source TEXT NOT NULL DEFAULT 'SIMULATED' CHECK(source IN ('SIMULATED', 'ESP32_HARDWARE')),
            device_id TEXT,
            recorded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        INSERT INTO sensor_readings_new
            (id, household_id, water_level, flow_rate, status, is_alert, alert_message, source, device_id, recorded_by, recorded_at)
        SELECT
            id, household_id, water_level, flow_rate, status, is_alert, alert_message, source, device_id, recorded_by, recorded_at
        FROM sensor_readings;

        DROP TABLE sensor_readings;
        ALTER TABLE sensor_readings_new RENAME TO sensor_readings;
        """
    )
    cursor.execute("PRAGMA foreign_keys = ON")


def _migrate_recommendations_if_needed(cursor):
    """Safely upgrade maintenance_recommendations CHECK constraint to allow Stage 7 worker statuses."""
    row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='maintenance_recommendations'"
    ).fetchone()
    if not row or not row["sql"]:
        return
    if "Inspection Scheduled" in row["sql"]:
        return

    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.executescript(
        """
        CREATE TABLE maintenance_recommendations_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            rule_name TEXT NOT NULL,
            reason TEXT NOT NULL,
            supporting_data TEXT,
            recommended_action TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open'
                CHECK(status IN ('Open', 'Accepted', 'Inspection Scheduled', 'Completed', 'Not Required', 'In Progress', 'Resolved', 'Dismissed')),
            worker_notes TEXT,
            generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        INSERT INTO maintenance_recommendations_new
            (id, household_id, rule_name, reason, supporting_data, recommended_action, status, worker_notes, generated_at, updated_at)
        SELECT
            id, household_id, rule_name, reason, supporting_data, recommended_action, status, worker_notes, generated_at, updated_at
        FROM maintenance_recommendations;

        DROP TABLE maintenance_recommendations;
        ALTER TABLE maintenance_recommendations_new RENAME TO maintenance_recommendations;
        """
    )
    cursor.execute("PRAGMA foreign_keys = ON")


def _migrate_complaints_if_needed(cursor):
    """Safely upgrade complaints table to support Panchayat verification & inspection statuses."""
    row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='complaints'"
    ).fetchone()
    if not row or not row["sql"]:
        return
    if "Awaiting Panchayat Review" in row["sql"]:
        return

    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.executescript(
        """
        CREATE TABLE complaints_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_code TEXT UNIQUE NOT NULL,
            resident_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            household_id INTEGER REFERENCES households(id) ON DELETE SET NULL,
            location_text TEXT NOT NULL,
            location_method TEXT DEFAULT 'manual',
            latitude REAL,
            longitude REAL,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            photo_filename TEXT,
            priority TEXT NOT NULL DEFAULT 'Medium' CHECK(priority IN ('Low', 'Medium', 'High')),
            status TEXT NOT NULL DEFAULT 'Awaiting Panchayat Review'
                CHECK(status IN (
                    'Pending', 'Assigned', 'In Progress', 'Resolved',
                    'Submitted', 'Awaiting Panchayat Review', 'Inspection Assigned',
                    'Inspection In Progress', 'Inspection Completed',
                    'Verified', 'Not Verified', 'More Information Required'
                )),
            verification_status TEXT NOT NULL DEFAULT 'Awaiting Panchayat Review',
            resolution_status TEXT NOT NULL DEFAULT 'Open',
            verification_remark TEXT,
            verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            verified_at TIMESTAMP,
            assigned_worker_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            worker_remarks TEXT,
            admin_reviewed INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP
        );

        INSERT INTO complaints_new
            (id, complaint_code, resident_id, household_id, location_text, latitude, longitude,
             category, description, priority, status, verification_status, resolution_status,
             assigned_worker_id, worker_remarks, admin_reviewed, created_at, updated_at, resolved_at)
        SELECT
            id, complaint_code, resident_id, household_id, location_text, latitude, longitude,
            category, description, priority, status,
            CASE
                WHEN status = 'Resolved' AND admin_reviewed = 1 THEN 'Verified'
                WHEN status = 'Assigned' THEN 'Inspection Assigned'
                WHEN status = 'In Progress' THEN 'Inspection In Progress'
                ELSE 'Awaiting Panchayat Review'
            END,
            CASE WHEN status = 'Resolved' THEN 'Resolved' WHEN status = 'In Progress' THEN 'In Progress' ELSE 'Open' END,
            assigned_worker_id, worker_remarks, admin_reviewed, created_at, updated_at, resolved_at
        FROM complaints;

        DROP TABLE complaints;
        ALTER TABLE complaints_new RENAME TO complaints;
        """
    )
    cursor.execute("PRAGMA foreign_keys = ON")


def initialize_database():
    """Create/migrate tables safely without discarding existing data, and seed defaults."""
    conn = get_db()
    cursor = conn.cursor()

    cursor.executescript(
        """
        CREATE TABLE IF NOT EXISTS households (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            house_id TEXT UNIQUE NOT NULL,
            owner_name TEXT NOT NULL,
            ward TEXT NOT NULL,
            address TEXT NOT NULL,
            phone TEXT,
            tank_capacity_liters INTEGER NOT NULL DEFAULT 500,
            latitude REAL,
            longitude REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'worker', 'resident')),
            household_id INTEGER REFERENCES households(id) ON DELETE SET NULL,
            preferred_language TEXT NOT NULL DEFAULT 'en',
            onboarding_completed INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS sensor_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            water_level REAL NOT NULL,
            flow_rate REAL NOT NULL,
            leakage_detected INTEGER,
            temperature_c REAL,
            status TEXT NOT NULL CHECK(status IN ('Normal', 'High Water Level', 'Low Flow', 'No Flow', 'Possible Leakage')),
            is_alert INTEGER NOT NULL DEFAULT 0,
            alert_message TEXT,
            source TEXT NOT NULL DEFAULT 'SIMULATED' CHECK(source IN ('SIMULATED', 'ESP32_HARDWARE')),
            device_id TEXT,
            recorded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS iot_devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT UNIQUE NOT NULL,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            device_token_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            connection_status TEXT NOT NULL DEFAULT 'Offline' CHECK(connection_status IN ('Online', 'Offline', 'Disabled')),
            has_leakage_sensor INTEGER NOT NULL DEFAULT 0,
            has_temp_sensor INTEGER NOT NULL DEFAULT 0,
            last_seen_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS alert_thresholds (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            high_water_level_pct REAL NOT NULL DEFAULT 90.0,
            no_flow_lpm REAL NOT NULL DEFAULT 0.1,
            low_flow_ratio REAL NOT NULL DEFAULT 0.5,
            offline_minutes INTEGER NOT NULL DEFAULT 15,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_code TEXT UNIQUE NOT NULL,
            resident_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            household_id INTEGER REFERENCES households(id) ON DELETE SET NULL,
            location_text TEXT NOT NULL,
            location_method TEXT DEFAULT 'manual',
            latitude REAL,
            longitude REAL,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            photo_filename TEXT,
            priority TEXT NOT NULL DEFAULT 'Medium' CHECK(priority IN ('Low', 'Medium', 'High')),
            status TEXT NOT NULL DEFAULT 'Awaiting Panchayat Review'
                CHECK(status IN (
                    'Pending', 'Assigned', 'In Progress', 'Resolved',
                    'Submitted', 'Awaiting Panchayat Review', 'Inspection Assigned',
                    'Inspection In Progress', 'Inspection Completed',
                    'Verified', 'Not Verified', 'More Information Required'
                )),
            verification_status TEXT NOT NULL DEFAULT 'Awaiting Panchayat Review',
            resolution_status TEXT NOT NULL DEFAULT 'Open',
            verification_remark TEXT,
            verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            verified_at TIMESTAMP,
            assigned_worker_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            worker_remarks TEXT,
            admin_reviewed INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS hotspot_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hotspot_code TEXT UNIQUE NOT NULL,
            reported_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            household_id INTEGER REFERENCES households(id) ON DELETE SET NULL,
            location_text TEXT NOT NULL,
            latitude REAL,
            longitude REAL,
            observed_condition TEXT NOT NULL,
            description TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium' CHECK(priority IN ('Low', 'Medium', 'High')),
            inspection_status TEXT NOT NULL DEFAULT 'Awaiting Inspection'
                CHECK(inspection_status IN ('Awaiting Inspection', 'Inspection Completed', 'Action Required', 'Resolved')),
            assigned_worker_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            inspection_remarks TEXT,
            admin_reviewed INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS hygiene_reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            published_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            is_published INTEGER NOT NULL DEFAULT 1,
            published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS maintenance_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            reading_id INTEGER REFERENCES sensor_readings(id) ON DELETE SET NULL,
            complaint_id INTEGER REFERENCES complaints(id) ON DELETE SET NULL,
            issue_type TEXT NOT NULL,
            description TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium' CHECK(priority IN ('High', 'Medium', 'Low')),
            status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Completed')),
            assigned_to TEXT DEFAULT 'Village Sanitation Team',
            inspection_date TEXT,
            maintenance_activity TEXT,
            resolution_notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            completed_by INTEGER REFERENCES users(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            target_role TEXT CHECK(target_role IN ('admin', 'worker', 'resident')),
            household_id INTEGER REFERENCES households(id) ON DELETE SET NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            link_url TEXT,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Stage 7: Greywater Treatment Lifecycle
        CREATE TABLE IF NOT EXISTS treatment_lifecycle_stages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            stage_number INTEGER NOT NULL CHECK(stage_number BETWEEN 1 AND 5),
            stage_name TEXT NOT NULL,
            system_type TEXT DEFAULT 'Standard',
            current_status TEXT NOT NULL DEFAULT 'Active'
                CHECK(current_status IN ('Active', 'Inactive', 'Maintenance Required', 'Under Inspection')),
            last_inspection_date TEXT,
            observations TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(household_id, stage_number)
        );

        CREATE TABLE IF NOT EXISTS treatment_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            stage_number INTEGER NOT NULL CHECK(stage_number BETWEEN 1 AND 5),
            inspector_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            inspection_date TEXT NOT NULL,
            stage_status TEXT NOT NULL
                CHECK(stage_status IN ('Active', 'Inactive', 'Maintenance Required', 'Under Inspection')),
            observations TEXT,
            action_taken TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS filter_maintenance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            inspector_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            inspection_date TEXT NOT NULL,
            filter_condition TEXT NOT NULL
                CHECK(filter_condition IN ('Good', 'Fair', 'Poor', 'Requires Replacement')),
            maintenance_performed TEXT,
            replacement_required INTEGER NOT NULL DEFAULT 0,
            next_inspection_date TEXT,
            remarks TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Stage 7: Smart Maintenance Recommendations
        CREATE TABLE IF NOT EXISTS maintenance_recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            rule_name TEXT NOT NULL,
            reason TEXT NOT NULL,
            supporting_data TEXT,
            recommended_action TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open'
                CHECK(status IN ('Open', 'Accepted', 'Inspection Scheduled', 'Completed', 'Not Required', 'In Progress', 'Resolved', 'Dismissed')),
            worker_notes TEXT,
            generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Stage 7: Maintenance Scheduling Calendar
        CREATE TABLE IF NOT EXISTS maintenance_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            assigned_worker_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            issue_type TEXT NOT NULL,
            description TEXT NOT NULL,
            due_date TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium' CHECK(priority IN ('Low', 'Medium', 'High')),
            status TEXT NOT NULL DEFAULT 'Scheduled'
                CHECK(status IN ('Scheduled', 'In Progress', 'Completed', 'Overdue', 'Cancelled')),
            inspection_notes TEXT,
            completed_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Stage 8: Community Awareness Posts
        CREATE TABLE IF NOT EXISTS awareness_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            published_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            is_published INTEGER NOT NULL DEFAULT 0,
            published_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Stage 8: Resident Feedback on Awareness Posts
        CREATE TABLE IF NOT EXISTS sanitation_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER REFERENCES awareness_posts(id) ON DELETE CASCADE,
            user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            feedback_text TEXT NOT NULL,
            helpful INTEGER DEFAULT 1 CHECK(helpful IN (0, 1)),
            submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Stage 8: System Settings (singleton id=1)
        CREATE TABLE IF NOT EXISTS system_settings (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            village_name TEXT NOT NULL DEFAULT 'Periyar Nagar',
            app_name TEXT NOT NULL DEFAULT 'AQUAGUARD',
            default_language TEXT NOT NULL DEFAULT 'en' CHECK(default_language IN ('en', 'ta')),
            filter_inspection_interval_days INTEGER NOT NULL DEFAULT 90,
            enable_worker_notifications INTEGER NOT NULL DEFAULT 1,
            enable_resident_notifications INTEGER NOT NULL DEFAULT 1,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        -- Complaint Physical Inspections (Worker reports)
        CREATE TABLE IF NOT EXISTS complaint_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
            worker_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            inspection_datetime TEXT NOT NULL,
            observations TEXT NOT NULL,
            stagnant_greywater_observed INTEGER NOT NULL DEFAULT 0 CHECK(stagnant_greywater_observed IN (0, 1)),
            recommended_action TEXT,
            photo_filename TEXT,
            submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Complaint Verification & Status Audit Log
        CREATE TABLE IF NOT EXISTS complaint_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            previous_status TEXT,
            new_status TEXT,
            remark TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    # Safe column migrations for existing databases
    _ensure_column(cursor, "households", "latitude", "REAL")
    _ensure_column(cursor, "households", "longitude", "REAL")
    _ensure_column(cursor, "households", "coordinate_source", "TEXT NOT NULL DEFAULT 'manual'")
    _ensure_column(cursor, "households", "coordinate_verified", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(cursor, "maintenance_records", "complaint_id", "INTEGER")
    _ensure_column(cursor, "maintenance_records", "inspection_date", "TEXT")
    _ensure_column(cursor, "maintenance_records", "maintenance_activity", "TEXT")
    _migrate_sensor_readings_if_needed(cursor)
    _migrate_recommendations_if_needed(cursor)
    _migrate_complaints_if_needed(cursor)
    _ensure_column(cursor, "sensor_readings", "leakage_detected", "INTEGER")
    _ensure_column(cursor, "sensor_readings", "temperature_c", "REAL")
    _ensure_column(cursor, "users", "preferred_language", "TEXT DEFAULT 'en'")
    _ensure_column(cursor, "users", "onboarding_completed", "INTEGER NOT NULL DEFAULT 0")


    # Seed default configurable thresholds
    cursor.execute(
        """
        INSERT OR IGNORE INTO alert_thresholds (id, high_water_level_pct, no_flow_lpm, low_flow_ratio, offline_minutes)
        VALUES (1, 90.0, 0.1, 0.5, 15)
        """
    )

    # Seed default system settings (singleton)
    cursor.execute(
        """
        INSERT OR IGNORE INTO system_settings
            (id, village_name, app_name, default_language, filter_inspection_interval_days,
             enable_worker_notifications, enable_resident_notifications)
        VALUES (1, 'Periyar Nagar', 'AQUAGUARD', 'en', 90, 1, 1)
        """
    )

    # Seed sample households if empty
    if cursor.execute("SELECT COUNT(*) FROM households").fetchone()[0] == 0:
        sample_households = [
            ("H001", "Ravi Shankar", "Ward 1", "14 North Street, Periyar Nagar", "9876543210", 500, None, None),
            ("H002", "Kumaravel M.", "Ward 1", "22 North Street, Periyar Nagar", "9876543211", 500, None, None),
            ("H003", "Priya Dharshini", "Ward 2", "08 Temple Road, Gandhi Colony", "9876543212", 750, None, None),
            ("H004", "Lakshmi Narayanan", "Ward 2", "19 Temple Road, Gandhi Colony", "9876543213", 500, None, None),
            ("H005", "Arunachalam K.", "Ward 3", "05 School Lane, Kamarajar Nagar", "9876543214", 600, None, None),
        ]
        cursor.executemany(
            """
            INSERT INTO households (house_id, owner_name, ward, address, phone, tank_capacity_liters, latitude, longitude)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sample_households,
        )

    # Seed demo user accounts if empty
    if cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        h001 = cursor.execute("SELECT id FROM households WHERE house_id = 'H001'").fetchone()
        h001_id = h001["id"] if h001 else None

        demo_users = [
            ("S. Meenakshi (Panchayat Admin)", "admin", generate_password_hash("admin123"), "admin", None, 1),
            ("R. Karthik (Sanitation Worker)", "worker", generate_password_hash("worker123"), "worker", None, 1),
            ("Ravi Shankar (Resident - H001)", "resident", generate_password_hash("resident123"), "resident", h001_id, 1),
        ]
        cursor.executemany(
            """
            INSERT INTO users (name, username, password_hash, role, household_id, onboarding_completed)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            demo_users,
        )

    admin_row = cursor.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1").fetchone()
    worker_row = cursor.execute("SELECT id FROM users WHERE role = 'worker' LIMIT 1").fetchone()
    resident_row = cursor.execute("SELECT id FROM users WHERE role = 'resident' LIMIT 1").fetchone()
    admin_id = admin_row["id"] if admin_row else None
    worker_id = worker_row["id"] if worker_row else None
    resident_id = resident_row["id"] if resident_row else None

    house_rows = {
        row["house_id"]: row["id"]
        for row in cursor.execute("SELECT id, house_id FROM households").fetchall()
    }

    # Seed initial simulated readings if empty
    if cursor.execute("SELECT COUNT(*) FROM sensor_readings").fetchone()[0] == 0 and house_rows:
        seeded_readings = [
            (house_rows["H001"], 42.0, 2.8, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 08:00:00"),
            (house_rows["H001"], 48.0, 2.6, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 09:00:00"),
            (house_rows["H001"], 52.5, 2.5, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 10:00:00"),
            (house_rows["H002"], 74.0, 2.1, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 08:15:00"),
            (house_rows["H002"], 83.0, 1.9, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 09:15:00"),
            (
                house_rows["H002"],
                93.0,
                1.8,
                "High Water Level",
                1,
                "Water level reached 93.0% (>= 90% threshold). Greywater tank near overflow.",
                "SIMULATED",
                None,
                admin_id,
                "2026-11-28 10:15:00",
            ),
            (house_rows["H003"], 50.0, 3.0, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 08:30:00"),
            (house_rows["H003"], 53.0, 2.8, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 09:30:00"),
            (
                house_rows["H003"],
                58.0,
                1.1,
                "Low Flow",
                1,
                "Flow rate 1.10 L/min dropped below 50% of previous 2-reading average (2.90 L/min).",
                "SIMULATED",
                None,
                admin_id,
                "2026-11-28 10:30:00",
            ),
            (house_rows["H004"], 60.0, 2.2, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 08:45:00"),
            (house_rows["H004"], 64.0, 1.8, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 09:45:00"),
            (
                house_rows["H004"],
                72.0,
                0.05,
                "No Flow",
                1,
                "Flow rate is 0.05 L/min (<= 0.1 L/min threshold). Possible blockage or dry line.",
                "SIMULATED",
                None,
                admin_id,
                "2026-11-28 10:45:00",
            ),
            (house_rows["H005"], 35.0, 2.4, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 09:00:00"),
            (house_rows["H005"], 38.0, 2.3, "Normal", 0, None, "SIMULATED", None, admin_id, "2026-11-28 10:00:00"),
        ]
        cursor.executemany(
            """
            INSERT INTO sensor_readings
                (household_id, water_level, flow_rate, status, is_alert, alert_message, source, device_id, recorded_by, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            seeded_readings,
        )

        alert_rows = cursor.execute(
            "SELECT id, household_id, status, alert_message FROM sensor_readings WHERE is_alert = 1"
        ).fetchall()
        for row in alert_rows:
            priority = "High" if row["status"] in ("High Water Level", "No Flow") else "Medium"
            cursor.execute(
                """
                INSERT INTO maintenance_records
                    (household_id, reading_id, issue_type, description, priority, status, assigned_to)
                VALUES (?, ?, ?, ?, ?, 'Pending', 'R. Karthik (Sanitation Worker)')
                """,
                (row["household_id"], row["id"], row["status"], row["alert_message"], priority),
            )

        cursor.execute(
            """
            INSERT INTO maintenance_records
                (household_id, reading_id, issue_type, description, priority, status, assigned_to,
                 inspection_date, maintenance_activity, resolution_notes, created_at, completed_at, completed_by)
            VALUES (?, NULL, 'Low Flow', 'Routine filter screen cleaning after reduced outlet flow.', 'Medium', 'Completed',
                    'R. Karthik (Sanitation Worker)', '2026-11-27', 'Silt trap & mesh filter cleaning',
                    'Cleaned silt trap and verified normal 2.8 L/min discharge.',
                    '2026-11-27 14:00:00', '2026-11-27 16:30:00', ?)
            """,
            (house_rows["H001"], admin_id),
        )

    # Seed sample complaints if empty
    if cursor.execute("SELECT COUNT(*) FROM complaints").fetchone()[0] == 0 and resident_id:
        sample_complaints = [
            (
                "CMP-0001",
                resident_id,
                house_rows.get("H001"),
                "14 North Street, Periyar Nagar (Ward 1)",
                None,
                None,
                "Drainage Blockage",
                "Greywater outlet grate near kitchen line is partially clogged with silt.",
                "High",
                "Assigned",
                worker_id,
                "Scheduled for afternoon desilting.",
                0,
                "2026-11-20 09:30:00",
                None,
            ),
            (
                "CMP-0002",
                resident_id,
                house_rows.get("H001"),
                "North Street Junction, Ward 1",
                None,
                None,
                "Stagnant Greywater",
                "Shallow stagnant greywater accumulation beside roadside soakage trench.",
                "Medium",
                "Resolved",
                worker_id,
                "Cleared trench channel and flushed line.",
                1,
                "2026-10-18 11:15:00",
                "2026-10-19 15:00:00",
            ),
            (
                "CMP-0003",
                resident_id,
                house_rows.get("H001"),
                "14 North Street Rear Yard, Ward 1",
                None,
                None,
                "Wastewater Overflow",
                "Minor overflow observed near inspection chamber during peak morning washing.",
                "Medium",
                "Pending",
                None,
                None,
                0,
                "2026-11-27 08:20:00",
                None,
            ),
        ]
        cursor.executemany(
            """
            INSERT INTO complaints
                (complaint_code, resident_id, household_id, location_text, latitude, longitude,
                 category, description, priority, status, assigned_worker_id, worker_remarks,
                 admin_reviewed, created_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sample_complaints,
        )

    # Seed sample potential mosquito-risk hotspots if empty
    if cursor.execute("SELECT COUNT(*) FROM hotspot_reports").fetchone()[0] == 0 and resident_id:
        sample_hotspots = [
            (
                "HSP-0001",
                resident_id,
                house_rows.get("H001"),
                "Behind North Street Anganwadi Drain, Ward 1",
                None,
                None,
                "Standing Greywater Pool",
                "Uncovered stagnant water collecting along the concrete drain bend.",
                "High",
                "Awaiting Inspection",
                worker_id,
                None,
                0,
                "2026-11-26 10:10:00",
            ),
            (
                "HSP-0002",
                worker_id or resident_id,
                house_rows.get("H002"),
                "22 North Street Side Culvert, Ward 1",
                None,
                None,
                "Blocked Open Drain",
                "Plastic debris blocking greywater flow in open roadside channel.",
                "Medium",
                "Inspection Completed",
                worker_id,
                "Inspected site; debris removal scheduled with ward team.",
                0,
                "2026-11-24 14:40:00",
            ),
        ]
        cursor.executemany(
            """
            INSERT INTO hotspot_reports
                (hotspot_code, reported_by, household_id, location_text, latitude, longitude,
                 observed_condition, description, priority, inspection_status, assigned_worker_id,
                 inspection_remarks, admin_reviewed, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sample_hotspots,
        )

    # Seed default household hygiene reminders if empty
    if cursor.execute("SELECT COUNT(*) FROM hygiene_reminders").fetchone()[0] == 0:
        default_reminders = [
            (
                "Avoid Allowing Wastewater to Stagnate",
                "Ensure household greywater drains freely into soak pits or covered channels. Standing water can create mosquito-breeding conditions.",
                admin_id,
                1,
                "2026-11-20 09:00:00",
            ),
            (
                "Keep Drainage Outlets Clear",
                "Remove food particles, soap residue, and leaves from sink strainers and outdoor drain grates daily to prevent blockages.",
                admin_id,
                1,
                "2026-11-22 09:00:00",
            ),
            (
                "Check Household Greywater Filters Regularly",
                "Inspect and rinse the mesh/silt filter chamber at least once a week to maintain steady discharge flow.",
                admin_id,
                1,
                "2026-11-24 09:00:00",
            ),
            (
                "Report Overflow, Leakage, or Improper Disposal",
                "Use the AQUAGUARD Complaints & Hotspots portal immediately if you notice overflowing tanks, pipe leaks, or stagnant pools.",
                admin_id,
                1,
                "2026-11-26 09:00:00",
            ),
        ]
        cursor.executemany(
            """
            INSERT INTO hygiene_reminders (title, description, published_by, is_published, published_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            default_reminders,
        )

    # Seed initial notifications if empty
    if cursor.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0:
        initial_notifs = [
            (
                None,
                "admin",
                house_rows.get("H002"),
                "Sensor Alert",
                "High Water Level on H002",
                "H002 reached 93.0% water level (simulated demonstration alert).",
                "/monitoring?house_id=H002",
            ),
            (
                worker_id,
                None,
                house_rows.get("H001"),
                "Task Assignment",
                "Assigned Complaint CMP-0001",
                "Drainage Blockage at 14 North Street, Periyar Nagar (Ward 1) assigned to you.",
                "/complaints",
            ),
            (
                resident_id,
                None,
                house_rows.get("H001"),
                "Maintenance",
                "Complaint CMP-0001 Assigned",
                "A sanitation worker has been assigned to inspect your drainage blockage complaint.",
                "/complaints",
            ),
        ]
        cursor.executemany(
            """
            INSERT INTO notifications (user_id, target_role, household_id, category, title, message, link_url)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            initial_notifs,
        )

    # Seed initial awareness posts if empty
    if cursor.execute("SELECT COUNT(*) FROM awareness_posts").fetchone()[0] == 0 and admin_id:
        awareness_data = [
            (
                "Greywater Reuse",
                "How to Safely Reuse Greywater in Your Home Garden",
                """Greywater from kitchen and bathroom sinks can be reused for garden irrigation with simple precautions:

1. Use greywater only on ornamental plants and trees, not on vegetables you eat raw.
2. Apply greywater directly to soil — avoid spraying on leaves to prevent pathogen spread.
3. Do not store greywater for more than 24 hours; use it immediately.
4. Ensure your household greywater system has a mesh filter to remove food particles.
5. Avoid using greywater from loads with heavy bleach or disinfectants.

This practice reduces water waste and supports sustainable village water management. Consult your Panchayat sanitation office for guidance specific to your household system.""",
                admin_id, 1, "2026-11-20 09:00:00",
            ),
            (
                "Sanitation Health",
                "Preventing Mosquito Breeding Near Greywater Systems",
                """Stagnant water near greywater outlets can create conditions favourable for mosquito breeding. Here are steps you can take:

1. Keep greywater drainage channels covered or flowing freely.
2. Report any standing water pools to the Panchayat using the AQUAGUARD Hotspot portal.
3. Check your soak pit monthly to ensure it is absorbing water properly.
4. Clear drain grates and silt traps weekly.
5. If you notice unusual water accumulation, raise a complaint immediately.

AQUAGUARD monitors your household sensor data for abnormal levels, but residents play a vital role in reporting visible issues the sensors cannot detect.""",
                admin_id, 1, "2026-11-22 09:00:00",
            ),
            (
                "Filter Maintenance",
                "Understanding Your Household Greywater Filter",
                """Your household greywater system includes a filter stage that removes suspended solids. Here is what you need to know:

1. The filter is typically a mesh screen or silt trap that catches food particles and debris.
2. A gradual reduction in flow rate may sometimes indicate the filter needs cleaning. AQUAGUARD will notify you if the sensor detects unusual flow changes.
3. Filter cleaning is a simple task: remove the screen, rinse with clean water, and replace.
4. Full filter condition assessment is done by our trained sanitation workers during scheduled inspections.
5. Do not attempt to modify your filter system without guidance from the Panchayat.

Note: AQUAGUARD does not confirm filter blockage from sensor readings alone. Inspection by a sanitation worker is required to determine the actual filter condition.""",
                admin_id, 1, "2026-11-24 09:00:00",
            ),
        ]
        cursor.executemany(
            """
            INSERT INTO awareness_posts (category, title, content, published_by, is_published, published_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            awareness_data,
        )

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Notification Helpers & Context Processor
# ---------------------------------------------------------------------------
def create_notification(conn, category, title, message, link_url=None, user_id=None, target_role=None, household_id=None):
    conn.execute(
        """
        INSERT INTO notifications (user_id, target_role, household_id, category, title, message, link_url)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, target_role, household_id, category, title, message, link_url),
    )


def get_notifications_for_current_user(conn, unread_only=False):
    user_id = session.get("user_id")
    role = session.get("role")
    household_id = session.get("household_id")

    where_clauses = ["(user_id = ? OR target_role = ?"]
    params = [user_id, role]

    if role == "resident" and household_id:
        where_clauses[0] += " OR (target_role IS NULL AND user_id IS NULL AND household_id = ?)"
        params.append(household_id)
    where_clauses[0] += ")"

    if unread_only:
        where_clauses.append("is_read = 0")

    query = f"""
        SELECT n.*, h.house_id
        FROM notifications n
        LEFT JOIN households h ON h.id = n.household_id
        WHERE {' AND '.join(where_clauses)}
        ORDER BY n.created_at DESC, n.id DESC
        LIMIT 100
    """
    return conn.execute(query, tuple(params)).fetchall()


@app.context_processor
def inject_unread_notifications():
    if "user_id" not in session:
        return {"unread_notifications_count": 0}
    try:
        conn = get_db()
        unread = len(get_notifications_for_current_user(conn, unread_only=True))
        conn.close()
        return {"unread_notifications_count": unread}
    except sqlite3.Error:
        return {"unread_notifications_count": 0}


TRANSLATIONS_TA = {
    "nav.dashboard": "முகப்பு",
    "nav.monitoring": "கண்காணிப்பு",
    "nav.sanitation_overview": "சுகாதார சுருக்கம்",
    "nav.complaints": "புகார்கள் & தேக்க இடங்கள்",
    "nav.map": "வரைபடம்",
    "nav.maintenance": "பராமரிப்பு",
    "nav.treatment": "சுத்திகரிப்பு",
    "nav.filter": "வடிகட்டி",
    "nav.recommendations": "பரிந்துரைகள்",
    "nav.schedules": "அட்டவணை",
    "nav.reminders": "நினைவூட்டல்கள்",
    "nav.awareness": "விழிப்புணர்வு",
    "nav.devices": "IoT சாதனங்கள்",
    "nav.analytics": "பகுப்பாய்வு",
    "nav.impact": "தாக்க பலகை",
    "nav.insights": "மேலாண்மை பார்வை",
    "nav.settings": "அமைப்புகள்",
    "nav.demo": "மாதிரி முறை",
    "nav.alerts": "எச்சரிக்கைகள்",
    "nav.logout": "வெளியேறு",
    "common.save": "சேமி",
    "common.submit": "சமர்ப்பி",
    "common.cancel": "ரத்து செய்",
    "common.filter": "வடிகட்டு",
    "common.reset": "மீட்டமை",
    "common.household": "வீடு",
    "common.status": "நிலை",
    "common.date": "தேதி",
    "common.remarks": "குறிப்புகள்",
    "common.actions": "செயல்கள்",
    "status.active": "செயலில்",
    "status.inactive": "செயலற்றது",
    "status.up_to_date": "புதுப்பித்த நிலையில்",
    "status.inspection_due": "ஆய்வு தேவை",
    "status.maintenance_required": "பராமரிப்பு தேவை",
    "status.replacement_recommended": "மாற்றம் பரிந்துரைக்கப்படுகிறது",
    "status.scheduled": "திட்டமிடப்பட்டது",
    "status.completed": "நிறைவடைந்தது",
    "status.overdue": "காலாவதியானது",
    "status.pending": "நிலுவையில்",
    "status.resolved": "தீர்க்கப்பட்டது",
    "heading.treatment": "வீட்டு சாம்பல் நீர் சுத்திகரிப்பு சுழற்சி",
    "heading.filter": "வடிகட்டி பராமரிப்பு கண்காணிப்பு",
    "heading.recommendations": "ஸ்மார்ட் பராமரிப்பு பரிந்துரைகள்",
    "heading.schedules": "பராமரிப்பு அட்டவணை",
    "heading.impact": "ஆரோக்கிய கிராம தாக்கப் பலகை",
    "heading.insights": "சாம்பல் நீர் மேலாண்மை பார்வை",
    "heading.awareness": "பொது விழிப்புணர்வு மற்றும் சமூக பங்கேற்பு",
    "heading.settings": "கணினி அமைப்புகள் & தரவு மேலாண்மை",
    "heading.demo": "மாதிரி காட்சி முறை",
    "citizen.help_btn": "AQUAGUARD பயன்படுத்துவது எப்படி?",
    "citizen.report_title": "சுகாதார பிரச்சனையைத் தெரிவி",
    "citizen.report_subtitle": "பிரச்சனை இடத்தையும் (GPS அல்லது முகவரி) விருப்பப்பட்டால் புகைப்படத்தையும் பகிரவும்",
    "citizen.category_label": "பிரச்சனை வகை *",
    "citizen.desc_label": "பிரச்சனை விவரம் *",
    "citizen.desc_placeholder": "தேங்கிய கழிவுநீர், கால்வாய் அடைப்பு அல்லது நீர் வழிந்தோடுதல் பற்றி எழுதுங்கள்...",
    "citizen.loc_label": "பிரச்சனை இடம் (முகவரி / அடையாளம்) *",
    "citizen.loc_placeholder": "எ.கா: வடக்கு தெரு கால்வாய் அருகில், வார்டு 1",
    "citizen.loc_help": "பிரச்சனை உள்ள இடத்தை எழுதுங்கள். GPS கட்டாயமில்லை.",
    "citizen.gps_label": "விருப்பம்: தற்போதைய இடத்தை பகிர் (GPS)",
    "citizen.gps_btn": "இடத்தை பகிர்",
    "citizen.gps_clear": "இடத்தை நீக்கு",
    "citizen.gps_none": "GPS இடம் இணைக்கப்படவில்லை.",
    "citizen.photo_label": "புகைப்பட ஆதாரம் (விருப்பம், JPG/PNG, அதிகபட்சம் 5 MB)",
    "citizen.submit_btn": "புகார் சமர்ப்பி",
    "citizen.my_complaints_title": "என் புகார்கள்",
    "citizen.my_complaints_subtitle": "ஊராட்சி சரிபார்ப்பு மற்றும் தீர்வு நிலையைப் பார்க்கவும்",
    "citizen.full_portal": "முழு பக்கம்",
    "citizen.no_complaints": "நீங்கள் இன்னும் எந்த புகாரும் அனுப்பவில்லை.",
    "citizen.col_ref": "எண்",
    "citizen.col_cat_loc": "வகை & இடம்",
    "citizen.col_verification": "சரிபார்ப்பு",
    "citizen.col_resolution": "தீர்வு",
    "status.awaiting_review": "ஊராட்சி சரிபார்ப்பு நிலுவையில்",
    "status.verified": "சரிபார்க்கப்பட்டது",
    "status.inspection_assigned": "பணியாளர் நியமிக்கப்பட்டார்",
    "status.in_progress": "பணி நடைபெறுகிறது",
    "status.open": "திறந்த நிலை",
}


def translate_text(key, default_text=None):
    """Return Tamil translation when session language is 'ta', otherwise default English text."""
    lang = session.get("lang", "en")
    if lang == "ta" and key in TRANSLATIONS_TA:
        return TRANSLATIONS_TA[key]
    return default_text if default_text is not None else key


@app.context_processor
def inject_language():
    """Inject current language, translation helper, and system settings into all templates."""
    lang = session.get("lang", "en")
    app_name = "AQUAGUARD"
    village_name = "Periyar Nagar"
    try:
        conn = get_db()
        s = get_system_settings(conn)
        app_name = s["app_name"] or "AQUAGUARD"
        village_name = s["village_name"] or "Periyar Nagar"
        conn.close()
    except sqlite3.Error:
        pass
    return {
        "current_lang": lang,
        "t": translate_text,
        "system_app_name": app_name,
        "system_village_name": village_name,
    }


# ---------------------------------------------------------------------------
# Auth, Role Decorators & Error Handlers
# ---------------------------------------------------------------------------
def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapped


def roles_required(*allowed_roles):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required."}), 401
                return redirect(url_for("login"))
            if session.get("role") not in allowed_roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Permission denied for your role."}), 403
                flash("You do not have permission to perform that action.", "error")
                return redirect(url_for("dashboard"))
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


@app.errorhandler(404)
def handle_404(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Requested API endpoint not found."}), 404
    flash("The requested page was not found.", "error")
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


@app.errorhandler(500)
def handle_500(err):
    app.logger.error("Unhandled 500 error on %s: %s", request.path, err)
    if request.path.startswith("/api/"):
        return jsonify({"error": "An internal server error occurred."}), 500
    flash("An unexpected error occurred. Please try again.", "error")
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


# ---------------------------------------------------------------------------
# Validation, Classification, Device Status & Maintenance Service
# ---------------------------------------------------------------------------
def parse_optional_coords(lat_raw, lng_raw):
    lat_str = (lat_raw or "").strip()
    lng_str = (lng_raw or "").strip()
    if not lat_str and not lng_str:
        return None, None, None
    if bool(lat_str) != bool(lng_str):
        return None, None, "Provide both Latitude and Longitude, or leave both blank."
    try:
        lat = float(lat_str)
        lng = float(lng_str)
    except ValueError:
        return None, None, "GPS coordinates must be valid decimal numbers."
    if lat < -90 or lat > 90 or lng < -180 or lng > 180:
        return None, None, "Latitude must be between -90 and 90, and Longitude between -180 and 180."
    return round(lat, 6), round(lng, 6), None


def validate_sensor_inputs(water_level_raw, flow_rate_raw, temp_raw=None):
    try:
        water_level = float(water_level_raw)
    except (TypeError, ValueError):
        return None, None, None, "Water level must be a valid number."
    try:
        flow_rate = float(flow_rate_raw)
    except (TypeError, ValueError):
        return None, None, None, "Flow rate must be a valid number."

    if water_level < 0 or water_level > 100:
        return None, None, None, "Water level must be between 0% and 100%."
    if flow_rate < 0 or flow_rate > 500:
        return None, None, None, "Flow rate must be between 0 and 500 L/min."

    temp_c = None
    if temp_raw is not None and str(temp_raw).strip() != "":
        try:
            temp_c = round(float(temp_raw), 2)
            if temp_c < -20 or temp_c > 100:
                return None, None, None, "Temperature must be between -20°C and 100°C."
        except (TypeError, ValueError):
            return None, None, None, "Temperature must be a valid number."

    return round(water_level, 2), round(flow_rate, 2), temp_c, None


def get_thresholds(conn):
    row = conn.execute("SELECT * FROM alert_thresholds WHERE id = 1").fetchone()
    if row:
        return dict(row)
    return {
        "high_water_level_pct": 90.0,
        "no_flow_lpm": 0.1,
        "low_flow_ratio": 0.5,
        "offline_minutes": 15,
    }


def get_system_settings(conn):
    """Return system settings singleton (id=1) as a dict."""
    row = conn.execute("SELECT * FROM system_settings WHERE id = 1").fetchone()
    if row:
        return dict(row)
    return {
        "village_name": "Periyar Nagar",
        "app_name": "AQUAGUARD",
        "default_language": "en",
        "filter_inspection_interval_days": 90,
        "enable_worker_notifications": 1,
        "enable_resident_notifications": 1,
    }


def classify_sensor_reading(conn, household_db_id, water_level, flow_rate, leakage_detected=None):
    thresholds = get_thresholds(conn)
    high_pct = thresholds["high_water_level_pct"]
    no_flow_lpm = thresholds["no_flow_lpm"]
    low_ratio = thresholds["low_flow_ratio"]

    if leakage_detected == 1:
        return (
            "Possible Leakage",
            1,
            "Optional leakage sensor reported moisture/wet condition. Inspection suggested.",
        )

    if water_level >= high_pct:
        return (
            "High Water Level",
            1,
            f"Water level reached {water_level:.1f}% (>= {high_pct:.1f}% configured threshold).",
        )

    if flow_rate <= no_flow_lpm:
        return (
            "No Flow",
            1,
            f"Flow rate is {flow_rate:.2f} L/min (<= {no_flow_lpm:.2f} L/min configured threshold).",
        )

    prev_rows = conn.execute(
        """
        SELECT flow_rate FROM sensor_readings
        WHERE household_id = ?
        ORDER BY recorded_at DESC, id DESC
        LIMIT 2
        """,
        (household_db_id,),
    ).fetchall()

    if len(prev_rows) == 2:
        avg_prev_two = (prev_rows[0]["flow_rate"] + prev_rows[1]["flow_rate"]) / 2.0
        if avg_prev_two > 0 and flow_rate < (low_ratio * avg_prev_two):
            return (
                "Low Flow",
                1,
                (
                    f"Flow rate {flow_rate:.2f} L/min dropped below {int(low_ratio * 100)}% "
                    f"of previous 2-reading average ({avg_prev_two:.2f} L/min)."
                ),
            )

    return "Normal", 0, None


def create_maintenance_if_not_duplicate(
    conn, household_db_id, issue_type, description, priority="Medium", reading_id=None, complaint_id=None
):
    existing_pending = conn.execute(
        """
        SELECT id FROM maintenance_records
        WHERE household_id = ? AND issue_type = ? AND status = 'Pending'
        LIMIT 1
        """,
        (household_db_id, issue_type),
    ).fetchone()

    if existing_pending:
        return "existing_pending", existing_pending["id"]

    maint_cursor = conn.execute(
        """
        INSERT INTO maintenance_records
            (household_id, reading_id, complaint_id, issue_type, description, priority, status, assigned_to)
        VALUES (?, ?, ?, ?, ?, ?, 'Pending', 'Village Sanitation Team')
        """,
        (household_db_id, reading_id, complaint_id, issue_type, description, priority),
    )
    return "created", maint_cursor.lastrowid


def record_sensor_reading(
    conn,
    household_row,
    water_level,
    flow_rate,
    source="SIMULATED",
    device_id=None,
    recorded_by=None,
    leakage_detected=None,
    temperature_c=None,
):
    status, is_alert, alert_message = classify_sensor_reading(
        conn, household_row["id"], water_level, flow_rate, leakage_detected
    )

    cursor = conn.execute(
        """
        INSERT INTO sensor_readings
            (household_id, water_level, flow_rate, leakage_detected, temperature_c,
             status, is_alert, alert_message, source, device_id, recorded_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            household_row["id"],
            water_level,
            flow_rate,
            leakage_detected,
            temperature_c,
            status,
            is_alert,
            alert_message,
            source,
            device_id,
            recorded_by,
        ),
    )
    reading_id = cursor.lastrowid

    maintenance_action = "none"
    maintenance_id = None

    if is_alert:
        priority = "High" if status in ("High Water Level", "No Flow", "Possible Leakage") else "Medium"
        maintenance_action, maintenance_id = create_maintenance_if_not_duplicate(
            conn,
            household_row["id"],
            status,
            alert_message,
            priority=priority,
            reading_id=reading_id,
        )

        # Generate role-specific notifications for abnormal sensor readings
        link = f"/monitoring?house_id={household_row['house_id']}"
        create_notification(
            conn,
            "Sensor Alert",
            f"{status} – {household_row['house_id']}",
            f"{alert_message} ({source})",
            link_url=link,
            target_role="admin",
            household_id=household_row["id"],
        )
        create_notification(
            conn,
            "Sensor Alert",
            f"{status} – {household_row['house_id']}",
            f"Inspection suggested: {alert_message}",
            link_url=link,
            target_role="worker",
            household_id=household_row["id"],
        )
        res_user = conn.execute(
            "SELECT id FROM users WHERE role = 'resident' AND household_id = ?",
            (household_row["id"],),
        ).fetchone()
        if res_user:
            create_notification(
                conn,
                "Sensor Alert",
                f"Household Alert: {status}",
                alert_message,
                link_url=link,
                user_id=res_user["id"],
                household_id=household_row["id"],
            )

    conn.commit()

    saved_reading = conn.execute(
        """
        SELECT sr.*, h.house_id, h.owner_name, h.ward
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE sr.id = ?
        """,
        (reading_id,),
    ).fetchone()

    return {
        "reading": dict(saved_reading),
        "maintenance_action": maintenance_action,
        "maintenance_id": maintenance_id,
    }


def refresh_device_offline_statuses(conn):
    """Mark active devices as Offline if they exceeded offline_minutes without communication."""
    thresholds = get_thresholds(conn)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=int(thresholds["offline_minutes"]))).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    stale_devices = conn.execute(
        """
        SELECT d.*, h.house_id
        FROM iot_devices d
        JOIN households h ON h.id = d.household_id
        WHERE d.is_active = 1 AND d.connection_status = 'Online'
          AND d.last_seen_at IS NOT NULL AND d.last_seen_at < ?
        """,
        (cutoff,),
    ).fetchall()

    for dev in stale_devices:
        conn.execute(
            "UPDATE iot_devices SET connection_status = 'Offline' WHERE id = ?",
            (dev["id"],),
        )
        create_notification(
            conn,
            "Device Offline",
            f"Device {dev['device_id']} Offline ({dev['house_id']})",
            f"ESP32 device {dev['device_id']} has not communicated since {dev['last_seen_at']}.",
            link_url="/devices",
            target_role="admin",
            household_id=dev["household_id"],
        )
    if stale_devices:
        conn.commit()


def get_accessible_households(conn):
    role = session.get("role")
    user_household_id = session.get("household_id")

    base_query = """
        SELECT
            h.*,
            sr.water_level AS latest_water_level,
            sr.flow_rate AS latest_flow_rate,
            sr.leakage_detected AS latest_leakage,
            sr.temperature_c AS latest_temp,
            sr.status AS latest_status,
            sr.is_alert AS latest_is_alert,
            sr.alert_message AS latest_alert_message,
            sr.source AS latest_source,
            sr.recorded_at AS latest_recorded_at,
            d.device_id AS iot_device_id,
            d.connection_status AS iot_connection_status,
            d.is_active AS iot_is_active,
            d.last_seen_at AS iot_last_seen_at
        FROM households h
        LEFT JOIN sensor_readings sr ON sr.id = (
            SELECT id FROM sensor_readings
            WHERE household_id = h.id
            ORDER BY recorded_at DESC, id DESC
            LIMIT 1
        )
        LEFT JOIN iot_devices d ON d.id = (
            SELECT id FROM iot_devices
            WHERE household_id = h.id
            ORDER BY id DESC
            LIMIT 1
        )
    """
    if role == "resident" and user_household_id:
        return conn.execute(
            base_query + " WHERE h.id = ? ORDER BY h.house_id ASC",
            (user_household_id,),
        ).fetchall()

    return conn.execute(base_query + " ORDER BY h.house_id ASC").fetchall()


def _next_code(conn, table_name, prefix):
    row = conn.execute(f"SELECT MAX(id) AS max_id FROM {table_name}").fetchone()
    next_num = (row["max_id"] or 0) + 1
    return f"{prefix}-{next_num:04d}"


# ---------------------------------------------------------------------------
# Auth Routes
# ---------------------------------------------------------------------------
@app.route("/", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session.permanent = True
            session["user_id"] = user["id"]
            session["name"] = user["name"]
            session["username"] = user["username"]
            session["role"] = user["role"]
            session["role_label"] = ROLE_LABELS.get(user["role"], user["role"])
            session["household_id"] = user["household_id"]

            # Sync language preference: keep pre-login choice if explicitly set, else load saved user language
            pre_lang = session.get("lang")
            if pre_lang in ("en", "ta"):
                conn2 = get_db()
                conn2.execute("UPDATE users SET preferred_language = ? WHERE id = ?", (pre_lang, user["id"]))
                conn2.commit()
                conn2.close()
            else:
                session["lang"] = user["preferred_language"] if "preferred_language" in user.keys() and user["preferred_language"] in ("en", "ta") else "en"

            if user["role"] == "resident" and not (user["onboarding_completed"] if "onboarding_completed" in user.keys() else 0):
                return redirect(url_for("onboarding"))
            return redirect(url_for("dashboard"))

        flash("Invalid username or password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Stage 1 & Stage 4 Dashboard
# ---------------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    conn = get_db()
    if session.get("role") == "resident":
        u_row = conn.execute(
            "SELECT onboarding_completed FROM users WHERE id = ?",
            (session["user_id"],),
        ).fetchone()
        if (
            u_row
            and not u_row["onboarding_completed"]
            and request.args.get("tour") != "1"
            and not session.get("tour_in_progress")
        ):
            conn.close()
            return redirect(url_for("onboarding"))

    refresh_device_offline_statuses(conn)
    households = get_accessible_households(conn)
    role = session.get("role")
    user_id = session.get("user_id")
    user_household_id = session.get("household_id")

    total_households = len(households)
    normal_count = sum(1 for h in households if h["latest_status"] == "Normal")
    alert_count = sum(1 for h in households if h["latest_is_alert"] == 1)

    if role == "resident" and user_household_id:
        pending_maintenance = conn.execute(
            "SELECT COUNT(*) FROM maintenance_records WHERE status = 'Pending' AND household_id = ?",
            (user_household_id,),
        ).fetchone()[0]
        total_complaints = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE resident_id = ?", (user_id,)
        ).fetchone()[0]
        pending_complaints = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE resident_id = ? AND status != 'Resolved'",
            (user_id,),
        ).fetchone()[0]
        resolved_complaints = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE resident_id = ? AND status = 'Resolved'",
            (user_id,),
        ).fetchone()[0]
        total_hotspots = conn.execute(
            "SELECT COUNT(*) FROM hotspot_reports WHERE reported_by = ?", (user_id,)
        ).fetchone()[0]
        awaiting_hotspots = conn.execute(
            "SELECT COUNT(*) FROM hotspot_reports WHERE reported_by = ? AND inspection_status = 'Awaiting Inspection'",
            (user_id,),
        ).fetchone()[0]
        completed_tasks = conn.execute(
            "SELECT COUNT(*) FROM maintenance_records WHERE status = 'Completed' AND household_id = ?",
            (user_household_id,),
        ).fetchone()[0]
    else:
        pending_maintenance = conn.execute(
            "SELECT COUNT(*) FROM maintenance_records WHERE status = 'Pending'"
        ).fetchone()[0]
        total_complaints = conn.execute("SELECT COUNT(*) FROM complaints").fetchone()[0]
        pending_complaints = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE status != 'Resolved'"
        ).fetchone()[0]
        resolved_complaints = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE status = 'Resolved'"
        ).fetchone()[0]
        total_hotspots = conn.execute("SELECT COUNT(*) FROM hotspot_reports").fetchone()[0]
        awaiting_hotspots = conn.execute(
            "SELECT COUNT(*) FROM hotspot_reports WHERE inspection_status = 'Awaiting Inspection'"
        ).fetchone()[0]
        completed_tasks = conn.execute(
            "SELECT COUNT(*) FROM maintenance_records WHERE status = 'Completed'"
        ).fetchone()[0]

    reminders_preview = conn.execute(
        "SELECT * FROM hygiene_reminders WHERE is_published = 1 ORDER BY published_at DESC LIMIT 3"
    ).fetchall()
    my_complaints = []
    if role == "resident":
        my_complaints = conn.execute(
            """
            SELECT c.*, h.house_id
            FROM complaints c
            LEFT JOIN households h ON h.id = c.household_id
            WHERE c.resident_id = ?
            ORDER BY c.created_at DESC, c.id DESC
            LIMIT 10
            """,
            (user_id,),
        ).fetchall()
    conn.close()

    return render_template(
        "dashboard.html",
        households=households,
        total_households=total_households,
        normal_count=normal_count,
        alert_count=alert_count,
        pending_maintenance=pending_maintenance,
        total_complaints=total_complaints,
        pending_complaints=pending_complaints,
        resolved_complaints=resolved_complaints,
        total_hotspots=total_hotspots,
        awaiting_hotspots=awaiting_hotspots,
        completed_tasks=completed_tasks,
        reminders_preview=reminders_preview,
        my_complaints=my_complaints,
        complaint_categories=COMPLAINT_CATEGORIES,
        threshold_note=DEMO_THRESHOLD_NOTE,
    )


@app.route("/households/register", methods=["POST"])
@roles_required("admin")
def register_household():
    house_id = request.form.get("house_id", "").strip().upper()
    owner_name = request.form.get("owner_name", "").strip()
    ward = request.form.get("ward", "").strip()
    address = request.form.get("address", "").strip()
    phone = request.form.get("phone", "").strip()
    tank_capacity_raw = request.form.get("tank_capacity_liters", "500").strip()
    lat, lng, coord_err = parse_optional_coords(
        request.form.get("latitude"), request.form.get("longitude")
    )

    if not house_id or not owner_name or not ward or not address:
        flash("House ID, Owner Name, Ward, and Address are required.", "error")
        return redirect(url_for("dashboard"))

    if coord_err:
        flash(coord_err, "error")
        return redirect(url_for("dashboard"))

    try:
        tank_capacity = int(tank_capacity_raw)
        if tank_capacity < 50 or tank_capacity > 50000:
            raise ValueError
    except ValueError:
        flash("Tank capacity must be an integer between 50 and 50,000 litres.", "error")
        return redirect(url_for("dashboard"))

    conn = get_db()
    existing = conn.execute(
        "SELECT id FROM households WHERE house_id = ?", (house_id,)
    ).fetchone()
    if existing:
        conn.close()
        flash(f"Household ID '{house_id}' is already registered.", "error")
        return redirect(url_for("dashboard"))

    conn.execute(
        """
        INSERT INTO households (house_id, owner_name, ward, address, phone, tank_capacity_liters, latitude, longitude)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (house_id, owner_name, ward, address, phone, tank_capacity, lat, lng),
    )
    conn.commit()
    conn.close()

    flash(f"Household {house_id} ({owner_name}) registered successfully.", "success")
    return redirect(url_for("dashboard"))


# ---------------------------------------------------------------------------
# Stage 2 & Stage 5: Monitoring & IoT Device Management
# ---------------------------------------------------------------------------
@app.route("/monitoring")
@login_required
def monitoring():
    conn = get_db()
    refresh_device_offline_statuses(conn)
    households = get_accessible_households(conn)
    thresholds = get_thresholds(conn)

    selected_house_id = request.args.get("house_id", "").strip().upper()
    if not selected_house_id and households:
        selected_house_id = households[0]["house_id"]

    allowed_ids = {h["house_id"] for h in households}
    if selected_house_id not in allowed_ids and households:
        selected_house_id = households[0]["house_id"]

    conn.close()

    return render_template(
        "monitoring.html",
        households=households,
        selected_house_id=selected_house_id,
        thresholds=thresholds,
        threshold_note=DEMO_THRESHOLD_NOTE,
    )


@app.route("/devices", methods=["GET"])
@roles_required("admin")
def devices_management():
    conn = get_db()
    refresh_device_offline_statuses(conn)
    devices = conn.execute(
        """
        SELECT
            d.id, d.device_id, d.household_id, d.is_active, d.connection_status,
            d.has_leakage_sensor, d.has_temp_sensor, d.last_seen_at, d.created_at,
            h.house_id, h.owner_name, h.ward,
            sr.water_level AS latest_water_level,
            sr.flow_rate AS latest_flow_rate,
            sr.status AS latest_status,
            sr.recorded_at AS latest_reading_at
        FROM iot_devices d
        JOIN households h ON h.id = d.household_id
        LEFT JOIN sensor_readings sr ON sr.id = (
            SELECT id FROM sensor_readings
            WHERE household_id = d.household_id AND source = 'ESP32_HARDWARE'
            ORDER BY recorded_at DESC, id DESC
            LIMIT 1
        )
        ORDER BY d.created_at DESC, d.id DESC
        """
    ).fetchall()
    households = conn.execute("SELECT id, house_id, owner_name FROM households ORDER BY house_id ASC").fetchall()
    thresholds = get_thresholds(conn)
    conn.close()

    # One-time token display if just created (popped from session immediately)
    new_device_token = session.pop("new_device_token", None)
    new_device_id = session.pop("new_device_id", None)

    return render_template(
        "devices.html",
        devices=devices,
        households=households,
        thresholds=thresholds,
        new_device_token=new_device_token,
        new_device_id=new_device_id,
        threshold_note=DEMO_THRESHOLD_NOTE,
    )


@app.route("/devices/register", methods=["POST"])
@roles_required("admin")
def register_device():
    device_id = request.form.get("device_id", "").strip().upper()
    household_db_id = request.form.get("household_id", "").strip()
    has_leakage = 1 if request.form.get("has_leakage_sensor") == "on" else 0
    has_temp = 1 if request.form.get("has_temp_sensor") == "on" else 0

    if not device_id or not household_db_id.isdigit():
        flash("Device ID and Household are required.", "error")
        return redirect(url_for("devices_management"))

    conn = get_db()
    existing = conn.execute("SELECT id FROM iot_devices WHERE device_id = ?", (device_id,)).fetchone()
    if existing:
        conn.close()
        flash(f"Device ID '{device_id}' is already registered.", "error")
        return redirect(url_for("devices_management"))

    household = conn.execute("SELECT id FROM households WHERE id = ?", (int(household_db_id),)).fetchone()
    if not household:
        conn.close()
        flash("Selected household does not exist.", "error")
        return redirect(url_for("devices_management"))

    raw_token = secrets.token_urlsafe(24)
    token_hash = generate_password_hash(raw_token)

    conn.execute(
        """
        INSERT INTO iot_devices (device_id, household_id, device_token_hash, has_leakage_sensor, has_temp_sensor)
        VALUES (?, ?, ?, ?, ?)
        """,
        (device_id, household["id"], token_hash, has_leakage, has_temp),
    )
    conn.commit()
    conn.close()

    session["new_device_id"] = device_id
    session["new_device_token"] = raw_token
    flash(f"Device {device_id} registered. Copy the one-time device token below.", "success")
    return redirect(url_for("devices_management"))


@app.route("/devices/<int:dev_pk>/toggle", methods=["POST"])
@roles_required("admin")
def toggle_device(dev_pk):
    conn = get_db()
    dev = conn.execute("SELECT * FROM iot_devices WHERE id = ?", (dev_pk,)).fetchone()
    if not dev:
        conn.close()
        flash("Device not found.", "error")
        return redirect(url_for("devices_management"))

    if dev["is_active"] == 1:
        conn.execute(
            "UPDATE iot_devices SET is_active = 0, connection_status = 'Disabled' WHERE id = ?",
            (dev_pk,),
        )
        flash(f"Device {dev['device_id']} disabled.", "info")
    else:
        conn.execute(
            "UPDATE iot_devices SET is_active = 1, connection_status = 'Offline' WHERE id = ?",
            (dev_pk,),
        )
        flash(f"Device {dev['device_id']} re-enabled (awaiting communication).", "success")

    conn.commit()
    conn.close()
    return redirect(url_for("devices_management"))


@app.route("/devices/thresholds", methods=["POST"])
@roles_required("admin")
def update_thresholds():
    try:
        high_pct = float(request.form.get("high_water_level_pct", 90.0))
        no_flow = float(request.form.get("no_flow_lpm", 0.1))
        low_ratio = float(request.form.get("low_flow_ratio", 0.5))
        offline_mins = int(request.form.get("offline_minutes", 15))
        if not (10 <= high_pct <= 100 and 0 <= no_flow <= 50 and 0.1 <= low_ratio <= 0.95 and 1 <= offline_mins <= 1440):
            raise ValueError
    except ValueError:
        flash("Invalid threshold values provided.", "error")
        return redirect(url_for("devices_management"))

    conn = get_db()
    conn.execute(
        """
        UPDATE alert_thresholds
        SET high_water_level_pct = ?, no_flow_lpm = ?, low_flow_ratio = ?, offline_minutes = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = 1
        """,
        (high_pct, no_flow, low_ratio, offline_mins),
    )
    conn.commit()
    conn.close()
    flash("Configurable alert thresholds updated.", "success")
    return redirect(url_for("devices_management"))


# ---------------------------------------------------------------------------
# Stage 3: Complaints & Potential Mosquito-Risk Hotspots
# ---------------------------------------------------------------------------
@app.route("/complaints")
@login_required
def complaints_portal():
    conn = get_db()
    role = session.get("role")
    user_id = session.get("user_id")

    households = get_accessible_households(conn)
    workers = conn.execute(
        "SELECT id, name FROM users WHERE role = 'worker' ORDER BY name ASC"
    ).fetchall()

    complaint_query = """
        SELECT
            c.*,
            u_res.name AS resident_name,
            u_wrk.name AS assigned_worker_name,
            h.house_id,
            h.ward
        FROM complaints c
        JOIN users u_res ON u_res.id = c.resident_id
        LEFT JOIN users u_wrk ON u_wrk.id = c.assigned_worker_id
        LEFT JOIN households h ON h.id = c.household_id
    """
    hotspot_query = """
        SELECT
            hr.*,
            u_rep.name AS reporter_name,
            u_wrk.name AS assigned_worker_name,
            h.house_id,
            h.ward
        FROM hotspot_reports hr
        JOIN users u_rep ON u_rep.id = hr.reported_by
        LEFT JOIN users u_wrk ON u_wrk.id = hr.assigned_worker_id
        LEFT JOIN households h ON h.id = hr.household_id
    """

    if role == "resident":
        complaints_list = conn.execute(
            complaint_query + " WHERE c.resident_id = ? ORDER BY c.created_at DESC, c.id DESC",
            (user_id,),
        ).fetchall()
        hotspots_list = conn.execute(
            hotspot_query + " WHERE hr.reported_by = ? ORDER BY hr.created_at DESC, hr.id DESC",
            (user_id,),
        ).fetchall()
    elif role == "worker":
        complaints_list = conn.execute(
            complaint_query + " WHERE c.assigned_worker_id = ? ORDER BY c.created_at DESC, c.id DESC",
            (user_id,),
        ).fetchall()
        hotspots_list = conn.execute(
            hotspot_query
            + " WHERE hr.assigned_worker_id = ? OR hr.reported_by = ? ORDER BY hr.created_at DESC, hr.id DESC",
            (user_id, user_id),
        ).fetchall()
    else:
        complaints_list = conn.execute(
            complaint_query + " ORDER BY c.created_at DESC, c.id DESC"
        ).fetchall()
        hotspots_list = conn.execute(
            hotspot_query + " ORDER BY hr.created_at DESC, hr.id DESC"
        ).fetchall()

    conn.close()

    return render_template(
        "complaints.html",
        complaints=complaints_list,
        hotspots=hotspots_list,
        households=households,
        workers=workers,
        complaint_categories=COMPLAINT_CATEGORIES,
        complaint_statuses=COMPLAINT_STATUSES,
        hotspot_conditions=HOTSPOT_CONDITIONS,
        hotspot_statuses=HOTSPOT_STATUSES,
        priorities=PRIORITIES,
    )


def _save_complaint_photo(file_storage):
    """
    Validate and securely store an uploaded complaint or inspection photograph.
    Returns (filename, error_message). Returns (None, None) if no file was uploaded.
    """
    if not file_storage or not file_storage.filename:
        return None, None

    orig_name = file_storage.filename.strip()
    _, ext = os.path.splitext(orig_name.lower())
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return None, "Invalid photograph format. Only JPG, JPEG, and PNG images are allowed."

    data = file_storage.read(MAX_PHOTO_BYTES + 1)
    if not data:
        return None, "Uploaded photograph is empty."
    if len(data) > MAX_PHOTO_BYTES:
        return None, "Photograph exceeds maximum allowed size of 5 MB."

    # Validate image magic bytes (JPEG or PNG)
    is_jpeg = data.startswith(b"\xff\xd8\xff")
    is_png = data.startswith(b"\x89PNG\r\n\x1a\n")
    if not (is_jpeg or is_png):
        return None, "Invalid image file content. Please upload a valid JPG or PNG photograph."

    safe_ext = ".png" if is_png else ".jpg"
    unique_name = f"{secrets.token_hex(16)}{safe_ext}"
    os.makedirs(COMPLAINT_UPLOAD_DIR, exist_ok=True)
    dest_path = os.path.join(COMPLAINT_UPLOAD_DIR, unique_name)
    with open(dest_path, "wb") as f:
        f.write(data)
    return unique_name, None


def _log_complaint_audit(conn, complaint_id, actor_id, actor_role, action, previous_status, new_status, remark=None):
    conn.execute(
        """
        INSERT INTO complaint_audit_logs
            (complaint_id, actor_id, actor_role, action, previous_status, new_status, remark)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (complaint_id, actor_id, actor_role, action, previous_status, new_status, remark),
    )


def _create_resident_complaint(conn, resident_id, household_ref_id, category, description, location_text, lat, lng, location_method="manual", photo_filename=None):
    """Shared helper to create a complaint, maintenance link, notifications, and audit log."""
    household_db_id = None
    if household_ref_id:
        h_row = conn.execute("SELECT id FROM households WHERE id = ?", (household_ref_id,)).fetchone()
        if h_row:
            household_db_id = h_row["id"]
    elif session.get("household_id"):
        household_db_id = session.get("household_id")

    code = _next_code(conn, "complaints", "CMP")
    loc_method = "gps" if (lat is not None and lng is not None and location_method == "gps") else "manual"
    cursor = conn.execute(
        """
        INSERT INTO complaints
            (complaint_code, resident_id, household_id, location_text, location_method,
             latitude, longitude, category, description, photo_filename,
             status, verification_status, resolution_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Awaiting Panchayat Review', 'Awaiting Panchayat Review', 'Open')
        """,
        (code, resident_id, household_db_id, location_text, loc_method, lat, lng, category, description, photo_filename),
    )
    complaint_id = cursor.lastrowid

    _log_complaint_audit(
        conn,
        complaint_id,
        resident_id,
        "resident",
        "Complaint Submitted",
        None,
        "Awaiting Panchayat Review",
        f"Location method: {loc_method}",
    )

    if household_db_id:
        create_maintenance_if_not_duplicate(
            conn,
            household_db_id,
            category,
            f"Resident complaint {code}: {description}",
            priority="Medium",
            complaint_id=complaint_id,
        )

    create_notification(
        conn,
        "Complaint",
        f"New Complaint {code}: {category}",
        f"{location_text} – {description}",
        link_url="/panchayat/verification",
        target_role="admin",
        household_id=household_db_id,
    )
    create_notification(
        conn,
        "Complaint",
        f"Complaint {code} Submitted",
        f"Your {category} report has been received and is Awaiting Panchayat Review.",
        link_url="/complaints",
        user_id=resident_id,
        household_id=household_db_id,
    )
    return complaint_id, code


@app.route("/complaints/submit", methods=["POST"])
@roles_required("resident")
def submit_complaint():
    category = request.form.get("category", "").strip()
    description = request.form.get("description", "").strip()
    location_text = request.form.get("location_text", "").strip()
    household_ref_id = request.form.get("household_id", "").strip()
    location_method = request.form.get("location_method", "manual").strip()
    next_url = request.form.get("next_url", "").strip()
    tour_mode = request.form.get("tour_mode", "0").strip()
    redirect_target = url_for("dashboard", tour=1, step=4) if (next_url == "dashboard" and tour_mode == "1") else (url_for("dashboard") if next_url == "dashboard" else url_for("complaints_portal"))
    is_ta = session.get("lang") == "ta"

    lat, lng, coord_err = parse_optional_coords(
        request.form.get("latitude"), request.form.get("longitude")
    )

    if category not in COMPLAINT_CATEGORIES:
        flash("சரியான பிரச்சனை வகையைத் தேர்ந்தெடுக்கவும்." if is_ta else "Please select a valid complaint category.", "error")
        return redirect(redirect_target)

    if not description or not location_text:
        flash("பிரச்சனை இடமும் விவரமும் கட்டாயம் தேவை." if is_ta else "Location details and description are required.", "error")
        return redirect(redirect_target)

    if coord_err:
        flash(coord_err, "error")
        return redirect(redirect_target)

    photo_filename, photo_err = _save_complaint_photo(request.files.get("photo"))
    if photo_err:
        flash(photo_err, "error")
        return redirect(redirect_target)

    conn = get_db()
    _, code = _create_resident_complaint(
        conn,
        session["user_id"],
        household_ref_id,
        category,
        description,
        location_text,
        lat,
        lng,
        location_method=location_method,
        photo_filename=photo_filename,
    )
    conn.commit()
    conn.close()

    if is_ta:
        flash(f"புகார் {code} வெற்றிகரமாக சேமிக்கப்பட்டது! ஊராட்சி சரிபார்ப்புக்கு அனுப்பப்பட்டுள்ளது.", "success")
    else:
        flash(f"Complaint {code} submitted successfully and is Awaiting Panchayat Review.", "success")

    if tour_mode == "1":
        return redirect(url_for("complaints_portal", tour=1, step=6, code=code))
    return redirect(redirect_target)


@app.route("/complaints/<int:complaint_id>/assign", methods=["POST"])
@roles_required("admin")
def assign_complaint(complaint_id):
    worker_id = request.form.get("assigned_worker_id", "").strip()
    priority = request.form.get("priority", "Medium").strip()
    next_url = request.form.get("next_url", "").strip()
    redirect_target = url_for("panchayat_verification") if next_url == "verification" else url_for("complaints_portal")

    if priority not in PRIORITIES:
        flash("Invalid priority selected.", "error")
        return redirect(redirect_target)

    conn = get_db()
    worker = conn.execute(
        "SELECT id, name FROM users WHERE id = ? AND role = 'worker'", (worker_id,)
    ).fetchone()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not worker or not complaint:
        conn.close()
        flash("Invalid Sanitation Worker or Complaint.", "error")
        return redirect(redirect_target)

    prev_status = complaint["status"]
    conn.execute(
        """
        UPDATE complaints
        SET assigned_worker_id = ?,
            priority = ?,
            status = CASE WHEN status IN ('Pending', 'Submitted', 'Awaiting Panchayat Review', 'More Information Required') THEN 'Inspection Assigned' ELSE status END,
            verification_status = CASE WHEN verification_status IN ('Awaiting Panchayat Review', 'More Information Required') THEN 'Inspection Assigned' ELSE verification_status END,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (worker["id"], priority, complaint_id),
    )
    _log_complaint_audit(
        conn,
        complaint_id,
        session["user_id"],
        "admin",
        "Inspection Assigned",
        prev_status,
        "Inspection Assigned",
        f"Assigned to {worker['name']} ({priority} priority)",
    )
    create_notification(
        conn,
        "Task Assignment",
        f"Inspection Assigned: {complaint['complaint_code']} ({priority})",
        f"{complaint['category']} at {complaint['location_text']}",
        link_url="/worker/inspections",
        user_id=worker["id"],
        household_id=complaint["household_id"],
    )
    create_notification(
        conn,
        "Task Update",
        f"Complaint {complaint['complaint_code']} Inspection Assigned",
        f"Sanitation worker {worker['name']} has been assigned to inspect your complaint ({priority} priority).",
        link_url="/complaints",
        user_id=complaint["resident_id"],
        household_id=complaint["household_id"],
    )
    conn.commit()
    conn.close()

    flash(f"Physical inspection assigned to {worker['name']}.", "success")
    return redirect(redirect_target)


@app.route("/complaints/<int:complaint_id>/worker-update", methods=["POST"])
@roles_required("worker", "admin")
def worker_update_complaint(complaint_id):
    new_status = request.form.get("status", "").strip()
    remarks = request.form.get("worker_remarks", "").strip()

    if new_status not in COMPLAINT_STATUSES:
        flash("Invalid complaint status.", "error")
        return redirect(url_for("complaints_portal"))

    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not complaint:
        conn.close()
        flash("Complaint not found.", "error")
        return redirect(url_for("complaints_portal"))

    if session.get("role") == "worker" and complaint["assigned_worker_id"] != session["user_id"]:
        conn.close()
        flash("You can only update complaints assigned to you.", "error")
        return redirect(url_for("complaints_portal"))

    admin_reviewed = 1 if (session.get("role") == "admin" and new_status == "Resolved") else 0
    resolved_at_sql = "CURRENT_TIMESTAMP" if new_status == "Resolved" else "NULL"
    new_res_status = "Resolved" if new_status == "Resolved" else ("In Progress" if new_status in ("In Progress", "Inspection In Progress") else complaint["resolution_status"])

    conn.execute(
        f"""
        UPDATE complaints
        SET status = ?,
            resolution_status = ?,
            worker_remarks = ?,
            admin_reviewed = ?,
            resolved_at = {resolved_at_sql},
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (new_status, new_res_status, remarks or complaint["worker_remarks"], admin_reviewed, complaint_id),
    )
    _log_complaint_audit(
        conn,
        complaint_id,
        session["user_id"],
        session.get("role"),
        "Status Updated",
        complaint["status"],
        new_status,
        remarks or None,
    )

    create_notification(
        conn,
        "Task Update",
        f"{complaint['complaint_code']} marked {new_status}",
        remarks or f"Status updated to {new_status}.",
        link_url="/panchayat/verification",
        target_role="admin",
        household_id=complaint["household_id"],
    )
    create_notification(
        conn,
        "Task Update",
        f"Your Complaint {complaint['complaint_code']} is {new_status}",
        remarks or f"Sanitation status updated to {new_status}.",
        link_url="/complaints",
        user_id=complaint["resident_id"],
        household_id=complaint["household_id"],
    )
    conn.commit()
    conn.close()

    flash("Complaint task status updated.", "success")
    return redirect(url_for("complaints_portal"))


@app.route("/complaints/<int:complaint_id>/review", methods=["POST"])
@roles_required("admin")
def admin_review_complaint(complaint_id):
    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if complaint:
        conn.execute(
            """
            UPDATE complaints
            SET status = 'Resolved',
                resolution_status = 'Resolved',
                verification_status = CASE WHEN verification_status IN ('Awaiting Panchayat Review', 'Inspection Assigned', 'Inspection In Progress', 'Inspection Completed') THEN 'Verified' ELSE verification_status END,
                admin_reviewed = 1,
                resolved_at = COALESCE(resolved_at, CURRENT_TIMESTAMP),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (complaint_id,),
        )
        _log_complaint_audit(
            conn,
            complaint_id,
            session["user_id"],
            "admin",
            "Resolution Verified",
            complaint["status"],
            "Resolved",
            "Panchayat Administrator verified completion.",
        )
        create_notification(
            conn,
            "Task Update",
            f"Complaint {complaint['complaint_code']} Verified Resolved",
            "Panchayat Administrator verified completion of your complaint.",
            link_url="/complaints",
            user_id=complaint["resident_id"],
            household_id=complaint["household_id"],
        )
        conn.commit()
    conn.close()

    flash("Complaint resolution verified by Panchayat Administrator.", "success")
    return redirect(url_for("complaints_portal"))


@app.route("/hotspots/submit", methods=["POST"])
@roles_required("resident", "worker", "admin")
def submit_hotspot():
    condition = request.form.get("observed_condition", "").strip()
    location_text = request.form.get("location_text", "").strip()
    description = request.form.get("description", "").strip()
    household_ref_id = request.form.get("household_id", "").strip()
    lat, lng, coord_err = parse_optional_coords(
        request.form.get("latitude"), request.form.get("longitude")
    )

    if condition not in HOTSPOT_CONDITIONS:
        flash("Please select a valid observed condition.", "error")
        return redirect(url_for("complaints_portal"))

    if not location_text or not description:
        flash("Location reference and description are required.", "error")
        return redirect(url_for("complaints_portal"))

    if coord_err:
        flash(coord_err, "error")
        return redirect(url_for("complaints_portal"))

    conn = get_db()
    household_db_id = int(household_ref_id) if household_ref_id.isdigit() else None
    code = _next_code(conn, "hotspot_reports", "HSP")
    conn.execute(
        """
        INSERT INTO hotspot_reports
            (hotspot_code, reported_by, household_id, location_text, latitude, longitude,
             observed_condition, description, inspection_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Awaiting Inspection')
        """,
        (code, session["user_id"], household_db_id, location_text, lat, lng, condition, description),
    )
    create_notification(
        conn,
        "Hotspot",
        f"New Potential Hotspot {code}",
        f"{condition} reported at {location_text}. Awaiting inspection.",
        link_url="/complaints",
        target_role="admin",
        household_id=household_db_id,
    )
    conn.commit()
    conn.close()

    flash(f"Potential Mosquito-Risk Hotspot {code} reported for inspection.", "success")
    return redirect(url_for("complaints_portal"))


@app.route("/hotspots/<int:hotspot_id>/assign", methods=["POST"])
@roles_required("admin")
def assign_hotspot(hotspot_id):
    worker_id = request.form.get("assigned_worker_id", "").strip()
    priority = request.form.get("priority", "Medium").strip()

    if priority not in PRIORITIES:
        flash("Invalid priority selected.", "error")
        return redirect(url_for("complaints_portal"))

    conn = get_db()
    worker = conn.execute(
        "SELECT id FROM users WHERE id = ? AND role = 'worker'", (worker_id,)
    ).fetchone()
    hotspot = conn.execute("SELECT * FROM hotspot_reports WHERE id = ?", (hotspot_id,)).fetchone()
    if not worker or not hotspot:
        conn.close()
        flash("Invalid Sanitation Worker or Hotspot Report.", "error")
        return redirect(url_for("complaints_portal"))

    conn.execute(
        """
        UPDATE hotspot_reports
        SET assigned_worker_id = ?,
            priority = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (worker["id"], priority, hotspot_id),
    )
    create_notification(
        conn,
        "Task Assignment",
        f"Assigned Hotspot {hotspot['hotspot_code']} ({priority})",
        f"{hotspot['observed_condition']} at {hotspot['location_text']}",
        link_url="/complaints",
        user_id=worker["id"],
        household_id=hotspot["household_id"],
    )
    conn.commit()
    conn.close()

    flash("Hotspot inspection assigned to sanitation worker.", "success")
    return redirect(url_for("complaints_portal"))


@app.route("/hotspots/<int:hotspot_id>/worker-update", methods=["POST"])
@roles_required("worker", "admin")
def worker_update_hotspot(hotspot_id):
    new_status = request.form.get("inspection_status", "").strip()
    remarks = request.form.get("inspection_remarks", "").strip()

    if new_status not in HOTSPOT_STATUSES:
        flash("Invalid hotspot inspection status.", "error")
        return redirect(url_for("complaints_portal"))

    conn = get_db()
    hotspot = conn.execute("SELECT * FROM hotspot_reports WHERE id = ?", (hotspot_id,)).fetchone()
    if not hotspot:
        conn.close()
        flash("Hotspot report not found.", "error")
        return redirect(url_for("complaints_portal"))

    if session.get("role") == "worker" and hotspot["assigned_worker_id"] not in (session["user_id"], None):
        conn.close()
        flash("You can only update hotspots assigned to you.", "error")
        return redirect(url_for("complaints_portal"))

    admin_reviewed = 1 if (session.get("role") == "admin" and new_status == "Resolved") else 0

    conn.execute(
        """
        UPDATE hotspot_reports
        SET inspection_status = ?,
            inspection_remarks = ?,
            admin_reviewed = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (new_status, remarks or hotspot["inspection_remarks"], admin_reviewed, hotspot_id),
    )
    create_notification(
        conn,
        "Hotspot",
        f"Hotspot {hotspot['hotspot_code']} – {new_status}",
        remarks or f"Inspection status updated to {new_status}.",
        link_url="/complaints",
        target_role="admin",
        household_id=hotspot["household_id"],
    )
    conn.commit()
    conn.close()

    flash("Hotspot inspection status updated.", "success")
    return redirect(url_for("complaints_portal"))


@app.route("/hotspots/<int:hotspot_id>/review", methods=["POST"])
@roles_required("admin")
def admin_review_hotspot(hotspot_id):
    conn = get_db()
    conn.execute(
        """
        UPDATE hotspot_reports
        SET inspection_status = 'Resolved',
            admin_reviewed = 1,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (hotspot_id,),
    )
    conn.commit()
    conn.close()

    flash("Hotspot report resolution verified by Panchayat Administrator.", "success")
    return redirect(url_for("complaints_portal"))


# ---------------------------------------------------------------------------
# Stage 4: Map & Reminders
# ---------------------------------------------------------------------------
@app.route("/map")
@login_required
def sanitation_map():
    conn = get_db()
    households = get_accessible_households(conn)
    role = session.get("role")
    user_id = session.get("user_id")

    if role == "resident":
        complaints_rows = conn.execute(
            "SELECT * FROM complaints WHERE resident_id = ? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
        hotspots_rows = conn.execute(
            "SELECT * FROM hotspot_reports WHERE reported_by = ? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
    else:
        complaints_rows = conn.execute("SELECT * FROM complaints ORDER BY created_at DESC").fetchall()
        hotspots_rows = conn.execute("SELECT * FROM hotspot_reports ORDER BY created_at DESC").fetchall()
    conn.close()

    unmapped_locations = []
    for h in households:
        if h["latitude"] is None or h["longitude"] is None:
            unmapped_locations.append(
                {
                    "type": "Household",
                    "code": h["house_id"],
                    "location": f"{h['address']} ({h['ward']})",
                    "status": h["latest_status"] or "No Data",
                }
            )
    for c in complaints_rows:
        if c["latitude"] is None or c["longitude"] is None:
            unmapped_locations.append(
                {
                    "type": "Complaint",
                    "code": c["complaint_code"],
                    "location": c["location_text"],
                    "status": c["status"],
                }
            )
    for hs in hotspots_rows:
        if hs["latitude"] is None or hs["longitude"] is None:
            unmapped_locations.append(
                {
                    "type": "Potential Hotspot",
                    "code": hs["hotspot_code"],
                    "location": hs["location_text"],
                    "status": hs["inspection_status"],
                }
            )

    conn2 = get_db()
    workers = conn2.execute(
        "SELECT id, name, username FROM users WHERE role = 'worker' ORDER BY name"
    ).fetchall()
    conn2.close()

    return render_template(
        "map.html",
        unmapped_locations=unmapped_locations,
        workers=workers,
        complaint_categories=COMPLAINT_CATEGORIES,
    )


@app.route("/api/map/markers", methods=["GET"])
@login_required
def api_map_markers():
    conn = get_db()
    households = get_accessible_households(conn)
    role = session.get("role")
    user_id = session.get("user_id")

    markers = []
    for h in households:
        if h["latitude"] is not None and h["longitude"] is not None:
            markers.append(
                {
                    "kind": "household",
                    "code": h["house_id"],
                    "title": f"{h['house_id']} – {h['owner_name']}",
                    "location": f"{h['address']} ({h['ward']})",
                    "status": h["latest_status"] or "No Data",
                    "resolved": h["latest_is_alert"] == 0,
                    "lat": h["latitude"],
                    "lng": h["longitude"],
                }
            )

    if role == "resident":
        complaints_rows = conn.execute(
            "SELECT * FROM complaints WHERE resident_id = ? AND latitude IS NOT NULL AND longitude IS NOT NULL",
            (user_id,),
        ).fetchall()
        hotspots_rows = conn.execute(
            "SELECT * FROM hotspot_reports WHERE reported_by = ? AND latitude IS NOT NULL AND longitude IS NOT NULL",
            (user_id,),
        ).fetchall()
    else:
        complaints_rows = conn.execute(
            "SELECT * FROM complaints WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
        ).fetchall()
        hotspots_rows = conn.execute(
            "SELECT * FROM hotspot_reports WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
        ).fetchall()

    for c in complaints_rows:
        markers.append(
            {
                "kind": "complaint",
                "code": c["complaint_code"],
                "title": f"Complaint {c['complaint_code']} ({c['category']})",
                "location": c["location_text"],
                "status": c["status"],
                "resolved": c["status"] == "Resolved",
                "lat": c["latitude"],
                "lng": c["longitude"],
            }
        )

    for hs in hotspots_rows:
        markers.append(
            {
                "kind": "hotspot",
                "code": hs["hotspot_code"],
                "title": f"Potential Hotspot {hs['hotspot_code']} ({hs['observed_condition']})",
                "location": hs["location_text"],
                "status": hs["inspection_status"],
                "resolved": hs["inspection_status"] == "Resolved",
                "lat": hs["latitude"],
                "lng": hs["longitude"],
            }
        )

    conn.close()
    return jsonify({"markers": markers})


def _map_complaint_filter_clause(status_filter):
    """Return SQL WHERE clause fragment for map complaint status filters."""
    sf = (status_filter or "all").strip().lower()
    if sf == "pending_verification":
        return " AND (COALESCE(c.verification_status, c.status) IN ('Awaiting Panchayat Review', 'Pending', 'Submitted', 'More Information Required'))"
    if sf == "verified":
        return " AND COALESCE(c.verification_status, '') = 'Verified'"
    if sf == "assigned":
        return " AND (COALESCE(c.verification_status, c.status) = 'Inspection Assigned' OR (c.assigned_worker_id IS NOT NULL AND COALESCE(c.resolution_status, c.status) NOT IN ('Resolved')))"
    if sf == "in_progress":
        return " AND COALESCE(c.resolution_status, c.status) = 'In Progress'"
    if sf == "resolved":
        return " AND (COALESCE(c.resolution_status, c.status) = 'Resolved' OR c.status = 'Resolved')"
    return ""


def _serialize_map_complaint(row):
    return {
        "id": row["id"],
        "complaint_code": row["complaint_code"],
        "category": row["category"],
        "description": row["description"],
        "location_text": row["location_text"],
        "latitude": row["latitude"],
        "longitude": row["longitude"],
        "location_method": row["location_method"] if "location_method" in row.keys() else "manual",
        "photo_path": row["photo_path"] if "photo_path" in row.keys() else None,
        "verification_status": (row["verification_status"] if "verification_status" in row.keys() and row["verification_status"] else row["status"]),
        "resolution_status": (row["resolution_status"] if "resolution_status" in row.keys() and row["resolution_status"] else ("Resolved" if row["status"] == "Resolved" else "Open")),
        "status": row["status"],
        "verification_remark": row["verification_remark"] if "verification_remark" in row.keys() else None,
        "worker_remarks": row["worker_remarks"] if "worker_remarks" in row.keys() else None,
        "assigned_worker_id": row["assigned_worker_id"],
        "assigned_worker_name": row["assigned_worker_name"] if "assigned_worker_name" in row.keys() else None,
        "created_at": str(row["created_at"]),
    }


@app.route("/api/map/households", methods=["GET"])
@login_required
def api_map_households():
    conn = get_db()
    households = get_accessible_households(conn)
    role = session.get("role")
    mapped = []
    unmapped = []
    for h in households:
        item = {
            "id": h["id"],
            "house_id": h["house_id"],
            "owner_name": h["owner_name"],
            "ward": h["ward"],
            "address": h["address"],
            "tank_capacity_liters": h["tank_capacity_liters"],
            "latitude": h["latitude"],
            "longitude": h["longitude"],
            "coordinate_source": h["coordinate_source"] if "coordinate_source" in h.keys() and h["coordinate_source"] else "manual",
            "coordinate_verified": bool(h["coordinate_verified"]) if "coordinate_verified" in h.keys() else False,
            "latest_status": h["latest_status"] or "No Data",
            "latest_is_alert": bool(h["latest_is_alert"]),
        }
        if role == "admin":
            item["phone"] = h["phone"]
        if h["latitude"] is not None and h["longitude"] is not None:
            mapped.append(item)
        else:
            unmapped.append(item)
    conn.close()
    return jsonify({"households": mapped, "unmapped_households": unmapped, "total": len(households)})


@app.route("/api/map/complaints", methods=["GET"])
@login_required
def api_map_complaints():
    role = session.get("role")
    user_id = session.get("user_id")
    status_filter = request.args.get("status", "all")

    conn = get_db()
    sql = """
        SELECT c.*, w.name AS assigned_worker_name
        FROM complaints c
        LEFT JOIN users w ON w.id = c.assigned_worker_id
        WHERE 1=1
    """
    params = []
    if role == "resident":
        sql += " AND c.resident_id = ?"
        params.append(user_id)
    sql += _map_complaint_filter_clause(status_filter)
    sql += " ORDER BY c.created_at DESC, c.id DESC"

    rows = conn.execute(sql, params).fetchall()
    conn.close()

    mapped = []
    unmapped = []
    for r in rows:
        item = _serialize_map_complaint(r)
        if r["latitude"] is not None and r["longitude"] is not None:
            mapped.append(item)
        else:
            unmapped.append(item)

    return jsonify({"complaints": mapped, "unmapped_complaints": unmapped, "filter": status_filter})


@app.route("/api/map/summary", methods=["GET"])
@login_required
def api_map_summary():
    role = session.get("role")
    user_id = session.get("user_id")
    conn = get_db()
    households = get_accessible_households(conn)
    total_households = len(households)

    where_scope = " WHERE resident_id = ?" if role == "resident" else ""
    params = (user_id,) if role == "resident" else ()
    rows = conn.execute(f"SELECT * FROM complaints{where_scope}", params).fetchall()
    conn.close()

    mapped_complaints = sum(1 for r in rows if r["latitude"] is not None and r["longitude"] is not None)
    awaiting_verification = sum(
        1 for r in rows
        if (r["verification_status"] or r["status"]) in ("Awaiting Panchayat Review", "Pending", "Submitted", "More Information Required")
    )
    verified_complaints = sum(1 for r in rows if r["verification_status"] == "Verified")
    assigned_inspections = sum(
        1 for r in rows
        if (r["verification_status"] == "Inspection Assigned" or (r["assigned_worker_id"] is not None and (r["resolution_status"] or r["status"]) != "Resolved"))
    )
    resolved_complaints = sum(
        1 for r in rows if (r["resolution_status"] == "Resolved" or r["status"] == "Resolved")
    )

    return jsonify({
        "total_households": total_households,
        "mapped_complaints": mapped_complaints,
        "awaiting_verification": awaiting_verification,
        "verified_complaints": verified_complaints,
        "assigned_inspections": assigned_inspections,
        "resolved_complaints": resolved_complaints,
    })


@app.route("/api/map/complaints/<int:complaint_id>", methods=["GET"])
@login_required
def api_map_complaint_detail(complaint_id):
    role = session.get("role")
    user_id = session.get("user_id")
    conn = get_db()
    row = conn.execute(
        """
        SELECT c.*, w.name AS assigned_worker_name
        FROM complaints c
        LEFT JOIN users w ON w.id = c.assigned_worker_id
        WHERE c.id = ?
        """,
        (complaint_id,),
    ).fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "Complaint not found."}), 404
    if role == "resident" and row["resident_id"] != user_id:
        conn.close()
        return jsonify({"error": "Access denied."}), 403

    inspections = conn.execute(
        """
        SELECT ci.*, u.name AS worker_name
        FROM complaint_inspections ci
        LEFT JOIN users u ON u.id = ci.worker_id
        WHERE ci.complaint_id = ?
        ORDER BY ci.submitted_at DESC, ci.id DESC
        """,
        (complaint_id,),
    ).fetchall()
    conn.close()

    detail = _serialize_map_complaint(row)
    detail["inspections"] = [
        {
            "id": ins["id"],
            "worker_name": ins["worker_name"],
            "observations": ins["observations"],
            "action_taken": ins["recommended_action"],
            "recommendation": ins["recommended_action"],
            "inspection_photo_path": ins["photo_filename"],
            "created_at": str(ins["submitted_at"]),
        }
        for ins in inspections
    ]
    detail["portal_url"] = url_for("panchayat_verification") if role == "admin" else (
        url_for("worker_inspections") if role == "worker" else url_for("complaints_portal")
    )
    return jsonify({"complaint": detail})


@app.route("/api/households", methods=["POST"])
@roles_required("admin")
def api_create_household():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "JSON payload required."}), 400

    house_id = (data.get("house_id") or "").strip().upper()
    owner_name = (data.get("owner_name") or "").strip()
    ward = (data.get("ward") or "").strip()
    address = (data.get("address") or "").strip()
    phone = (data.get("phone") or "").strip() or None
    coordinate_source = (data.get("coordinate_source") or "manual").strip().lower()
    if coordinate_source not in ("gps", "manual"):
        coordinate_source = "manual"
    coordinate_verified = 1 if data.get("coordinate_verified") else 0

    try:
        tank_capacity = int(data.get("tank_capacity_liters") or 500)
    except (TypeError, ValueError):
        return jsonify({"error": "tank_capacity_liters must be a valid integer."}), 400

    if not house_id or not owner_name or not ward or not address:
        return jsonify({"error": "house_id, owner_name, ward, and address are required."}), 400

    lat_raw = "" if data.get("latitude") is None else str(data.get("latitude"))
    lng_raw = "" if data.get("longitude") is None else str(data.get("longitude"))
    lat, lng, coord_err = parse_optional_coords(lat_raw, lng_raw)
    if coord_err:
        return jsonify({"error": coord_err}), 400
    if lat is None or lng is None:
        return jsonify({"error": "Valid latitude and longitude are required to map a household."}), 400

    conn = get_db()
    existing = conn.execute("SELECT id FROM households WHERE house_id = ?", (house_id,)).fetchone()
    if existing:
        conn.close()
        return jsonify({"error": f"Household ID {house_id} already exists."}), 409

    cur = conn.execute(
        """
        INSERT INTO households (house_id, owner_name, ward, address, phone, tank_capacity_liters, latitude, longitude, coordinate_source, coordinate_verified)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (house_id, owner_name, ward, address, phone, tank_capacity, lat, lng, coordinate_source, coordinate_verified),
    )
    new_id = cur.lastrowid
    conn.commit()
    row = conn.execute("SELECT * FROM households WHERE id = ?", (new_id,)).fetchone()
    conn.close()

    return jsonify({
        "household": {
            "id": row["id"],
            "house_id": row["house_id"],
            "owner_name": row["owner_name"],
            "ward": row["ward"],
            "address": row["address"],
            "tank_capacity_liters": row["tank_capacity_liters"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "coordinate_source": row["coordinate_source"],
            "coordinate_verified": bool(row["coordinate_verified"]),
        }
    }), 201


@app.route("/reminders")
@login_required
def reminders():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT r.*, u.name AS publisher_name
        FROM hygiene_reminders r
        LEFT JOIN users u ON u.id = r.published_by
        WHERE r.is_published = 1
        ORDER BY r.published_at DESC, r.id DESC
        """
    ).fetchall()
    conn.close()
    return render_template("reminders.html", reminders=rows)


@app.route("/reminders/create", methods=["POST"])
@roles_required("admin")
def create_reminder():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()

    if not title or not description:
        flash("Reminder title and description are required.", "error")
        return redirect(url_for("reminders"))

    conn = get_db()
    conn.execute(
        """
        INSERT INTO hygiene_reminders (title, description, published_by, is_published)
        VALUES (?, ?, ?, 1)
        """,
        (title, description, session["user_id"]),
    )
    create_notification(
        conn,
        "Maintenance",
        f"New Hygiene Reminder: {title}",
        description,
        link_url="/reminders",
        target_role="resident",
    )
    conn.commit()
    conn.close()

    flash("Hygiene reminder published to all residents.", "success")
    return redirect(url_for("reminders"))


# ---------------------------------------------------------------------------
# Maintenance Queue & Follow-up
# ---------------------------------------------------------------------------
@app.route("/maintenance")
@login_required
def maintenance():
    conn = get_db()
    role = session.get("role")
    user_household_id = session.get("household_id")

    query = """
        SELECT
            m.*,
            h.house_id,
            h.owner_name,
            h.ward,
            sr.water_level,
            sr.flow_rate,
            sr.source AS reading_source,
            u.name AS completed_by_name
        FROM maintenance_records m
        JOIN households h ON h.id = m.household_id
        LEFT JOIN sensor_readings sr ON sr.id = m.reading_id
        LEFT JOIN users u ON u.id = m.completed_by
    """
    params = ()
    if role == "resident" and user_household_id:
        query += " WHERE m.household_id = ?"
        params = (user_household_id,)

    query += " ORDER BY CASE WHEN m.status = 'Pending' THEN 0 ELSE 1 END, m.created_at DESC, m.id DESC"
    records = conn.execute(query, params).fetchall()
    conn.close()

    pending_records = [r for r in records if r["status"] == "Pending"]
    completed_records = [r for r in records if r["status"] == "Completed"]

    return render_template(
        "maintenance.html",
        pending_records=pending_records,
        completed_records=completed_records,
    )


@app.route("/maintenance/<int:record_id>/complete", methods=["POST"])
@roles_required("admin", "worker")
def complete_maintenance(record_id):
    inspection_date = request.form.get("inspection_date", "").strip()
    maintenance_activity = request.form.get("maintenance_activity", "").strip()
    resolution_notes = request.form.get("resolution_notes", "").strip()
    completion_status = request.form.get("status", "Completed").strip()

    if completion_status not in ("Pending", "Completed"):
        completion_status = "Completed"

    if not resolution_notes:
        resolution_notes = "Inspection completed and greywater line verified normal."

    conn = get_db()
    record = conn.execute(
        """
        SELECT m.*, h.house_id
        FROM maintenance_records m
        JOIN households h ON h.id = m.household_id
        WHERE m.id = ?
        """,
        (record_id,),
    ).fetchone()

    if not record:
        conn.close()
        flash("Maintenance record not found.", "error")
        return redirect(url_for("maintenance"))

    if completion_status == "Completed":
        conn.execute(
            """
            UPDATE maintenance_records
            SET status = 'Completed',
                inspection_date = COALESCE(NULLIF(?, ''), date('now')),
                maintenance_activity = COALESCE(NULLIF(?, ''), 'Routine inspection & cleaning'),
                resolution_notes = ?,
                completed_at = CURRENT_TIMESTAMP,
                completed_by = ?
            WHERE id = ?
            """,
            (inspection_date, maintenance_activity, resolution_notes, session["user_id"], record_id),
        )
        create_notification(
            conn,
            "Task Update",
            f"Maintenance #M-{record_id} Completed ({record['house_id']})",
            resolution_notes,
            link_url="/maintenance",
            target_role="admin",
            household_id=record["household_id"],
        )
        flash("Maintenance inspection marked as completed.", "success")
    else:
        conn.execute(
            """
            UPDATE maintenance_records
            SET inspection_date = COALESCE(NULLIF(?, ''), inspection_date),
                maintenance_activity = COALESCE(NULLIF(?, ''), maintenance_activity),
                resolution_notes = ?
            WHERE id = ?
            """,
            (inspection_date, maintenance_activity, resolution_notes, record_id),
        )
        flash("Maintenance inspection notes updated (still Pending).", "info")

    conn.commit()
    conn.close()
    return redirect(url_for("maintenance"))


# ---------------------------------------------------------------------------
# Stage 6: Centralized Notifications, Analytics & CSV Export, Sanitation Overview
# ---------------------------------------------------------------------------
@app.route("/notifications")
@login_required
def notifications_page():
    conn = get_db()
    items = get_notifications_for_current_user(conn, unread_only=False)
    conn.close()
    return render_template("notifications.html", notifications=items)


@app.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notif_id):
    conn = get_db()
    allowed_ids = {n["id"] for n in get_notifications_for_current_user(conn)}
    if notif_id in allowed_ids:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notif_id,))
        conn.commit()
    conn.close()
    return redirect(url_for("notifications_page"))


@app.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():
    conn = get_db()
    allowed_ids = [n["id"] for n in get_notifications_for_current_user(conn, unread_only=True)]
    if allowed_ids:
        placeholders = ",".join("?" for _ in allowed_ids)
        conn.execute(f"UPDATE notifications SET is_read = 1 WHERE id IN ({placeholders})", tuple(allowed_ids))
        conn.commit()
    conn.close()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications_page"))


@app.route("/sanitation-overview")
@login_required
def sanitation_overview():
    conn = get_db()
    refresh_device_offline_statuses(conn)
    households = get_accessible_households(conn)
    overview_rows = []

    for h in households:
        pending_complaints = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE household_id = ? AND status != 'Resolved'",
            (h["id"],),
        ).fetchone()[0]
        pending_hotspots = conn.execute(
            "SELECT COUNT(*) FROM hotspot_reports WHERE household_id = ? AND inspection_status != 'Resolved'",
            (h["id"],),
        ).fetchone()[0]
        total_hotspots = conn.execute(
            "SELECT COUNT(*) FROM hotspot_reports WHERE household_id = ?",
            (h["id"],),
        ).fetchone()[0]
        pending_maint = conn.execute(
            "SELECT COUNT(*) FROM maintenance_records WHERE household_id = ? AND status = 'Pending'",
            (h["id"],),
        ).fetchone()[0]
        total_maint = conn.execute(
            "SELECT COUNT(*) FROM maintenance_records WHERE household_id = ?",
            (h["id"],),
        ).fetchone()[0]
        last_insp = conn.execute(
            """
            SELECT COALESCE(inspection_date, substr(completed_at, 1, 10)) AS insp_date
            FROM maintenance_records
            WHERE household_id = ? AND status = 'Completed'
            ORDER BY completed_at DESC, id DESC
            LIMIT 1
            """,
            (h["id"],),
        ).fetchone()

        # Rule-based understandable status label
        if h["iot_is_active"] == 1 and h["iot_connection_status"] == "Offline":
            overall_status = "Device Offline"
        elif pending_maint > 0:
            overall_status = "Maintenance Pending"
        elif pending_complaints > 0 or pending_hotspots > 0:
            overall_status = "Inspection Pending"
        elif h["latest_is_alert"] == 1:
            overall_status = "Attention Required"
        else:
            overall_status = "Normal"

        overview_rows.append(
            {
                "household": h,
                "pending_complaints": pending_complaints,
                "pending_hotspots": pending_hotspots,
                "total_hotspots": total_hotspots,
                "pending_maint": pending_maint,
                "total_maint": total_maint,
                "last_inspection_date": last_insp["insp_date"] if last_insp else "None recorded",
                "overall_status": overall_status,
            }
        )

    conn.close()
    return render_template("sanitation_overview.html", overview_rows=overview_rows)


def _build_analytics_data(conn, filters):
    """Compute filtered analytics metrics from real SQLite records."""
    start_date = filters.get("start_date", "")
    end_date = filters.get("end_date", "")
    house_id = filters.get("house_id", "")
    category = filters.get("category", "")
    status = filters.get("status", "")
    worker_id = filters.get("worker_id", "")

    # Complaints query
    cmp_where = ["1=1"]
    cmp_params = []
    if start_date:
        cmp_where.append("date(c.created_at) >= ?")
        cmp_params.append(start_date)
    if end_date:
        cmp_where.append("date(c.created_at) <= ?")
        cmp_params.append(end_date)
    if house_id:
        cmp_where.append("h.house_id = ?")
        cmp_params.append(house_id)
    if category:
        cmp_where.append("c.category = ?")
        cmp_params.append(category)
    if status:
        cmp_where.append("c.status = ?")
        cmp_params.append(status)
    if worker_id and worker_id.isdigit():
        cmp_where.append("c.assigned_worker_id = ?")
        cmp_params.append(int(worker_id))

    cmp_sql_where = " AND ".join(cmp_where)
    cmp_rows = conn.execute(
        f"""
        SELECT c.*, h.house_id, u.name AS worker_name
        FROM complaints c
        LEFT JOIN households h ON h.id = c.household_id
        LEFT JOIN users u ON u.id = c.assigned_worker_id
        WHERE {cmp_sql_where}
        ORDER BY c.created_at DESC
        """,
        tuple(cmp_params),
    ).fetchall()

    total_cmp = len(cmp_rows)
    resolved_cmp = sum(1 for r in cmp_rows if r["status"] == "Resolved")
    resolution_rate = round((resolved_cmp / total_cmp) * 100, 1) if total_cmp else 0.0

    # Sensor alerts frequency
    sr_where = ["1=1"]
    sr_params = []
    if start_date:
        sr_where.append("date(sr.recorded_at) >= ?")
        sr_params.append(start_date)
    if end_date:
        sr_where.append("date(sr.recorded_at) <= ?")
        sr_params.append(end_date)
    if house_id:
        sr_where.append("h.house_id = ?")
        sr_params.append(house_id)

    alert_freq_rows = conn.execute(
        f"""
        SELECT sr.status, COUNT(*) AS cnt
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE {' AND '.join(sr_where)}
        GROUP BY sr.status
        """,
        tuple(sr_params),
    ).fetchall()

    # Worker task completion stats
    worker_stats = conn.execute(
        """
        SELECT u.name AS worker_name,
               COUNT(c.id) AS total_assigned,
               SUM(CASE WHEN c.status = 'Resolved' THEN 1 ELSE 0 END) AS resolved_count
        FROM users u
        LEFT JOIN complaints c ON c.assigned_worker_id = u.id
        WHERE u.role = 'worker'
        GROUP BY u.id, u.name
        """
    ).fetchall()

    # Hotspot inspection stats
    hotspot_stats = conn.execute(
        "SELECT inspection_status, COUNT(*) AS cnt FROM hotspot_reports GROUP BY inspection_status"
    ).fetchall()

    # Device connectivity stats
    device_stats = conn.execute(
        "SELECT connection_status, COUNT(*) AS cnt FROM iot_devices GROUP BY connection_status"
    ).fetchall()

    # Maintenance summary
    maint_rows = conn.execute(
        """
        SELECT m.*, h.house_id
        FROM maintenance_records m
        JOIN households h ON h.id = m.household_id
        ORDER BY m.created_at DESC
        LIMIT 25
        """
    ).fetchall()

    return {
        "complaints": [dict(r) for r in cmp_rows],
        "total_complaints": total_cmp,
        "resolved_complaints": resolved_cmp,
        "resolution_rate": resolution_rate,
        "alert_frequency": {r["status"]: r["cnt"] for r in alert_freq_rows},
        "worker_stats": [dict(r) for r in worker_stats],
        "hotspot_stats": {r["inspection_status"]: r["cnt"] for r in hotspot_stats},
        "device_stats": {r["connection_status"]: r["cnt"] for r in device_stats},
        "maintenance_records": [dict(r) for r in maint_rows],
    }


@app.route("/analytics")
@roles_required("admin")
def analytics():
    filters = {
        "start_date": request.args.get("start_date", "").strip(),
        "end_date": request.args.get("end_date", "").strip(),
        "house_id": request.args.get("house_id", "").strip().upper(),
        "category": request.args.get("category", "").strip(),
        "status": request.args.get("status", "").strip(),
        "worker_id": request.args.get("worker_id", "").strip(),
    }

    conn = get_db()
    refresh_device_offline_statuses(conn)
    data = _build_analytics_data(conn, filters)
    households = conn.execute("SELECT house_id, owner_name FROM households ORDER BY house_id ASC").fetchall()
    workers = conn.execute("SELECT id, name FROM users WHERE role = 'worker' ORDER BY name ASC").fetchall()
    conn.close()

    return render_template(
        "analytics.html",
        filters=filters,
        data=data,
        households=households,
        workers=workers,
        complaint_categories=COMPLAINT_CATEGORIES,
        complaint_statuses=COMPLAINT_STATUSES,
    )


@app.route("/analytics/export/<report_type>")
@roles_required("admin")
def export_analytics_csv(report_type):
    conn = get_db()
    output = io.StringIO()
    writer = csv.writer(output)

    if report_type == "complaints":
        rows = conn.execute(
            """
            SELECT c.complaint_code, h.house_id, c.location_text, c.category, c.priority,
                   c.status, u_w.name AS worker, c.admin_reviewed, c.created_at, c.resolved_at
            FROM complaints c
            LEFT JOIN households h ON h.id = c.household_id
            LEFT JOIN users u_w ON u_w.id = c.assigned_worker_id
            ORDER BY c.created_at DESC
            """
        ).fetchall()
        writer.writerow(["Complaint ID", "House ID", "Location", "Category", "Priority", "Status", "Assigned Worker", "Admin Verified", "Created At", "Resolved At"])
        for r in rows:
            writer.writerow(list(r))
    elif report_type == "sensor_readings":
        rows = conn.execute(
            """
            SELECT h.house_id, sr.water_level, sr.flow_rate, sr.leakage_detected, sr.temperature_c,
                   sr.status, sr.source, sr.device_id, sr.recorded_at
            FROM sensor_readings sr
            JOIN households h ON h.id = sr.household_id
            ORDER BY sr.recorded_at DESC
            """
        ).fetchall()
        writer.writerow(["House ID", "Water Level (%)", "Flow Rate (L/min)", "Leakage", "Temp (C)", "Status", "Source", "Device ID", "Recorded At"])
        for r in rows:
            writer.writerow(list(r))
    elif report_type == "maintenance":
        rows = conn.execute(
            """
            SELECT m.id, h.house_id, m.issue_type, m.priority, m.status, m.inspection_date,
                   m.maintenance_activity, m.resolution_notes, m.created_at, m.completed_at
            FROM maintenance_records m
            JOIN households h ON h.id = m.household_id
            ORDER BY m.created_at DESC
            """
        ).fetchall()
        writer.writerow(["Maintenance ID", "House ID", "Issue Type", "Priority", "Status", "Inspection Date", "Activity", "Remarks", "Created At", "Completed At"])
        for r in rows:
            writer.writerow(list(r))
    elif report_type == "hotspots":
        rows = conn.execute(
            """
            SELECT hr.hotspot_code, h.house_id, hr.location_text, hr.observed_condition,
                   hr.priority, hr.inspection_status, hr.inspection_remarks, hr.created_at
            FROM hotspot_reports hr
            LEFT JOIN households h ON h.id = hr.household_id
            ORDER BY hr.created_at DESC
            """
        ).fetchall()
        writer.writerow(["Hotspot ID", "House ID", "Location", "Condition", "Priority", "Inspection Status", "Remarks", "Created At"])
        for r in rows:
            writer.writerow(list(r))
    else:
        conn.close()
        flash("Unknown export report type.", "error")
        return redirect(url_for("analytics"))

    conn.close()
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=aquaguard_{report_type}.csv"},
    )


# ---------------------------------------------------------------------------
# JSON APIs (Community Dashboard Charts, Live Monitoring, ESP32 Hardware)
# ---------------------------------------------------------------------------
@app.route("/api/community-stats", methods=["GET"])
@login_required
def api_community_stats():
    conn = get_db()
    role = session.get("role")
    user_id = session.get("user_id")

    where_cmp = "WHERE resident_id = ?" if role == "resident" else ""
    params_cmp = (user_id,) if role == "resident" else ()

    status_rows = conn.execute(
        f"SELECT status, COUNT(*) AS cnt FROM complaints {where_cmp} GROUP BY status",
        params_cmp,
    ).fetchall()
    category_rows = conn.execute(
        f"SELECT category, COUNT(*) AS cnt FROM complaints {where_cmp} GROUP BY category",
        params_cmp,
    ).fetchall()
    monthly_rows = conn.execute(
        f"""
        SELECT strftime('%Y-%m', created_at) AS month, COUNT(*) AS cnt
        FROM complaints {where_cmp}
        GROUP BY strftime('%Y-%m', created_at)
        ORDER BY month ASC
        """,
        params_cmp,
    ).fetchall()

    households = get_accessible_households(conn)
    monitoring_summary = {"Normal": 0, "High Water Level": 0, "Low Flow": 0, "No Flow": 0, "Possible Leakage": 0, "No Data": 0}
    for h in households:
        st = h["latest_status"] or "No Data"
        monitoring_summary[st] = monitoring_summary.get(st, 0) + 1

    conn.close()

    return jsonify(
        {
            "complaint_status": {r["status"]: r["cnt"] for r in status_rows},
            "complaint_category": {r["category"]: r["cnt"] for r in category_rows},
            "monthly_trend": [{"month": r["month"], "count": r["cnt"]} for r in monthly_rows],
            "monitoring_summary": monitoring_summary,
        }
    )


@app.route("/api/monitoring/latest", methods=["GET"])
@login_required
def api_latest_monitoring():
    conn = get_db()
    refresh_device_offline_statuses(conn)
    households = [dict(row) for row in get_accessible_households(conn)]
    conn.close()
    return jsonify({"households": households})


@app.route("/api/households/<house_id>/readings", methods=["GET"])
@login_required
def api_household_readings(house_id):
    house_id = house_id.strip().upper()
    conn = get_db()
    refresh_device_offline_statuses(conn)
    household = conn.execute(
        "SELECT * FROM households WHERE house_id = ?", (house_id,)
    ).fetchone()

    if not household:
        conn.close()
        return jsonify({"error": f"Household {house_id} not found."}), 404

    if session.get("role") == "resident" and session.get("household_id") != household["id"]:
        conn.close()
        return jsonify({"error": "Access denied to other household telemetry."}), 403

    device = conn.execute(
        """
        SELECT device_id, is_active, connection_status, has_leakage_sensor, has_temp_sensor, last_seen_at
        FROM iot_devices
        WHERE household_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (household["id"],),
    ).fetchone()

    limit = min(max(request.args.get("limit", 25, type=int), 1), 100)
    rows = conn.execute(
        """
        SELECT sr.*, u.name AS recorded_by_name
        FROM sensor_readings sr
        LEFT JOIN users u ON u.id = sr.recorded_by
        WHERE sr.household_id = ?
        ORDER BY sr.recorded_at DESC, sr.id DESC
        LIMIT ?
        """,
        (household["id"], limit),
    ).fetchall()

    pending_alerts = conn.execute(
        """
        SELECT id, issue_type, description, priority, created_at
        FROM maintenance_records
        WHERE household_id = ? AND status = 'Pending'
        ORDER BY created_at DESC
        """,
        (household["id"],),
    ).fetchall()
    conn.close()

    readings_desc = [dict(r) for r in rows]
    readings_asc = list(reversed(readings_desc))

    return jsonify(
        {
            "household": dict(household),
            "device": dict(device) if device else None,
            "latest": readings_desc[0] if readings_desc else None,
            "history": readings_asc,
            "recent_desc": readings_desc,
            "pending_maintenance": [dict(a) for a in pending_alerts],
        }
    )


@app.route("/api/simulator/readings", methods=["POST"])
@roles_required("admin", "worker")
def api_submit_simulated_reading():
    payload = request.get_json(silent=True) or {}
    house_id = str(payload.get("house_id", "")).strip().upper()
    water_level_raw = payload.get("water_level")
    flow_rate_raw = payload.get("flow_rate")
    leakage_raw = payload.get("leakage_detected")
    temp_raw = payload.get("temperature_c")

    if not house_id:
        return jsonify({"error": "Household ID is required."}), 400

    water_level, flow_rate, temp_c, err = validate_sensor_inputs(water_level_raw, flow_rate_raw, temp_raw)
    if err:
        return jsonify({"error": err}), 400

    leakage_detected = None
    if leakage_raw in (True, 1, "1", "true", "True"):
        leakage_detected = 1
    elif leakage_raw in (False, 0, "0", "false", "False"):
        leakage_detected = 0

    conn = get_db()
    household = conn.execute(
        "SELECT * FROM households WHERE house_id = ?", (house_id,)
    ).fetchone()
    if not household:
        conn.close()
        return jsonify({"error": f"Household {house_id} not found."}), 404

    result = record_sensor_reading(
        conn,
        household,
        water_level,
        flow_rate,
        source="SIMULATED",
        device_id="SIMULATOR-WEB",
        recorded_by=session["user_id"],
        leakage_detected=leakage_detected,
        temperature_c=temp_c,
    )
    conn.close()

    return jsonify(
        {
            "message": "Simulated sensor reading recorded.",
            "reading": result["reading"],
            "maintenance_action": result["maintenance_action"],
            "maintenance_id": result["maintenance_id"],
        }
    ), 201


@app.route("/api/iot/sensor-data", methods=["POST"])
@app.route("/api/hardware/readings", methods=["POST"])
def api_iot_sensor_data():
    """
    Stage 5 ESP32 Hardware Telemetry Endpoint (POST /api/iot/sensor-data).
    Authenticates registered ESP32 devices using X-Device-Token (hashed in iot_devices)
    or optional AQUAGUARD_HARDWARE_API_KEY fallback.
    """
    payload = request.get_json(silent=True) or {}
    device_id = str(payload.get("device_id", "")).strip().upper()
    house_id = str(payload.get("house_id") or payload.get("household_id") or "").strip().upper()
    water_level_raw = payload.get("water_level")
    flow_rate_raw = payload.get("flow_rate")
    leakage_raw = payload.get("leakage_status", payload.get("leakage_detected"))
    temp_raw = payload.get("temperature_c")

    if not device_id or not house_id:
        return jsonify({"error": "device_id and house_id are required."}), 400

    water_level, flow_rate, temp_c, err = validate_sensor_inputs(water_level_raw, flow_rate_raw, temp_raw)
    if err:
        return jsonify({"error": err}), 400

    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE house_id = ?", (house_id,)).fetchone()
    if not household:
        conn.close()
        return jsonify({"error": f"Household {house_id} not found."}), 404

    device = conn.execute("SELECT * FROM iot_devices WHERE device_id = ?", (device_id,)).fetchone()
    if not device:
        conn.close()
        return jsonify({"error": f"Device {device_id} is not registered."}), 401

    if device["is_active"] != 1:
        conn.close()
        return jsonify({"error": f"Device {device_id} is disabled."}), 403

    if device["household_id"] != household["id"]:
        conn.close()
        return jsonify({"error": "Device is not associated with the specified household."}), 403

    provided_token = request.headers.get("X-Device-Token", "").strip()
    if not provided_token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            provided_token = auth_header[7:].strip()

    if not provided_token or not check_password_hash(device["device_token_hash"], provided_token):
        conn.close()
        return jsonify({"error": "Invalid or missing device authentication token."}), 401

    leakage_detected = None
    if leakage_raw in (True, 1, "1", "true", "True", "wet"):
        leakage_detected = 1
    elif leakage_raw in (False, 0, "0", "false", "False", "dry"):
        leakage_detected = 0

    conn.execute(
        """
        UPDATE iot_devices
        SET connection_status = 'Online',
            last_seen_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (device["id"],),
    )

    result = record_sensor_reading(
        conn,
        household,
        water_level,
        flow_rate,
        source="ESP32_HARDWARE",
        device_id=device_id,
        recorded_by=None,
        leakage_detected=leakage_detected,
        temperature_c=temp_c,
    )
    conn.close()

    return jsonify(
        {
            "message": "ESP32 hardware telemetry recorded.",
            "device_status": "Online",
            "reading": result["reading"],
            "maintenance_action": result["maintenance_action"],
            "maintenance_id": result["maintenance_id"],
        }
    ), 201




# ===========================================================================
# STAGE 7 – GREYWATER TREATMENT LIFECYCLE & SMART MAINTENANCE INTELLIGENCE
# ===========================================================================

TREATMENT_STAGE_NAMES = [
    "Greywater Collection",
    "Preliminary Filtration",
    "Treatment / Secondary Filtration",
    "Storage",
    "Reuse / Disposal",
]

FILTER_CONDITIONS = ["Good", "Fair", "Poor", "Requires Replacement"]
FILTER_STATUS_LABELS = {
    "Good": "Up to Date",
    "Fair": "Inspection Due",
    "Poor": "Maintenance Required",
    "Requires Replacement": "Replacement Recommended",
}
TREATMENT_STATUSES = ["Active", "Inactive", "Maintenance Required", "Under Inspection"]

FILTER_DISCLAIMER = (
    "Disclaimer: Unusual flow rates may indicate a need for inspection. "
    "AQUAGUARD does not confirm filter blockage from sensor readings alone. "
    "Filter condition must be assessed in person by a trained sanitation worker."
)


def _ensure_treatment_stages(conn, household_id):
    """Create the 5 treatment lifecycle stage rows for a household if they don't exist."""
    for i, name in enumerate(TREATMENT_STAGE_NAMES, start=1):
        conn.execute(
            """
            INSERT OR IGNORE INTO treatment_lifecycle_stages
                (household_id, stage_number, stage_name, system_type, current_status)
            VALUES (?, ?, ?, 'Standard', 'Active')
            """,
            (household_id, i, name),
        )
    conn.commit()


def _run_recommendation_rules(conn, household_id):
    """
    Run explainable rule-based maintenance recommendations for a household.
    Returns a list of (rule_name, reason, supporting_data, recommended_action) tuples
    for rules that fired. Skips rules already with an 'Open' or 'In Progress' recommendation.
    """
    fired = []
    now = datetime.now(timezone.utc)
    seven_days_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    two_days_ago = (now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    ninety_days_ago = (now - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")

    def already_open(rule_name):
        return conn.execute(
            """
            SELECT id FROM maintenance_recommendations
            WHERE household_id = ? AND rule_name = ? AND status IN ('Open', 'Accepted', 'Inspection Scheduled', 'In Progress')
            """,
            (household_id, rule_name),
        ).fetchone()

    # Rule 1: Repeated High Water Level
    rule = "Repeated High Water Level"
    if not already_open(rule):
        count = conn.execute(
            """
            SELECT COUNT(*) FROM sensor_readings
            WHERE household_id = ? AND status = 'High Water Level' AND recorded_at >= ?
            """,
            (household_id, seven_days_ago),
        ).fetchone()[0]
        if count >= 3:
            fired.append((
                rule,
                f"{count} 'High Water Level' readings detected in the last 7 days.",
                f"Alert count in last 7 days: {count}",
                "Inspect the greywater tank and overflow outlet system. Verify that the outlet pipe is unobstructed and the tank capacity is adequate.",
            ))

    # Rule 2: Low/No Flow Trend
    rule = "Low or No Flow Trend"
    if not already_open(rule):
        count = conn.execute(
            """
            SELECT COUNT(*) FROM sensor_readings
            WHERE household_id = ? AND status IN ('Low Flow', 'No Flow') AND recorded_at >= ?
            """,
            (household_id, seven_days_ago),
        ).fetchone()[0]
        if count >= 2:
            fired.append((
                rule,
                f"{count} low or no-flow readings detected in the last 7 days. This may indicate a need for filter or outlet inspection.",
                f"Low/No Flow alerts in last 7 days: {count}",
                f"Schedule filter and outlet inspection. {FILTER_DISCLAIMER}",
            ))

    # Rule 3: No Sensor Readings for 48 Hours
    rule = "No Recent Sensor Readings"
    if not already_open(rule):
        latest = conn.execute(
            """
            SELECT recorded_at FROM sensor_readings
            WHERE household_id = ?
            ORDER BY recorded_at DESC, id DESC
            LIMIT 1
            """,
            (household_id,),
        ).fetchone()
        if not latest or latest["recorded_at"] < two_days_ago:
            fired.append((
                rule,
                "No sensor readings recorded for this household in the last 48 hours.",
                f"Last reading: {latest['recorded_at'] if latest else 'None'}",
                "Check IoT device connectivity. If no hardware is installed, ensure regular manual readings are submitted.",
            ))

    # Rule 4: No Maintenance in 90 Days
    rule = "Routine Maintenance Overdue"
    if not already_open(rule):
        last_maint = conn.execute(
            """
            SELECT MAX(completed_at) AS last_done FROM maintenance_records
            WHERE household_id = ? AND status = 'Completed'
            """,
            (household_id,),
        ).fetchone()
        last_done = last_maint["last_done"] if last_maint else None
        if not last_done or last_done < ninety_days_ago:
            fired.append((
                rule,
                "No completed maintenance has been recorded for this household in the last 90 days.",
                f"Last completed maintenance: {last_done or 'Never'}",
                "Schedule a routine maintenance visit to inspect the greywater system.",
            ))

    # Rule 5: Pending Maintenance Older Than 14 Days
    rule = "Overdue Pending Maintenance"
    if not already_open(rule):
        fourteen_days_ago = (now - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")
        old_pending = conn.execute(
            """
            SELECT COUNT(*) FROM maintenance_records
            WHERE household_id = ? AND status = 'Pending' AND created_at < ?
            """,
            (household_id, fourteen_days_ago),
        ).fetchone()[0]
        if old_pending > 0:
            fired.append((
                rule,
                f"{old_pending} maintenance record(s) have been pending for more than 14 days.",
                f"Overdue pending records: {old_pending}",
                "Review and act on overdue maintenance records. Assign a sanitation worker if not already assigned.",
            ))

    # Rule 6: Filter Inspection Due
    rule = "Filter Inspection Due"
    if not already_open(rule):
        last_filter = conn.execute(
            """
            SELECT next_inspection_date FROM filter_maintenance
            WHERE household_id = ?
            ORDER BY inspection_date DESC
            LIMIT 1
            """,
            (household_id,),
        ).fetchone()
        if last_filter and last_filter["next_inspection_date"]:
            due_date = last_filter["next_inspection_date"]
            today_str = now.strftime("%Y-%m-%d")
            if due_date <= today_str:
                fired.append((
                    rule,
                    f"Filter inspection was due on {due_date}.",
                    f"Scheduled next inspection date: {due_date}",
                    "Conduct filter inspection and record condition in the Filter Maintenance section.",
                ))

    return fired


# ---------------------------------------------------------------------------
# Stage 7: Greywater Treatment Lifecycle Routes
# ---------------------------------------------------------------------------
@app.route("/treatment")
@roles_required("admin", "worker")
def treatment_lifecycle():
    conn = get_db()
    households = conn.execute(
        "SELECT id, house_id, owner_name, ward FROM households ORDER BY house_id ASC"
    ).fetchall()

    # Build a summary of lifecycle stage statuses per household
    lifecycle_summary = {}
    for h in households:
        _ensure_treatment_stages(conn, h["id"])
        stages = conn.execute(
            "SELECT * FROM treatment_lifecycle_stages WHERE household_id = ? ORDER BY stage_number ASC",
            (h["id"],),
        ).fetchall()
        needs_attention = any(s["current_status"] != "Active" for s in stages)
        lifecycle_summary[h["id"]] = {
            "stages": stages,
            "needs_attention": needs_attention,
        }

    conn.close()
    return render_template(
        "treatment.html",
        households=households,
        lifecycle_summary=lifecycle_summary,
        treatment_stage_names=TREATMENT_STAGE_NAMES,
        treatment_statuses=TREATMENT_STATUSES,
        disclaimer="AQUAGUARD does not measure treatment effectiveness. Inspection by trained personnel is required to assess actual system performance.",
    )


@app.route("/treatment/<int:house_pk>")
@roles_required("admin", "worker")
def treatment_detail(house_pk):
    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE id = ?", (house_pk,)).fetchone()
    if not household:
        conn.close()
        flash("Household not found.", "error")
        return redirect(url_for("treatment_lifecycle"))

    _ensure_treatment_stages(conn, house_pk)
    stages = conn.execute(
        "SELECT * FROM treatment_lifecycle_stages WHERE household_id = ? ORDER BY stage_number ASC",
        (house_pk,),
    ).fetchall()

    inspections = conn.execute(
        """
        SELECT ti.*, u.name AS inspector_name
        FROM treatment_inspections ti
        LEFT JOIN users u ON u.id = ti.inspector_id
        WHERE ti.household_id = ?
        ORDER BY ti.inspection_date DESC, ti.id DESC
        """,
        (house_pk,),
    ).fetchall()

    conn.close()
    return render_template(
        "treatment_detail.html",
        household=household,
        stages=stages,
        inspections=inspections,
        treatment_stage_names=TREATMENT_STAGE_NAMES,
        treatment_statuses=TREATMENT_STATUSES,
        disclaimer="AQUAGUARD does not measure treatment effectiveness. Inspection by trained personnel is required to assess actual system performance.",
    )


@app.route("/treatment/<int:house_pk>/inspect", methods=["POST"])
@roles_required("admin", "worker")
def record_treatment_inspection(house_pk):
    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE id = ?", (house_pk,)).fetchone()
    if not household:
        conn.close()
        flash("Household not found.", "error")
        return redirect(url_for("treatment_lifecycle"))

    stage_number = request.form.get("stage_number", "").strip()
    inspection_date = request.form.get("inspection_date", "").strip()
    stage_status = request.form.get("stage_status", "Active").strip()
    observations = request.form.get("observations", "").strip()
    action_taken = request.form.get("action_taken", "").strip()

    if not stage_number.isdigit() or int(stage_number) not in range(1, 6):
        conn.close()
        flash("Invalid stage number.", "error")
        return redirect(url_for("treatment_detail", house_pk=house_pk))

    if not inspection_date:
        conn.close()
        flash("Inspection date is required.", "error")
        return redirect(url_for("treatment_detail", house_pk=house_pk))

    stage_num = int(stage_number)

    _ensure_treatment_stages(conn, house_pk)
    conn.execute(
        """
        INSERT INTO treatment_inspections
            (household_id, stage_number, inspector_id, inspection_date, stage_status, observations, action_taken)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (house_pk, stage_num, session["user_id"], inspection_date, stage_status, observations, action_taken),
    )

    conn.execute(
        """
        UPDATE treatment_lifecycle_stages
        SET current_status = ?, last_inspection_date = ?, observations = ?
        WHERE household_id = ? AND stage_number = ?
        """,
        (stage_status, inspection_date, observations or None, house_pk, stage_num),
    )
    conn.commit()

    # Notify admin if stage needs attention
    if stage_status in ("Maintenance Required", "Under Inspection"):
        stage_name = TREATMENT_STAGE_NAMES[stage_num - 1]
        create_notification(
            conn,
            "Treatment Alert",
            f"Treatment Stage Issue – {household['house_id']}",
            f"Stage {stage_num} ({stage_name}) reported as '{stage_status}' during inspection on {inspection_date}.",
            link_url=f"/treatment/{house_pk}",
            target_role="admin",
            household_id=house_pk,
        )
        conn.commit()

    conn.close()
    flash(f"Inspection recorded for Stage {stage_num} ({TREATMENT_STAGE_NAMES[stage_num - 1]}).", "success")
    return redirect(url_for("treatment_detail", house_pk=house_pk))


# ---------------------------------------------------------------------------
# Stage 7: Filter Maintenance Tracking Routes
# ---------------------------------------------------------------------------
@app.route("/filter-maintenance")
@roles_required("admin", "worker")
def filter_maintenance_list():
    conn = get_db()
    households = conn.execute(
        "SELECT id, house_id, owner_name, ward FROM households ORDER BY house_id ASC"
    ).fetchall()

    settings = get_system_settings(conn)
    interval_days = settings["filter_inspection_interval_days"]

    summary = {}
    for h in households:
        last = conn.execute(
            """
            SELECT * FROM filter_maintenance
            WHERE household_id = ?
            ORDER BY inspection_date DESC
            LIMIT 1
            """,
            (h["id"],),
        ).fetchone()
        summary[h["id"]] = last

    conn.close()
    return render_template(
        "filter_maintenance.html",
        households=households,
        summary=summary,
        filter_conditions=FILTER_CONDITIONS,
        filter_status_labels=FILTER_STATUS_LABELS,
        interval_days=interval_days,
        disclaimer=FILTER_DISCLAIMER,
    )


@app.route("/filter-maintenance/<int:house_pk>")
@roles_required("admin", "worker")
def filter_maintenance_detail(house_pk):
    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE id = ?", (house_pk,)).fetchone()
    if not household:
        conn.close()
        flash("Household not found.", "error")
        return redirect(url_for("filter_maintenance_list"))

    settings = get_system_settings(conn)
    interval_days = settings["filter_inspection_interval_days"]

    records = conn.execute(
        """
        SELECT fm.*, u.name AS inspector_name
        FROM filter_maintenance fm
        LEFT JOIN users u ON u.id = fm.inspector_id
        WHERE fm.household_id = ?
        ORDER BY fm.inspection_date DESC, fm.id DESC
        """,
        (house_pk,),
    ).fetchall()

    conn.close()
    return render_template(
        "filter_maintenance_detail.html",
        household=household,
        records=records,
        filter_conditions=FILTER_CONDITIONS,
        filter_status_labels=FILTER_STATUS_LABELS,
        interval_days=interval_days,
        disclaimer=FILTER_DISCLAIMER,
    )


@app.route("/filter-maintenance/<int:house_pk>/record", methods=["POST"])
@roles_required("admin", "worker")
def record_filter_inspection(house_pk):
    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE id = ?", (house_pk,)).fetchone()
    if not household:
        conn.close()
        flash("Household not found.", "error")
        return redirect(url_for("filter_maintenance_list"))

    inspection_date = request.form.get("inspection_date", "").strip()
    filter_condition = request.form.get("filter_condition", "").strip()
    maintenance_performed = request.form.get("maintenance_performed", "").strip()
    replacement_required = 1 if request.form.get("replacement_required") == "yes" else 0
    next_inspection_date = request.form.get("next_inspection_date", "").strip() or None
    remarks = request.form.get("remarks", "").strip() or None

    if not inspection_date:
        conn.close()
        flash("Inspection date is required.", "error")
        return redirect(url_for("filter_maintenance_detail", house_pk=house_pk))

    if filter_condition not in FILTER_CONDITIONS:
        conn.close()
        flash("Invalid filter condition selected.", "error")
        return redirect(url_for("filter_maintenance_detail", house_pk=house_pk))

    conn.execute(
        """
        INSERT INTO filter_maintenance
            (household_id, inspector_id, inspection_date, filter_condition,
             maintenance_performed, replacement_required, next_inspection_date, remarks)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (house_pk, session["user_id"], inspection_date, filter_condition,
         maintenance_performed or None, replacement_required, next_inspection_date, remarks),
    )
    conn.commit()

    if replacement_required:
        create_notification(
            conn,
            "Filter Alert",
            f"Filter Replacement Recommended – {household['house_id']}",
            f"Filter inspection on {inspection_date} indicates replacement is recommended. Condition: {filter_condition}.",
            link_url=f"/filter-maintenance/{house_pk}",
            target_role="admin",
            household_id=house_pk,
        )
        conn.commit()

    conn.close()
    flash(f"Filter inspection recorded for {household['house_id']}.", "success")
    return redirect(url_for("filter_maintenance_detail", house_pk=house_pk))


# ---------------------------------------------------------------------------
# Stage 7: Smart Maintenance Recommendations
# ---------------------------------------------------------------------------
@app.route("/recommendations")
@roles_required("admin", "worker")
def recommendations_list():
    conn = get_db()
    role = session.get("role")

    recs = conn.execute(
        """
        SELECT mr.*, h.house_id, h.owner_name, h.ward
        FROM maintenance_recommendations mr
        JOIN households h ON h.id = mr.household_id
        ORDER BY mr.generated_at DESC, mr.id DESC
        """,
    ).fetchall()

    households = conn.execute(
        "SELECT id, house_id, owner_name FROM households ORDER BY house_id ASC"
    ).fetchall()

    conn.close()
    return render_template(
        "recommendations.html",
        recommendations=recs,
        households=households,
        role=role,
    )


@app.route("/recommendations/generate", methods=["POST"])
@roles_required("admin")
def generate_recommendations():
    house_id_filter = request.form.get("household_id", "").strip()
    conn = get_db()

    if house_id_filter and house_id_filter.isdigit():
        households = conn.execute(
            "SELECT id, house_id FROM households WHERE id = ?", (int(house_id_filter),)
        ).fetchall()
    else:
        households = conn.execute("SELECT id, house_id FROM households ORDER BY house_id ASC").fetchall()

    total_created = 0
    for h in households:
        fired_rules = _run_recommendation_rules(conn, h["id"])
        for rule_name, reason, supporting_data, recommended_action in fired_rules:
            conn.execute(
                """
                INSERT INTO maintenance_recommendations
                    (household_id, rule_name, reason, supporting_data, recommended_action, status)
                VALUES (?, ?, ?, ?, ?, 'Open')
                """,
                (h["id"], rule_name, reason, supporting_data, recommended_action),
            )
            total_created += 1

    conn.commit()
    conn.close()

    if total_created:
        flash(f"{total_created} new recommendation(s) generated by the rule engine.", "success")
    else:
        flash("No new recommendations triggered. All rules are either satisfied or already have open recommendations.", "info")
    return redirect(url_for("recommendations_list"))


@app.route("/recommendations/<int:rec_id>/update", methods=["POST"])
@roles_required("admin", "worker")
def update_recommendation(rec_id):
    conn = get_db()
    rec = conn.execute("SELECT * FROM maintenance_recommendations WHERE id = ?", (rec_id,)).fetchone()
    if not rec:
        conn.close()
        flash("Recommendation not found.", "error")
        return redirect(url_for("recommendations_list"))

    new_status = request.form.get("status", "").strip()
    worker_notes = request.form.get("worker_notes", "").strip() or None
    allowed_statuses = [
        "Open",
        "Accepted",
        "Inspection Scheduled",
        "Completed",
        "Not Required",
        "In Progress",
        "Resolved",
        "Dismissed",
    ]

    if new_status not in allowed_statuses:
        conn.close()
        flash("Invalid status value.", "error")
        return redirect(url_for("recommendations_list"))

    conn.execute(
        """
        UPDATE maintenance_recommendations
        SET status = ?, worker_notes = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (new_status, worker_notes, rec_id),
    )
    conn.commit()
    conn.close()
    flash(f"Recommendation updated to '{new_status}'.", "success")
    return redirect(url_for("recommendations_list"))


# ---------------------------------------------------------------------------
# Stage 7: Maintenance Scheduling Calendar
# ---------------------------------------------------------------------------
@app.route("/schedules")
@roles_required("admin", "worker")
def maintenance_schedules():
    conn = get_db()
    role = session.get("role")
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Auto-mark overdue schedules
    conn.execute(
        """
        UPDATE maintenance_schedules
        SET status = 'Overdue'
        WHERE status = 'Scheduled' AND due_date < ?
        """,
        (today_str,),
    )
    conn.commit()

    schedules = conn.execute(
        """
        SELECT ms.*, h.house_id, h.owner_name, h.ward,
               u.name AS worker_name
        FROM maintenance_schedules ms
        JOIN households h ON h.id = ms.household_id
        LEFT JOIN users u ON u.id = ms.assigned_worker_id
        ORDER BY ms.due_date ASC, ms.id DESC
        """,
    ).fetchall()

    households = conn.execute(
        "SELECT id, house_id, owner_name FROM households ORDER BY house_id ASC"
    ).fetchall()
    workers = conn.execute(
        "SELECT id, name FROM users WHERE role = 'worker' ORDER BY name ASC"
    ).fetchall()

    conn.close()
    return render_template(
        "schedules.html",
        schedules=schedules,
        households=households,
        workers=workers,
        role=role,
        today=today_str,
    )


@app.route("/schedules/create", methods=["POST"])
@roles_required("admin")
def create_schedule():
    household_db_id = request.form.get("household_id", "").strip()
    issue_type = request.form.get("issue_type", "").strip()
    description = request.form.get("description", "").strip()
    due_date = request.form.get("due_date", "").strip()
    priority = request.form.get("priority", "Medium").strip()
    assigned_worker_id = request.form.get("assigned_worker_id", "").strip() or None

    if not household_db_id.isdigit() or not issue_type or not description or not due_date:
        flash("Household, issue type, description, and due date are required.", "error")
        return redirect(url_for("maintenance_schedules"))

    if priority not in ["Low", "Medium", "High"]:
        priority = "Medium"

    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE id = ?", (int(household_db_id),)).fetchone()
    if not household:
        conn.close()
        flash("Household not found.", "error")
        return redirect(url_for("maintenance_schedules"))

    duplicate = conn.execute(
        """
        SELECT id, due_date, status FROM maintenance_schedules
        WHERE household_id = ? AND LOWER(issue_type) = LOWER(?)
          AND status IN ('Scheduled', 'In Progress', 'Overdue')
        LIMIT 1
        """,
        (household["id"], issue_type),
    ).fetchone()
    if duplicate:
        conn.close()
        flash(
            f"Duplicate prevented: {household['house_id']} already has an active '{issue_type}' schedule (#{duplicate['id']}, due {duplicate['due_date']}, {duplicate['status']}).",
            "info",
        )
        return redirect(url_for("maintenance_schedules"))

    worker_id = int(assigned_worker_id) if assigned_worker_id and assigned_worker_id.isdigit() else None

    conn.execute(
        """
        INSERT INTO maintenance_schedules
            (household_id, created_by, assigned_worker_id, issue_type, description, due_date, priority, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'Scheduled')
        """,
        (household["id"], session["user_id"], worker_id, issue_type, description, due_date, priority),
    )
    conn.commit()

    if worker_id:
        create_notification(
            conn,
            "Schedule",
            f"Maintenance Scheduled – {household['house_id']}",
            f"You have been assigned a maintenance task: {issue_type} due on {due_date}.",
            link_url="/schedules",
            user_id=worker_id,
            household_id=household["id"],
        )
        conn.commit()

    conn.close()
    flash(f"Maintenance schedule created for {household['house_id']}.", "success")
    return redirect(url_for("maintenance_schedules"))


@app.route("/schedules/<int:sched_id>/complete", methods=["POST"])
@roles_required("admin", "worker")
def complete_schedule(sched_id):
    conn = get_db()
    sched = conn.execute("SELECT * FROM maintenance_schedules WHERE id = ?", (sched_id,)).fetchone()
    if not sched:
        conn.close()
        flash("Schedule not found.", "error")
        return redirect(url_for("maintenance_schedules"))

    new_status = request.form.get("status", "Completed").strip()
    inspection_notes = request.form.get("inspection_notes", "").strip() or None

    if new_status not in ["In Progress", "Completed", "Cancelled"]:
        new_status = "Completed"

    completed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if new_status == "Completed" else None

    conn.execute(
        """
        UPDATE maintenance_schedules
        SET status = ?, inspection_notes = ?, completed_at = ?
        WHERE id = ?
        """,
        (new_status, inspection_notes, completed_at, sched_id),
    )
    conn.commit()
    conn.close()
    flash(f"Schedule #{sched_id} updated to '{new_status}'.", "success")
    return redirect(url_for("maintenance_schedules"))


# ===========================================================================
# STAGE 8 – IMPACT DASHBOARD, INSIGHTS, AWARENESS, SETTINGS & DEMO MODE
# ===========================================================================

# ---------------------------------------------------------------------------
# Stage 8: Healthy Village Impact Dashboard
# ---------------------------------------------------------------------------
@app.route("/impact-dashboard")
@roles_required("admin")
def impact_dashboard():
    conn = get_db()
    refresh_device_offline_statuses(conn)

    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    drill_house_id = request.args.get("household_id", "").strip()

    # Default: last 30 days
    now = datetime.now(timezone.utc)
    if not date_from:
        date_from = (now - timedelta(days=30)).strftime("%Y-%m-%d")
    if not date_to:
        date_to = now.strftime("%Y-%m-%d")

    dt_from = date_from + " 00:00:00"
    dt_to = date_to + " 23:59:59"
    today_str = now.strftime("%Y-%m-%d")
    fourteen_days_ago = (now - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")

    total_households = conn.execute(
        "SELECT COUNT(*) FROM households WHERE house_id NOT LIKE 'DEMO%'"
    ).fetchone()[0]

    households_monitored = conn.execute(
        """
        SELECT COUNT(DISTINCT sr.household_id)
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE h.house_id NOT LIKE 'DEMO%' AND sr.recorded_at BETWEEN ? AND ?
        """,
        (dt_from, dt_to),
    ).fetchone()[0]

    total_readings = conn.execute(
        """
        SELECT COUNT(*) FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE h.house_id NOT LIKE 'DEMO%' AND sr.recorded_at BETWEEN ? AND ?
        """,
        (dt_from, dt_to),
    ).fetchone()[0]

    alert_readings = conn.execute(
        """
        SELECT COUNT(*) FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE h.house_id NOT LIKE 'DEMO%' AND sr.is_alert = 1 AND sr.recorded_at BETWEEN ? AND ?
        """,
        (dt_from, dt_to),
    ).fetchone()[0]

    normal_readings = total_readings - alert_readings
    normal_pct = round((normal_readings / total_readings * 100), 1) if total_readings > 0 else 0

    complaints_resolved = conn.execute(
        "SELECT COUNT(*) FROM complaints WHERE status = 'Resolved' AND updated_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    complaints_total = conn.execute(
        "SELECT COUNT(*) FROM complaints WHERE created_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    hotspots_reported = conn.execute(
        "SELECT COUNT(*) FROM hotspot_reports WHERE created_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    hotspot_inspections_completed = conn.execute(
        """
        SELECT COUNT(*) FROM hotspot_reports
        WHERE inspection_status IN ('Inspection Completed', 'Resolved') AND updated_at BETWEEN ? AND ?
        """,
        (dt_from, dt_to),
    ).fetchone()[0]

    hotspots_resolved = conn.execute(
        "SELECT COUNT(*) FROM hotspot_reports WHERE inspection_status = 'Resolved' AND updated_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    maintenance_completed = conn.execute(
        "SELECT COUNT(*) FROM maintenance_records WHERE status = 'Completed' AND completed_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    filter_inspections = conn.execute(
        "SELECT COUNT(*) FROM filter_maintenance WHERE inspection_date BETWEEN ? AND ?",
        (date_from, date_to),
    ).fetchone()[0]

    treatment_inspections = conn.execute(
        "SELECT COUNT(*) FROM treatment_inspections WHERE inspection_date BETWEEN ? AND ?",
        (date_from, date_to),
    ).fetchone()[0]

    schedule_completed = conn.execute(
        "SELECT COUNT(*) FROM maintenance_schedules WHERE status = 'Completed' AND completed_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    overdue_maintenance_households = conn.execute(
        """
        SELECT COUNT(DISTINCT hid) FROM (
            SELECT household_id AS hid FROM maintenance_schedules
            WHERE status = 'Overdue' OR (status = 'Scheduled' AND due_date < ?)
            UNION
            SELECT household_id AS hid FROM maintenance_records
            WHERE status = 'Pending' AND created_at < ?
        )
        """,
        (today_str, fourteen_days_ago),
    ).fetchone()[0]

    devices_online = conn.execute(
        "SELECT COUNT(*) FROM iot_devices WHERE connection_status = 'Online' AND is_active = 1"
    ).fetchone()[0]

    awareness_posts_active = conn.execute(
        "SELECT COUNT(*) FROM awareness_posts WHERE is_published = 1"
    ).fetchone()[0]

    feedback_count = conn.execute(
        "SELECT COUNT(*) FROM sanitation_feedback WHERE submitted_at BETWEEN ? AND ?",
        (dt_from, dt_to),
    ).fetchone()[0]

    # Daily alert trend within range
    daily_alerts = conn.execute(
        """
        SELECT DATE(sr.recorded_at) AS day, COUNT(*) AS cnt
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE h.house_id NOT LIKE 'DEMO%' AND sr.is_alert = 1 AND sr.recorded_at BETWEEN ? AND ?
        GROUP BY day
        ORDER BY day ASC
        """,
        (dt_from, dt_to),
    ).fetchall()

    # Status distribution
    status_dist = conn.execute(
        """
        SELECT sr.status, COUNT(*) AS cnt
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE h.house_id NOT LIKE 'DEMO%' AND sr.recorded_at BETWEEN ? AND ?
        GROUP BY sr.status
        """,
        (dt_from, dt_to),
    ).fetchall()

    # Household-level breakdown for drill-down
    household_breakdown = conn.execute(
        """
        SELECT h.id, h.house_id, h.owner_name, h.ward,
               (SELECT COUNT(*) FROM sensor_readings sr WHERE sr.household_id = h.id AND sr.recorded_at BETWEEN ? AND ?) AS readings_cnt,
               (SELECT COUNT(*) FROM sensor_readings sr WHERE sr.household_id = h.id AND sr.is_alert = 1 AND sr.recorded_at BETWEEN ? AND ?) AS alerts_cnt,
               (SELECT COUNT(*) FROM complaints c WHERE c.household_id = h.id AND c.created_at BETWEEN ? AND ?) AS complaints_cnt,
               (SELECT COUNT(*) FROM maintenance_records m WHERE m.household_id = h.id AND m.status = 'Completed' AND m.completed_at BETWEEN ? AND ?) AS maint_done_cnt,
               (SELECT COUNT(*) FROM maintenance_schedules ms WHERE ms.household_id = h.id AND (ms.status = 'Overdue' OR (ms.status = 'Scheduled' AND ms.due_date < ?))) AS overdue_cnt
        FROM households h
        WHERE h.house_id NOT LIKE 'DEMO%'
        ORDER BY h.house_id ASC
        """,
        (dt_from, dt_to, dt_from, dt_to, dt_from, dt_to, dt_from, dt_to, today_str),
    ).fetchall()

    drill_household = None
    drill_readings = []
    drill_complaints = []
    drill_maintenance = []
    if drill_house_id and drill_house_id.isdigit():
        drill_household = conn.execute(
            "SELECT * FROM households WHERE id = ?", (int(drill_house_id),)
        ).fetchone()
        if drill_household:
            drill_readings = conn.execute(
                """
                SELECT * FROM sensor_readings
                WHERE household_id = ? AND recorded_at BETWEEN ? AND ?
                ORDER BY recorded_at DESC LIMIT 20
                """,
                (drill_household["id"], dt_from, dt_to),
            ).fetchall()
            drill_complaints = conn.execute(
                """
                SELECT * FROM complaints
                WHERE household_id = ? AND created_at BETWEEN ? AND ?
                ORDER BY created_at DESC
                """,
                (drill_household["id"], dt_from, dt_to),
            ).fetchall()
            drill_maintenance = conn.execute(
                """
                SELECT * FROM maintenance_records
                WHERE household_id = ?
                ORDER BY created_at DESC LIMIT 15
                """,
                (drill_household["id"],),
            ).fetchall()

    settings = get_system_settings(conn)
    conn.close()

    return render_template(
        "impact_dashboard.html",
        date_from=date_from,
        date_to=date_to,
        total_households=total_households,
        households_monitored=households_monitored,
        total_readings=total_readings,
        alert_readings=alert_readings,
        normal_readings=normal_readings,
        normal_pct=normal_pct,
        complaints_resolved=complaints_resolved,
        complaints_total=complaints_total,
        hotspots_reported=hotspots_reported,
        hotspot_inspections_completed=hotspot_inspections_completed,
        hotspots_resolved=hotspots_resolved,
        maintenance_completed=maintenance_completed,
        filter_inspections=filter_inspections,
        treatment_inspections=treatment_inspections,
        schedule_completed=schedule_completed,
        overdue_maintenance_households=overdue_maintenance_households,
        devices_online=devices_online,
        awareness_posts_active=awareness_posts_active,
        feedback_count=feedback_count,
        daily_alerts=daily_alerts,
        status_dist=status_dist,
        household_breakdown=household_breakdown,
        drill_household=drill_household,
        drill_readings=drill_readings,
        drill_complaints=drill_complaints,
        drill_maintenance=drill_maintenance,
        settings=settings,
    )


# ---------------------------------------------------------------------------
# Stage 8: Greywater Management Insights
# ---------------------------------------------------------------------------
@app.route("/insights")
@roles_required("admin")
def management_insights():
    conn = get_db()

    # Most frequent alert type per household
    alert_summary = conn.execute(
        """
        SELECT h.house_id, h.owner_name, sr.status AS alert_type, COUNT(*) AS cnt
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE sr.is_alert = 1 AND h.house_id NOT LIKE 'DEMO%'
        GROUP BY sr.household_id, sr.status
        ORDER BY cnt DESC
        """,
    ).fetchall()

    # Households with most repeated issues
    top_alert_households = conn.execute(
        """
        SELECT h.house_id, h.owner_name, h.ward, COUNT(*) AS total_alerts
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE sr.is_alert = 1 AND h.house_id NOT LIKE 'DEMO%'
        GROUP BY sr.household_id
        ORDER BY total_alerts DESC
        LIMIT 5
        """,
    ).fetchall()

    # Historical water-level & flow trends (daily averages where data exists)
    monitoring_trends = conn.execute(
        """
        SELECT DATE(sr.recorded_at) AS day,
               ROUND(AVG(sr.water_level), 1) AS avg_level,
               ROUND(AVG(sr.flow_rate), 2) AS avg_flow,
               COUNT(*) AS reading_count
        FROM sensor_readings sr
        JOIN households h ON h.id = sr.household_id
        WHERE h.house_id NOT LIKE 'DEMO%'
        GROUP BY day
        ORDER BY day ASC
        LIMIT 30
        """
    ).fetchall()

    # Repeated overflow reports (complaints + high water level alerts)
    overflow_reports = conn.execute(
        """
        SELECT h.house_id, h.owner_name, h.ward,
               (SELECT COUNT(*) FROM complaints c WHERE c.household_id = h.id AND c.category = 'Wastewater Overflow') AS overflow_complaints,
               (SELECT COUNT(*) FROM sensor_readings sr WHERE sr.household_id = h.id AND sr.status = 'High Water Level') AS high_level_alerts
        FROM households h
        WHERE h.house_id NOT LIKE 'DEMO%'
        ORDER BY (overflow_complaints + high_level_alerts) DESC
        LIMIT 10
        """
    ).fetchall()

    # Maintenance frequency per household
    maintenance_frequency = conn.execute(
        """
        SELECT h.house_id, h.owner_name, h.ward,
               (SELECT COUNT(*) FROM maintenance_records m WHERE m.household_id = h.id AND m.status = 'Completed') AS completed_count,
               (SELECT COUNT(*) FROM maintenance_records m WHERE m.household_id = h.id AND m.status = 'Pending') AS pending_count,
               (SELECT COUNT(*) FROM filter_maintenance fm WHERE fm.household_id = h.id) AS filter_checks
        FROM households h
        WHERE h.house_id NOT LIKE 'DEMO%'
        ORDER BY (completed_count + pending_count) DESC
        """
    ).fetchall()

    # Ward-level areas requiring sanitation attention
    ward_attention = conn.execute(
        """
        SELECT h.ward,
               COUNT(DISTINCT h.id) AS household_count,
               (SELECT COUNT(*) FROM sensor_readings sr JOIN households h2 ON h2.id = sr.household_id WHERE h2.ward = h.ward AND sr.is_alert = 1) AS alert_count,
               (SELECT COUNT(*) FROM complaints c JOIN households h2 ON h2.id = c.household_id WHERE h2.ward = h.ward AND c.status != 'Resolved') AS open_complaints
        FROM households h
        WHERE h.house_id NOT LIKE 'DEMO%'
        GROUP BY h.ward
        ORDER BY (alert_count + open_complaints) DESC
        """
    ).fetchall()

    # Recent filter inspections
    recent_filters = conn.execute(
        """
        SELECT fm.*, h.house_id, h.owner_name, u.name AS inspector_name
        FROM filter_maintenance fm
        JOIN households h ON h.id = fm.household_id
        LEFT JOIN users u ON u.id = fm.inspector_id
        ORDER BY fm.inspection_date DESC
        LIMIT 20
        """,
    ).fetchall()

    # Open recommendations
    open_recs = conn.execute(
        """
        SELECT mr.*, h.house_id, h.owner_name
        FROM maintenance_recommendations mr
        JOIN households h ON h.id = mr.household_id
        WHERE mr.status IN ('Open', 'Accepted', 'Inspection Scheduled', 'In Progress')
        ORDER BY mr.generated_at DESC
        """,
    ).fetchall()

    # Complaint resolution summary
    complaint_resolution = conn.execute(
        """
        SELECT category, COUNT(*) AS total,
               SUM(CASE WHEN status = 'Resolved' THEN 1 ELSE 0 END) AS resolved
        FROM complaints
        GROUP BY category
        """,
    ).fetchall()

    conn.close()
    return render_template(
        "insights.html",
        alert_summary=alert_summary,
        top_alert_households=top_alert_households,
        monitoring_trends=monitoring_trends,
        overflow_reports=overflow_reports,
        maintenance_frequency=maintenance_frequency,
        ward_attention=ward_attention,
        recent_filters=recent_filters,
        open_recs=open_recs,
        complaint_resolution=complaint_resolution,
    )


# ---------------------------------------------------------------------------
# Stage 8: Community Awareness Posts
# ---------------------------------------------------------------------------
@app.route("/awareness")
@login_required
def awareness():
    conn = get_db()
    role = session.get("role")
    user_id = session.get("user_id")

    if role == "admin":
        posts = conn.execute(
            "SELECT * FROM awareness_posts ORDER BY created_at DESC"
        ).fetchall()
    else:
        posts = conn.execute(
            "SELECT * FROM awareness_posts WHERE is_published = 1 ORDER BY published_at DESC"
        ).fetchall()

    # Feedback for each post
    feedback_map = {}
    for post in posts:
        feedback_map[post["id"]] = conn.execute(
            """
            SELECT sf.*, u.name AS user_name
            FROM sanitation_feedback sf
            LEFT JOIN users u ON u.id = sf.user_id
            WHERE sf.post_id = ?
            ORDER BY sf.submitted_at DESC
            """,
            (post["id"],),
        ).fetchall()

    # User's own feedback post IDs (to prevent duplicate)
    already_submitted = set()
    if user_id:
        rows = conn.execute(
            "SELECT post_id FROM sanitation_feedback WHERE user_id = ?", (user_id,)
        ).fetchall()
        already_submitted = {r["post_id"] for r in rows}

    awareness_categories = [
        "Greywater Management",
        "Household Hygiene",
        "Drainage Maintenance",
        "Stagnant-Water Prevention",
        "Water Conservation",
        "Greywater Reuse",
        "Sanitation Health",
        "Filter Maintenance",
        "General",
    ]
    hygiene_reminders = conn.execute(
        "SELECT * FROM hygiene_reminders WHERE is_published = 1 ORDER BY published_at DESC LIMIT 10"
    ).fetchall()
    my_complaints = []
    my_hotspots = []
    if user_id:
        my_complaints = conn.execute(
            """
            SELECT c.complaint_code, c.category, c.status, c.priority, c.created_at, h.house_id
            FROM complaints c
            LEFT JOIN households h ON h.id = c.household_id
            WHERE c.resident_id = ?
            ORDER BY c.created_at DESC LIMIT 10
            """,
            (user_id,),
        ).fetchall()
        my_hotspots = conn.execute(
            """
            SELECT hotspot_code, observed_condition, inspection_status, location_text, created_at
            FROM hotspot_reports
            WHERE reported_by = ?
            ORDER BY created_at DESC LIMIT 10
            """,
            (user_id,),
        ).fetchall()
    conn.close()

    return render_template(
        "awareness.html",
        posts=posts,
        feedback_map=feedback_map,
        already_submitted=already_submitted,
        role=role,
        awareness_categories=awareness_categories,
        hygiene_reminders=hygiene_reminders,
        my_complaints=my_complaints,
        my_hotspots=my_hotspots,
    )


@app.route("/awareness/publish", methods=["POST"])
@roles_required("admin")
def publish_awareness_post():
    category = request.form.get("category", "General").strip()
    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()
    is_published = 1 if request.form.get("is_published") == "1" else 0

    if not title or not content:
        flash("Title and content are required.", "error")
        return redirect(url_for("awareness"))

    published_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if is_published else None

    conn = get_db()
    conn.execute(
        """
        INSERT INTO awareness_posts (category, title, content, published_by, is_published, published_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (category, title, content, session["user_id"], is_published, published_at),
    )
    conn.commit()
    conn.close()
    flash(f"Awareness post '{title}' {'published' if is_published else 'saved as draft'}.", "success")
    return redirect(url_for("awareness"))


@app.route("/awareness/<int:post_id>/toggle", methods=["POST"])
@roles_required("admin")
def toggle_awareness_post(post_id):
    conn = get_db()
    post = conn.execute("SELECT * FROM awareness_posts WHERE id = ?", (post_id,)).fetchone()
    if not post:
        conn.close()
        flash("Post not found.", "error")
        return redirect(url_for("awareness"))

    new_published = 0 if post["is_published"] else 1
    published_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if new_published else post["published_at"]
    conn.execute(
        "UPDATE awareness_posts SET is_published = ?, published_at = ? WHERE id = ?",
        (new_published, published_at, post_id),
    )
    conn.commit()
    conn.close()
    status_word = "published" if new_published else "unpublished"
    flash(f"Post '{post['title']}' {status_word}.", "success")
    return redirect(url_for("awareness"))


@app.route("/feedback/submit", methods=["POST"])
@login_required
def submit_feedback():
    post_id_raw = request.form.get("post_id", "").strip()
    feedback_text = request.form.get("feedback_text", "").strip()
    helpful = 1 if request.form.get("helpful") == "1" else 0

    if not post_id_raw.isdigit() or not feedback_text:
        flash("Feedback text is required.", "error")
        return redirect(url_for("awareness"))

    post_id = int(post_id_raw)
    user_id = session["user_id"]

    conn = get_db()
    # Check post exists and is published
    post = conn.execute(
        "SELECT * FROM awareness_posts WHERE id = ? AND is_published = 1", (post_id,)
    ).fetchone()
    if not post:
        conn.close()
        flash("Post not found or not published.", "error")
        return redirect(url_for("awareness"))

    existing = conn.execute(
        "SELECT id FROM sanitation_feedback WHERE post_id = ? AND user_id = ?",
        (post_id, user_id),
    ).fetchone()
    if existing:
        conn.close()
        flash("You have already submitted feedback for this post.", "info")
        return redirect(url_for("awareness"))

    conn.execute(
        "INSERT INTO sanitation_feedback (post_id, user_id, feedback_text, helpful) VALUES (?, ?, ?, ?)",
        (post_id, user_id, feedback_text, helpful),
    )
    conn.commit()
    conn.close()
    flash("Thank you for your feedback.", "success")
    return redirect(url_for("awareness"))


# ---------------------------------------------------------------------------
# Stage 8: System Settings
# ---------------------------------------------------------------------------
@app.route("/settings", methods=["GET", "POST"])
@roles_required("admin")
def system_settings_page():
    conn = get_db()

    if request.method == "POST":
        village_name = request.form.get("village_name", "Periyar Nagar").strip() or "Periyar Nagar"
        app_name = request.form.get("app_name", "AQUAGUARD").strip() or "AQUAGUARD"
        default_language = request.form.get("default_language", "en").strip()
        if default_language not in ("en", "ta"):
            default_language = "en"
        try:
            filter_interval = int(request.form.get("filter_inspection_interval_days", "90"))
            if filter_interval < 1 or filter_interval > 365:
                raise ValueError
        except ValueError:
            filter_interval = 90
        enable_worker = 1 if request.form.get("enable_worker_notifications") == "1" else 0
        enable_resident = 1 if request.form.get("enable_resident_notifications") == "1" else 0

        # Also update alert thresholds from same form
        try:
            high_pct = float(request.form.get("high_water_level_pct", "90"))
            no_flow_lpm = float(request.form.get("no_flow_lpm", "0.1"))
            low_ratio = float(request.form.get("low_flow_ratio", "0.5"))
            offline_min = int(request.form.get("offline_minutes", "15"))
        except (TypeError, ValueError):
            high_pct, no_flow_lpm, low_ratio, offline_min = 90.0, 0.1, 0.5, 15

        conn.execute(
            """
            INSERT OR REPLACE INTO system_settings
                (id, village_name, app_name, default_language, filter_inspection_interval_days,
                 enable_worker_notifications, enable_resident_notifications, updated_at)
            VALUES (1, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (village_name, app_name, default_language, filter_interval, enable_worker, enable_resident),
        )
        conn.execute(
            """
            UPDATE alert_thresholds
            SET high_water_level_pct = ?, no_flow_lpm = ?, low_flow_ratio = ?, offline_minutes = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
            """,
            (high_pct, no_flow_lpm, low_ratio, offline_min),
        )
        conn.commit()
        # Store language in session
        session["lang"] = default_language
        conn.close()
        flash("System settings saved successfully.", "success")
        return redirect(url_for("system_settings_page"))

    settings = get_system_settings(conn)
    thresholds = get_thresholds(conn)
    conn.close()
    return render_template("settings.html", settings=settings, thresholds=thresholds)


# ---------------------------------------------------------------------------
# Stage 8: Language Switcher
# ---------------------------------------------------------------------------
@app.route("/set-language/<lang>")
def set_language(lang):
    if lang in ("en", "ta"):
        session["lang"] = lang
        if "user_id" in session:
            conn = get_db()
            conn.execute(
                "UPDATE users SET preferred_language = ? WHERE id = ?",
                (lang, session["user_id"]),
            )
            conn.commit()
            conn.close()
    return redirect(request.referrer or (url_for("dashboard") if "user_id" in session else url_for("onboarding")))


# ---------------------------------------------------------------------------
# Stage 8: Demo Mode
# ---------------------------------------------------------------------------
DEMO_STAGE_NAMES = [
    "Greywater Collection – Household Sink Outflow",
    "Preliminary Filtration – Mesh Silt Trap",
    "Treatment Stage – Reed Bed Filtration",
    "Storage – Subsurface Tank",
    "Reuse – Drip Irrigation Outlet",
]


@app.route("/demo")
@roles_required("admin")
def demo_mode():
    conn = get_db()
    settings = get_system_settings(conn)

    # Count demo data (using house IDs starting with 'DEMO')
    demo_households = conn.execute(
        "SELECT id, house_id, owner_name FROM households WHERE house_id LIKE 'DEMO%' ORDER BY house_id ASC"
    ).fetchall()

    demo_readings = conn.execute(
        """
        SELECT COUNT(*) FROM sensor_readings
        WHERE household_id IN (SELECT id FROM households WHERE house_id LIKE 'DEMO%')
        """
    ).fetchone()[0]

    conn.close()
    return render_template(
        "demo_mode.html",
        settings=settings,
        demo_households=demo_households,
        demo_readings=demo_readings,
    )


@app.route("/demo/create", methods=["POST"])
@roles_required("admin")
def demo_create():
    """Seed demonstration data isolated under DEMO- house IDs."""
    conn = get_db()

    # Check if already exists
    existing = conn.execute("SELECT id FROM households WHERE house_id = 'DEMO-001'").fetchone()
    if existing:
        conn.close()
        flash("Demonstration data already exists. Reset first to recreate.", "info")
        return redirect(url_for("demo_mode"))

    # Create demo households
    demo_houses = [
        ("DEMO-001", "Demo Household A", "Demo Ward 1", "10 Demo Lane, Test Village", "0000000001", 500, None, None),
        ("DEMO-002", "Demo Household B", "Demo Ward 2", "11 Demo Lane, Test Village", "0000000002", 750, None, None),
    ]
    for dh in demo_houses:
        conn.execute(
            "INSERT OR IGNORE INTO households (house_id, owner_name, ward, address, phone, tank_capacity_liters, latitude, longitude) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            dh,
        )
    conn.commit()

    admin_id = session["user_id"]
    for house_id_code in ["DEMO-001", "DEMO-002"]:
        h = conn.execute("SELECT * FROM households WHERE house_id = ?", (house_id_code,)).fetchone()
        if not h:
            continue
        hid = h["id"]
        _ensure_treatment_stages(conn, hid)

        # Seed readings
        demo_readings = [
            (hid, 30.0, 2.5, "Normal", 0, None, "SIMULATED", admin_id, "2026-11-28 08:00:00"),
            (hid, 55.0, 2.3, "Normal", 0, None, "SIMULATED", admin_id, "2026-11-28 09:00:00"),
            (hid, 92.0, 2.1, "High Water Level", 1,
             "Demonstration: Water level reached 92.0% (>= 90% threshold).",
             "SIMULATED", admin_id, "2026-11-28 10:00:00"),
            (hid, 60.0, 0.05, "No Flow", 1,
             "Demonstration: Flow rate 0.05 L/min (<= 0.1 configured threshold).",
             "SIMULATED", admin_id, "2026-11-28 11:00:00"),
        ]
        conn.executemany(
            "INSERT INTO sensor_readings (household_id, water_level, flow_rate, status, is_alert, alert_message, source, recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            demo_readings,
        )

        # Seed a demo complaint
        conn.execute(
            """
            INSERT OR IGNORE INTO complaints
                (complaint_code, resident_id, household_id, location_text, category, description, priority, status)
            SELECT 'DEMO-CMP-' || ?, id, ?, 'Demo Lane, Test Village',
                   'Stagnant Greywater', 'Demonstration: Stagnant water near outlet.', 'Medium', 'Pending'
            FROM users WHERE role = 'resident' LIMIT 1
            """,
            (house_id_code[-3:], hid),
        )

        # Seed filter record
        conn.execute(
            """
            INSERT INTO filter_maintenance
                (household_id, inspector_id, inspection_date, filter_condition, maintenance_performed,
                 replacement_required, next_inspection_date, remarks)
            VALUES (?, ?, '2026-11-01', 'Fair', 'Cleaned silt trap screen.', 0, '2026-02-01',
                    'DEMONSTRATION RECORD – Not real village data')
            """,
            (hid, admin_id),
        )

        # Seed demo hotspot report
        conn.execute(
            """
            INSERT OR IGNORE INTO hotspot_reports
                (hotspot_code, reported_by, household_id, location_text, observed_condition, description, inspection_status)
            SELECT 'DEMO-HSP-' || ?, id, ?, 'Demo Drain Junction, Test Village',
                   'Blocked Open Drain', 'Demonstration: Potential mosquito-risk stagnant drain.', 'Awaiting Inspection'
            FROM users WHERE role = 'resident' LIMIT 1
            """,
            (house_id_code[-3:], hid),
        )

        # Seed demo maintenance schedule
        conn.execute(
            """
            INSERT INTO maintenance_schedules
                (household_id, created_by, issue_type, description, due_date, priority, status)
            VALUES (?, ?, 'Filter Inspection', 'DEMONSTRATION SCHEDULE – Routine silt trap check', '2026-12-15', 'Medium', 'Scheduled')
            """,
            (hid, admin_id),
        )
    conn.commit()
    conn.close()
    flash("Demonstration data created under DEMO-001 and DEMO-002. These records are labelled for demo purposes only.", "success")
    return redirect(url_for("demo_mode"))


@app.route("/demo/reset", methods=["POST"])
@roles_required("admin")
def demo_reset():
    """Delete ALL records tied to DEMO- households only. Never touches real data."""
    conn = get_db()
    demo_ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM households WHERE house_id LIKE 'DEMO%'"
        ).fetchall()
    ]

    if not demo_ids:
        conn.close()
        flash("No demonstration data found to reset.", "info")
        return redirect(url_for("demo_mode"))

    placeholders = ",".join("?" * len(demo_ids))

    # Delete dependent records first (FK cascade handles some, but be explicit)
    conn.execute(f"DELETE FROM sensor_readings WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM maintenance_records WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM complaints WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM hotspot_reports WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM treatment_lifecycle_stages WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM treatment_inspections WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM filter_maintenance WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM maintenance_recommendations WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM maintenance_schedules WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM notifications WHERE household_id IN ({placeholders})", demo_ids)
    conn.execute(f"DELETE FROM households WHERE id IN ({placeholders})", demo_ids)
    conn.commit()
    conn.close()
    flash("All demonstration data (DEMO-* households) has been removed. Real village data is untouched.", "success")
    return redirect(url_for("demo_mode"))


# ---------------------------------------------------------------------------
# Stage 8: Admin Backup & Download
# ---------------------------------------------------------------------------
@app.route("/admin/backup")
@roles_required("admin")
def admin_backup():
    """Create a local backup copy of the SQLite database."""
    import shutil
    backup_path = DATABASE_PATH + ".backup"
    try:
        shutil.copy2(DATABASE_PATH, backup_path)
        flash(f"Database backed up to: {os.path.basename(backup_path)}", "success")
    except OSError as e:
        app.logger.error("Database backup failed: %s", e)
        flash(f"Backup failed: {e}", "error")
    return redirect(url_for("system_settings_page"))


@app.route("/admin/backup/download")
@roles_required("admin")
def admin_backup_download():
    """Download a timestamped copy of the SQLite database."""
    if not os.path.exists(DATABASE_PATH):
        flash("Database file not found.", "error")
        return redirect(url_for("system_settings_page"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return send_file(
        DATABASE_PATH,
        as_attachment=True,
        download_name=f"aquaguard_backup_{stamp}.db",
        mimetype="application/octet-stream",
    )


# ---------------------------------------------------------------------------
# Stage 7-8: API – Recommendation Generation Endpoint
# ---------------------------------------------------------------------------
@app.route("/api/recommendations/generate", methods=["POST"])
@roles_required("admin")
def api_generate_recommendations():
    """API endpoint to generate recommendations for a specific household."""
    payload = request.get_json(silent=True) or {}
    house_id = str(payload.get("house_id", "")).strip().upper()

    if not house_id:
        return jsonify({"error": "house_id is required."}), 400

    conn = get_db()
    household = conn.execute("SELECT * FROM households WHERE house_id = ?", (house_id,)).fetchone()
    if not household:
        conn.close()
        return jsonify({"error": f"Household {house_id} not found."}), 404

    fired_rules = _run_recommendation_rules(conn, household["id"])
    created_count = 0
    for rule_name, reason, supporting_data, recommended_action in fired_rules:
        conn.execute(
            """
            INSERT INTO maintenance_recommendations
                (household_id, rule_name, reason, supporting_data, recommended_action, status)
            VALUES (?, ?, ?, ?, ?, 'Open')
            """,
            (household["id"], rule_name, reason, supporting_data, recommended_action),
        )
        created_count += 1
    conn.commit()
    conn.close()

    return jsonify({
        "house_id": house_id,
        "rules_fired": len(fired_rules),
        "recommendations_created": created_count,
        "message": f"{created_count} recommendation(s) generated.",
    }), 201


# ---------------------------------------------------------------------------
# Complaint Verification, Worker Inspection, Protected Photos & REST APIs
# ---------------------------------------------------------------------------
def _can_access_complaint(complaint_row):
    role = session.get("role")
    user_id = session.get("user_id")
    if role == "admin":
        return True
    if role == "resident" and complaint_row["resident_id"] == user_id:
        return True
    if role == "worker" and complaint_row["assigned_worker_id"] == user_id:
        return True
    return False


@app.route("/uploads/complaints/<int:complaint_id>/<kind>")
@login_required
def serve_complaint_photo(complaint_id, kind):
    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not complaint:
        conn.close()
        return jsonify({"error": "Complaint not found."}), 404

    if not _can_access_complaint(complaint):
        conn.close()
        return jsonify({"error": "Permission denied."}), 403

    filename = None
    if kind == "resident":
        filename = complaint["photo_filename"]
    elif kind.startswith("inspection_"):
        insp_id_raw = kind.split("_", 1)[1]
        if insp_id_raw.isdigit():
            insp = conn.execute(
                "SELECT photo_filename FROM complaint_inspections WHERE id = ? AND complaint_id = ?",
                (int(insp_id_raw), complaint_id),
            ).fetchone()
            if insp:
                filename = insp["photo_filename"]
    conn.close()

    if not filename:
        return jsonify({"error": "Photograph not found."}), 404

    safe_name = os.path.basename(filename)
    full_path = os.path.join(COMPLAINT_UPLOAD_DIR, safe_name)
    if not os.path.exists(full_path):
        return jsonify({"error": "Photograph file missing."}), 404

    return send_file(full_path)


def _apply_panchayat_verification(conn, complaint, decision, remark, actor_id):
    """Apply Panchayat verification decision or resolution update with audit log and notifications."""
    prev_ver = complaint["verification_status"]
    prev_status = complaint["status"]

    if decision in ("Verified", "Not Verified", "More Information Required"):
        new_ver = decision
        new_status = decision
        admin_rev = 1 if decision == "Verified" else 0
        conn.execute(
            """
            UPDATE complaints
            SET verification_status = ?,
                status = ?,
                verification_remark = ?,
                verified_by = ?,
                verified_at = CURRENT_TIMESTAMP,
                admin_reviewed = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (new_ver, new_status, remark, actor_id, admin_rev, complaint["id"]),
        )
        _log_complaint_audit(
            conn,
            complaint["id"],
            actor_id,
            "admin",
            f"Verification: {decision}",
            prev_ver,
            new_ver,
            remark,
        )
        if decision == "More Information Required":
            notif_title = f"More Information Requested: {complaint['complaint_code']}"
            notif_msg = f"Panchayat requested additional details: {remark}"
        else:
            notif_title = f"Complaint {complaint['complaint_code']} {decision}"
            notif_msg = f"Panchayat verification decision: {decision}. Remark: {remark}"

        create_notification(
            conn,
            "Verification",
            notif_title,
            notif_msg,
            link_url="/complaints",
            user_id=complaint["resident_id"],
            household_id=complaint["household_id"],
        )
    elif decision == "Resolved":
        conn.execute(
            """
            UPDATE complaints
            SET resolution_status = 'Resolved',
                status = 'Resolved',
                verification_remark = COALESCE(?, verification_remark),
                admin_reviewed = 1,
                resolved_at = COALESCE(resolved_at, CURRENT_TIMESTAMP),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (remark or None, complaint["id"]),
        )
        _log_complaint_audit(
            conn,
            complaint["id"],
            actor_id,
            "admin",
            "Complaint Resolved",
            prev_status,
            "Resolved",
            remark or "Marked resolved by Panchayat Administrator.",
        )
        create_notification(
            conn,
            "Task Update",
            f"Complaint {complaint['complaint_code']} Resolved",
            remark or "Your sanitation complaint has been marked Resolved by the Panchayat.",
            link_url="/complaints",
            user_id=complaint["resident_id"],
            household_id=complaint["household_id"],
        )


@app.route("/panchayat/verification")
@roles_required("admin")
def panchayat_verification():
    conn = get_db()
    status_filter = request.args.get("status", "").strip()
    query = """
        SELECT c.*, u_res.name AS resident_name, u_wrk.name AS assigned_worker_name,
               h.house_id, h.ward
        FROM complaints c
        JOIN users u_res ON u_res.id = c.resident_id
        LEFT JOIN users u_wrk ON u_wrk.id = c.assigned_worker_id
        LEFT JOIN households h ON h.id = c.household_id
    """
    params = []
    if status_filter:
        query += " WHERE c.verification_status = ? OR c.status = ?"
        params.extend([status_filter, status_filter])
    query += " ORDER BY c.created_at DESC, c.id DESC"
    complaints_list = conn.execute(query, tuple(params)).fetchall()

    workers = conn.execute(
        "SELECT id, name FROM users WHERE role = 'worker' ORDER BY name ASC"
    ).fetchall()

    inspections_map = {}
    audit_map = {}
    for c in complaints_list:
        inspections_map[c["id"]] = conn.execute(
            """
            SELECT ci.*, u.name AS worker_name
            FROM complaint_inspections ci
            LEFT JOIN users u ON u.id = ci.worker_id
            WHERE ci.complaint_id = ?
            ORDER BY ci.submitted_at DESC, ci.id DESC
            """,
            (c["id"],),
        ).fetchall()
        audit_map[c["id"]] = conn.execute(
            """
            SELECT cal.*, u.name AS actor_name
            FROM complaint_audit_logs cal
            LEFT JOIN users u ON u.id = cal.actor_id
            WHERE cal.complaint_id = ?
            ORDER BY cal.created_at DESC, cal.id DESC
            """,
            (c["id"],),
        ).fetchall()

    conn.close()
    return render_template(
        "panchayat_verification.html",
        complaints=complaints_list,
        workers=workers,
        inspections_map=inspections_map,
        audit_map=audit_map,
        verification_statuses=VERIFICATION_STATUSES,
        priorities=PRIORITIES,
        status_filter=status_filter,
    )


@app.route("/panchayat/verification/<int:complaint_id>/decision", methods=["POST"])
@roles_required("admin")
def panchayat_verification_decision(complaint_id):
    decision = request.form.get("decision", "").strip()
    remark = request.form.get("verification_remark", "").strip()

    if decision not in ("Verified", "Not Verified", "More Information Required", "Resolved"):
        flash("Invalid verification decision selected.", "error")
        return redirect(url_for("panchayat_verification"))

    if decision != "Resolved" and not remark:
        flash("A verification remark is required before changing the verification decision.", "error")
        return redirect(url_for("panchayat_verification"))

    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not complaint:
        conn.close()
        flash("Complaint not found.", "error")
        return redirect(url_for("panchayat_verification"))

    _apply_panchayat_verification(conn, complaint, decision, remark, session["user_id"])
    conn.commit()
    conn.close()

    flash(f"Complaint {complaint['complaint_code']} updated to '{decision}'.", "success")
    return redirect(url_for("panchayat_verification"))


@app.route("/worker/inspections")
@roles_required("worker", "admin")
def worker_inspections():
    conn = get_db()
    role = session.get("role")
    user_id = session.get("user_id")

    base_sql = """
        SELECT c.*, u_res.name AS resident_name, u_wrk.name AS assigned_worker_name,
               h.house_id, h.ward
        FROM complaints c
        JOIN users u_res ON u_res.id = c.resident_id
        LEFT JOIN users u_wrk ON u_wrk.id = c.assigned_worker_id
        LEFT JOIN households h ON h.id = c.household_id
    """
    if role == "worker":
        assigned_complaints = conn.execute(
            base_sql + " WHERE c.assigned_worker_id = ? ORDER BY c.created_at DESC, c.id DESC",
            (user_id,),
        ).fetchall()
    else:
        assigned_complaints = conn.execute(
            base_sql + " WHERE c.assigned_worker_id IS NOT NULL ORDER BY c.created_at DESC, c.id DESC"
        ).fetchall()

    inspections_map = {}
    for c in assigned_complaints:
        inspections_map[c["id"]] = conn.execute(
            """
            SELECT ci.*, u.name AS worker_name
            FROM complaint_inspections ci
            LEFT JOIN users u ON u.id = ci.worker_id
            WHERE ci.complaint_id = ?
            ORDER BY ci.submitted_at DESC, ci.id DESC
            """,
            (c["id"],),
        ).fetchall()

    conn.close()
    return render_template(
        "worker_inspections.html",
        complaints=assigned_complaints,
        inspections_map=inspections_map,
        now_dt=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
    )


@app.route("/worker/inspections/<int:complaint_id>/submit", methods=["POST"])
@roles_required("worker", "admin")
def submit_worker_inspection(complaint_id):
    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not complaint:
        conn.close()
        flash("Complaint not found.", "error")
        return redirect(url_for("worker_inspections"))

    if session.get("role") == "worker" and complaint["assigned_worker_id"] != session["user_id"]:
        conn.close()
        flash("You can only submit inspection reports for complaints assigned to you.", "error")
        return redirect(url_for("worker_inspections"))

    inspection_datetime = request.form.get("inspection_datetime", "").strip()
    observations = request.form.get("observations", "").strip()
    stagnant_observed = 1 if request.form.get("stagnant_greywater_observed") == "yes" else 0
    recommended_action = request.form.get("recommended_action", "").strip()

    if not inspection_datetime or not observations:
        conn.close()
        flash("Inspection date/time and observations are required.", "error")
        return redirect(url_for("worker_inspections"))

    photo_filename, photo_err = _save_complaint_photo(request.files.get("inspection_photo"))
    if photo_err:
        conn.close()
        flash(photo_err, "error")
        return redirect(url_for("worker_inspections"))

    conn.execute(
        """
        INSERT INTO complaint_inspections
            (complaint_id, worker_id, inspection_datetime, observations,
             stagnant_greywater_observed, recommended_action, photo_filename)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (complaint_id, session["user_id"], inspection_datetime, observations,
         stagnant_observed, recommended_action or None, photo_filename),
    )

    prev_status = complaint["status"]
    conn.execute(
        """
        UPDATE complaints
        SET status = 'Inspection Completed',
            verification_status = 'Inspection Completed',
            resolution_status = CASE WHEN resolution_status = 'Open' THEN 'In Progress' ELSE resolution_status END,
            worker_remarks = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (observations, complaint_id),
    )
    _log_complaint_audit(
        conn,
        complaint_id,
        session["user_id"],
        session.get("role"),
        "Physical Inspection Submitted",
        prev_status,
        "Inspection Completed",
        observations,
    )
    create_notification(
        conn,
        "Inspection Report",
        f"Inspection Completed: {complaint['complaint_code']}",
        f"Worker submitted physical inspection report. Ready for Panchayat review.",
        link_url="/panchayat/verification",
        target_role="admin",
        household_id=complaint["household_id"],
    )
    create_notification(
        conn,
        "Task Update",
        f"Inspection Completed for {complaint['complaint_code']}",
        "A sanitation worker has completed the field inspection. Awaiting Panchayat verification.",
        link_url="/complaints",
        user_id=complaint["resident_id"],
        household_id=complaint["household_id"],
    )
    conn.commit()
    conn.close()

    flash(f"Physical inspection report submitted for {complaint['complaint_code']}.", "success")
    return redirect(url_for("worker_inspections"))


# --- REST APIs for Resident Complaints & Panchayat Verification ---

def _serialize_complaint(conn, row):
    d = dict(row)
    d["resident_photo_url"] = url_for("serve_complaint_photo", complaint_id=row["id"], kind="resident") if row["photo_filename"] else None
    inspections = conn.execute(
        """
        SELECT ci.*, u.name AS worker_name
        FROM complaint_inspections ci
        LEFT JOIN users u ON u.id = ci.worker_id
        WHERE ci.complaint_id = ?
        ORDER BY ci.submitted_at DESC, ci.id DESC
        """,
        (row["id"],),
    ).fetchall()
    d["inspections"] = [
        {
            **dict(ins),
            "photo_url": url_for("serve_complaint_photo", complaint_id=row["id"], kind=f"inspection_{ins['id']}") if ins["photo_filename"] else None,
        }
        for ins in inspections
    ]
    return d


@app.route("/api/panchayat/complaints", methods=["GET", "POST"])
@login_required
def api_panchayat_complaints():
    if request.method == "POST":
        if session.get("role") != "resident":
            return jsonify({"error": "Only residents can submit complaints via this endpoint."}), 403

        if request.content_type and "multipart/form-data" in request.content_type:
            category = request.form.get("category", "").strip()
            description = request.form.get("description", "").strip()
            location_text = request.form.get("location_text", "").strip()
            household_ref_id = request.form.get("household_id", "").strip()
            location_method = request.form.get("location_method", "manual").strip()
            lat, lng, coord_err = parse_optional_coords(request.form.get("latitude"), request.form.get("longitude"))
            photo_filename, photo_err = _save_complaint_photo(request.files.get("photo"))
            if photo_err:
                return jsonify({"error": photo_err}), 400
        else:
            payload = request.get_json(silent=True) or {}
            category = str(payload.get("category", "")).strip()
            description = str(payload.get("description", "")).strip()
            location_text = str(payload.get("location_text", "")).strip()
            household_ref_id = str(payload.get("household_id", "")).strip()
            location_method = str(payload.get("location_method", "manual")).strip()
            lat, lng, coord_err = parse_optional_coords(payload.get("latitude"), payload.get("longitude"))
            photo_filename = None

        if category not in COMPLAINT_CATEGORIES:
            return jsonify({"error": "Invalid complaint category."}), 400
        if not description or not location_text:
            return jsonify({"error": "location_text and description are required."}), 400
        if coord_err:
            return jsonify({"error": coord_err}), 400

        conn = get_db()
        cid, code = _create_resident_complaint(
            conn,
            session["user_id"],
            household_ref_id,
            category,
            description,
            location_text,
            lat,
            lng,
            location_method=location_method,
            photo_filename=photo_filename,
        )
        conn.commit()
        row = conn.execute("SELECT * FROM complaints WHERE id = ?", (cid,)).fetchone()
        res = _serialize_complaint(conn, row)
        conn.close()
        return jsonify({"complaint": res, "complaint_code": code}), 201

    # GET
    role = session.get("role")
    user_id = session.get("user_id")
    if role == "resident":
        return jsonify({"error": "Use /api/resident/my-complaints to view your complaints."}), 403

    conn = get_db()
    if role == "worker":
        rows = conn.execute(
            "SELECT * FROM complaints WHERE assigned_worker_id = ? ORDER BY created_at DESC, id DESC",
            (user_id,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM complaints ORDER BY created_at DESC, id DESC").fetchall()
    items = [_serialize_complaint(conn, r) for r in rows]
    conn.close()
    return jsonify({"complaints": items})


@app.route("/api/panchayat/complaints/<int:complaint_id>", methods=["GET"])
@login_required
def api_panchayat_complaint_detail(complaint_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "Complaint not found."}), 404
    if not _can_access_complaint(row):
        conn.close()
        return jsonify({"error": "Permission denied."}), 403
    data = _serialize_complaint(conn, row)
    conn.close()
    return jsonify({"complaint": data})


@app.route("/api/panchayat/complaints/<int:complaint_id>/verification", methods=["PATCH"])
@roles_required("admin")
def api_panchayat_complaint_verification(complaint_id):
    payload = request.get_json(silent=True) or {}
    decision = str(payload.get("decision", "")).strip()
    remark = str(payload.get("verification_remark", payload.get("remark", ""))).strip()

    if decision not in ("Verified", "Not Verified", "More Information Required", "Resolved"):
        return jsonify({"error": "Invalid verification decision."}), 400
    if decision != "Resolved" and not remark:
        return jsonify({"error": "A verification remark is required."}), 400

    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not complaint:
        conn.close()
        return jsonify({"error": "Complaint not found."}), 404

    _apply_panchayat_verification(conn, complaint, decision, remark, session["user_id"])
    conn.commit()
    updated = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    data = _serialize_complaint(conn, updated)
    conn.close()
    return jsonify({"complaint": data})


@app.route("/api/panchayat/complaints/<int:complaint_id>/assign-inspection", methods=["POST"])
@roles_required("admin")
def api_assign_complaint_inspection(complaint_id):
    payload = request.get_json(silent=True) or {}
    worker_id = str(payload.get("assigned_worker_id", "")).strip()
    priority = str(payload.get("priority", "Medium")).strip()
    if priority not in PRIORITIES:
        priority = "Medium"

    conn = get_db()
    worker = conn.execute("SELECT id, name FROM users WHERE id = ? AND role = 'worker'", (worker_id,)).fetchone()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not worker or not complaint:
        conn.close()
        return jsonify({"error": "Invalid worker or complaint."}), 400

    prev_status = complaint["status"]
    conn.execute(
        """
        UPDATE complaints
        SET assigned_worker_id = ?,
            priority = ?,
            status = 'Inspection Assigned',
            verification_status = 'Inspection Assigned',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (worker["id"], priority, complaint_id),
    )
    _log_complaint_audit(
        conn, complaint_id, session["user_id"], "admin",
        "Inspection Assigned", prev_status, "Inspection Assigned", f"Assigned to {worker['name']}"
    )
    create_notification(
        conn, "Task Assignment",
        f"Inspection Assigned: {complaint['complaint_code']} ({priority})",
        f"{complaint['category']} at {complaint['location_text']}",
        link_url="/worker/inspections", user_id=worker["id"], household_id=complaint["household_id"],
    )
    create_notification(
        conn, "Task Update",
        f"Complaint {complaint['complaint_code']} Inspection Assigned",
        f"Assigned to {worker['name']} ({priority} priority).",
        link_url="/complaints", user_id=complaint["resident_id"], household_id=complaint["household_id"],
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    data = _serialize_complaint(conn, updated)
    conn.close()
    return jsonify({"complaint": data})


@app.route("/api/panchayat/complaints/<int:complaint_id>/inspection-report", methods=["POST"])
@roles_required("worker", "admin")
def api_submit_inspection_report(complaint_id):
    conn = get_db()
    complaint = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    if not complaint:
        conn.close()
        return jsonify({"error": "Complaint not found."}), 404
    if session.get("role") == "worker" and complaint["assigned_worker_id"] != session["user_id"]:
        conn.close()
        return jsonify({"error": "Permission denied. Not assigned to you."}), 403

    if request.content_type and "multipart/form-data" in request.content_type:
        inspection_datetime = request.form.get("inspection_datetime", "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        observations = request.form.get("observations", "").strip()
        stagnant = 1 if request.form.get("stagnant_greywater_observed") in ("yes", "1", "true") else 0
        recommended_action = request.form.get("recommended_action", "").strip()
        photo_filename, photo_err = _save_complaint_photo(request.files.get("inspection_photo"))
        if photo_err:
            conn.close()
            return jsonify({"error": photo_err}), 400
    else:
        payload = request.get_json(silent=True) or {}
        inspection_datetime = str(payload.get("inspection_datetime", "")).strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        observations = str(payload.get("observations", "")).strip()
        stagnant = 1 if payload.get("stagnant_greywater_observed") in (True, 1, "yes", "1", "true") else 0
        recommended_action = str(payload.get("recommended_action", "")).strip()
        photo_filename = None

    if not observations:
        conn.close()
        return jsonify({"error": "observations are required."}), 400

    conn.execute(
        """
        INSERT INTO complaint_inspections
            (complaint_id, worker_id, inspection_datetime, observations,
             stagnant_greywater_observed, recommended_action, photo_filename)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (complaint_id, session["user_id"], inspection_datetime, observations, stagnant, recommended_action or None, photo_filename),
    )
    prev_status = complaint["status"]
    conn.execute(
        """
        UPDATE complaints
        SET status = 'Inspection Completed',
            verification_status = 'Inspection Completed',
            resolution_status = CASE WHEN resolution_status = 'Open' THEN 'In Progress' ELSE resolution_status END,
            worker_remarks = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (observations, complaint_id),
    )
    _log_complaint_audit(
        conn, complaint_id, session["user_id"], session.get("role"),
        "Physical Inspection Submitted", prev_status, "Inspection Completed", observations
    )
    create_notification(
        conn, "Inspection Report",
        f"Inspection Completed: {complaint['complaint_code']}",
        "Worker submitted physical inspection report. Ready for Panchayat review.",
        link_url="/panchayat/verification", target_role="admin", household_id=complaint["household_id"],
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
    data = _serialize_complaint(conn, updated)
    conn.close()
    return jsonify({"complaint": data}), 201


@app.route("/api/resident/my-complaints", methods=["GET"])
@roles_required("resident")
def api_resident_my_complaints():
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM complaints WHERE resident_id = ? ORDER BY created_at DESC, id DESC",
        (session["user_id"],),
    ).fetchall()
    items = [_serialize_complaint(conn, r) for r in rows]
    conn.close()
    return jsonify({"complaints": items})


# ---------------------------------------------------------------------------
# Citizen Multilingual Onboarding & Guidance System
# ---------------------------------------------------------------------------
SUPPORTED_LANGUAGES = {
    "en": {"name": "English", "native": "English", "speech_lang": "en-IN"},
    "ta": {"name": "Tamil", "native": "தமிழ்", "speech_lang": "ta-IN"},
}

ONBOARDING_CONTENT = {
    "en": {
        "welcome_title": "Welcome to AQUAGUARD",
        "welcome_subtitle": "A simple village tool to report stagnant greywater, blocked drains, and water overflow to your Panchayat.",
        "lang_question": "Which language would you like to use?",
        "start_btn": "Start Step-by-Step Guide",
        "skip_btn": "Skip Guide",
        "prev_btn": "Previous",
        "next_btn": "Next",
        "finish_btn": "Enter Citizen Dashboard",
        "ready_msg": "You're ready to use AQUAGUARD!",
        "speak_btn": "Listen",
        "replay_btn": "Replay",
        "stop_btn": "Stop",
        "voice_unavailable": "Voice guidance is not available on this device for English. Please read the on-screen guide.",
        "step_label": "Step",
        "of_label": "of",
        "steps": [
            {
                "num": 1,
                "title": "How to Report a Problem",
                "text": "If you notice stagnant water, drainage blockage or wastewater overflow, you can report it here.",
                "hint": "Tap the green 'Report Problem' button on your dashboard anytime.",
                "demo_btn": "Report Problem",
            },
            {
                "num": 2,
                "title": "How to Submit a Complaint",
                "text": "Pick the problem type, write a short note, type the place, and tap Submit.",
                "hint": "1. Select Category  •  2. Short Note  •  3. Problem Location  •  4. Submit",
                "demo_btn": "Submit Sanitation Report",
            },
            {
                "num": 3,
                "title": "How to Share Photo and Location",
                "text": "You can add a photo of the problem. Sharing GPS location is optional and needs your permission. You can also type the address manually.",
                "hint": "GPS is never forced and is only used if you tap 'Share Problem Location'.",
                "demo_btn": "Share Problem Location (Optional)",
            },
            {
                "num": 4,
                "title": "How Panchayat Handles the Complaint",
                "text": "Citizen submits complaint → Panchayat receives complaint → Panchayat reviews evidence → Worker may be assigned → Physical inspection takes place.",
                "hint": "Important: Submitting a complaint does not automatically mean it is verified.",
                "demo_btn": "Panchayat Review & Inspection",
            },
            {
                "num": 5,
                "title": "How to Track Complaint Status",
                "text": "Open My Complaints to see your reference number, read Panchayat updates, and check statuses: Verified, Inspection Pending, or Resolved.",
                "hint": "You're ready to use AQUAGUARD!",
                "demo_btn": "My Complaints",
            },
        ],
    },
    "ta": {
        "welcome_title": "AQUAGUARD-க்கு நல்வரவு",
        "welcome_subtitle": "உங்கள் ஊரில் தேங்கிய கழிவுநீர், அடைபட்ட கால்வாய் மற்றும் நீர் வழிந்தோடும் பிரச்சனைகளை ஊராட்சிக்கு எளிதாக தெரிவிக்கலாம்.",
        "lang_question": "நீங்கள் எந்த மொழியைப் பயன்படுத்த விரும்புகிறீர்கள்?",
        "start_btn": "வழிகாட்டியைத் தொடங்கு",
        "skip_btn": "தவிர்",
        "prev_btn": "முந்தையது",
        "next_btn": "அடுத்தது",
        "finish_btn": "முகப்புப் பக்கத்திற்கு செல்லவும்",
        "ready_msg": "நீங்கள் இப்போது AQUAGUARD பயன்படுத்த தயாராக உள்ளீர்கள்!",
        "speak_btn": "கேளுங்கள்",
        "replay_btn": "மீண்டும் கேள்",
        "stop_btn": "நிறுத்து",
        "voice_unavailable": "இந்த சாதனத்தில் தமிழ் குரல் வழிகாட்டி கிடைக்கவில்லை. திரையில் உள்ள வழிகாட்டியைப் படிக்கவும்.",
        "step_label": "படி",
        "of_label": "/",
        "steps": [
            {
                "num": 1,
                "title": "பிரச்சனையை எப்படி தெரிவிப்பது?",
                "text": "வீட்டின் அருகே கழிவுநீர் தேங்கி இருந்தாலோ, கால்வாய் அடைபட்டிருந்தாலோ அல்லது நீர் வழிந்தோடினாலோ இங்கே புகார் செய்யலாம்.",
                "hint": "முகப்புப் பக்கத்தில் உள்ள பச்சை நிற 'பிரச்சனையைத் தெரிவி' பொத்தானை அழுத்தவும்.",
                "demo_btn": "பிரச்சனையைத் தெரிவி",
            },
            {
                "num": 2,
                "title": "புகாரை எப்படி அனுப்புவது?",
                "text": "பிரச்சனை வகையைத் தேர்ந்தெடுத்து, சுருக்கமாக விவரம் எழுதி, இடத்தைக் குறிப்பிட்டு 'சமர்ப்பி' பொத்தானை அழுத்தவும்.",
                "hint": "1. வகை தேர்வு  •  2. சுருக்க விவரம்  •  3. இடம்  •  4. சமர்ப்பி",
                "demo_btn": "புகார் சமர்ப்பி",
            },
            {
                "num": 3,
                "title": "புகைப்படம் மற்றும் இடத்தை எப்படி பகிர்வது?",
                "text": "பிரச்சனையின் புகைப்படத்தை இணைக்கலாம். GPS இடம் பகிர்வது உங்கள் விருப்பமே; அதற்கு உங்கள் அனுமதி தேவை. இல்லையெனில் முகவரியை நீங்களே தட்டச்சு செய்யலாம்.",
                "hint": "GPS கட்டாயமில்லை. 'இடத்தை பகிர்' பொத்தானை அழுத்தினால் மட்டுமே கேட்கப்படும்.",
                "demo_btn": "இடத்தை பகிர் (விருப்பம்)",
            },
            {
                "num": 4,
                "title": "ஊராட்சி புகாரை எப்படி கையாள்கிறது?",
                "text": "நீங்கள் புகார் அனுப்புவீர்கள் → ஊராட்சிக்கு செல்லும் → ஆதாரங்கள் சரிபார்க்கப்படும் → பணியாளர் நியமிக்கப்படலாம் → நேரில் ஆய்வு நடக்கும்.",
                "hint": "குறிப்பு: புகார் அனுப்பியவுடன் அது உடனடியாக உறுதியானது என்று அர்த்தமல்ல.",
                "demo_btn": "ஊராட்சி சரிபார்ப்பு & ஆய்வு",
            },
            {
                "num": 5,
                "title": "புகார் நிலையை எப்படி பார்ப்பது?",
                "text": "என் புகார்கள் பகுதியில் உங்கள் புகார் எண்ணையும், ஊராட்சி தகவல்களையும், 'சரிபார்க்கப்பட்டது', 'ஆய்வு நிலுவையில்', 'தீர்க்கப்பட்டது' போன்ற நிலைகளையும் பார்க்கலாம்.",
                "hint": "நீங்கள் இப்போது AQUAGUARD பயன்படுத்த தயாராக உள்ளீர்கள்!",
                "demo_btn": "என் புகார்கள்",
            },
        ],
    },
}


@app.route("/onboarding")
def onboarding():
    if session.get("role") in ("admin", "worker") and request.args.get("preview") != "1":
        return redirect(url_for("dashboard"))

    lang = request.args.get("lang", "").strip()
    if lang in SUPPORTED_LANGUAGES:
        session["lang"] = lang
        if "user_id" in session:
            conn = get_db()
            conn.execute(
                "UPDATE users SET preferred_language = ? WHERE id = ?",
                (lang, session["user_id"]),
            )
            conn.commit()
            conn.close()

    current_lang = session.get("lang", "en")
    if current_lang not in SUPPORTED_LANGUAGES:
        current_lang = "en"

    return render_template(
        "onboarding.html",
        supported_languages=SUPPORTED_LANGUAGES,
        content=ONBOARDING_CONTENT[current_lang],
        all_content=ONBOARDING_CONTENT,
        current_lang=current_lang,
        replay_mode=(request.args.get("replay") == "1"),
    )


@app.route("/onboarding/start", methods=["POST"])
def start_onboarding():
    if session.get("role") in ("admin", "worker"):
        return redirect(url_for("dashboard"))

    lang = request.form.get("lang", "").strip()
    if lang in SUPPORTED_LANGUAGES:
        session["lang"] = lang
    else:
        lang = session.get("lang", "en")

    if "user_id" in session:
        session["tour_in_progress"] = True
        conn = get_db()
        conn.execute(
            "UPDATE users SET preferred_language = ? WHERE id = ?",
            (lang, session["user_id"]),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("dashboard", tour=1, step=1))

    return redirect(url_for("login"))


@app.route("/onboarding/complete", methods=["POST"])
def complete_onboarding():
    payload = request.get_json(silent=True) if request.is_json else None
    lang = (payload.get("lang", "") if payload else request.form.get("lang", "")).strip()
    if lang in SUPPORTED_LANGUAGES:
        session["lang"] = lang
    else:
        lang = session.get("lang", "en")

    session.pop("tour_in_progress", None)

    if "user_id" in session:
        conn = get_db()
        conn.execute(
            "UPDATE users SET onboarding_completed = 1, preferred_language = ? WHERE id = ?",
            (lang, session["user_id"]),
        )
        conn.commit()
        conn.close()
        if request.is_json:
            return jsonify({"status": "ok", "onboarding_completed": 1, "preferred_language": lang})
        return redirect(url_for("dashboard"))

    if request.is_json:
        return jsonify({"status": "ok", "preferred_language": lang})
    return redirect(url_for("login"))


@app.route("/resident/settings", methods=["GET", "POST"])
@roles_required("resident")
def resident_settings():
    conn = get_db()
    if request.method == "POST":
        lang = request.form.get("preferred_language", "en").strip()
        if lang not in SUPPORTED_LANGUAGES:
            lang = "en"
        session["lang"] = lang
        conn.execute(
            "UPDATE users SET preferred_language = ? WHERE id = ?",
            (lang, session["user_id"]),
        )
        conn.commit()
        conn.close()
        flash(
            "மொழி விருப்பம் சேமிக்கப்பட்டது." if lang == "ta" else "Language preference saved.",
            "success",
        )
        return redirect(url_for("resident_settings"))

    user = conn.execute("SELECT name, username, preferred_language, onboarding_completed FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    return render_template(
        "resident_settings.html",
        user=user,
        supported_languages=SUPPORTED_LANGUAGES,
    )


if __name__ == "__main__":
    initialize_database()
    port = int(os.environ.get("PORT", 5000))
    debug_mode = os.environ.get("FLASK_ENV", "development") != "production"
    app.run(debug=debug_mode, host="127.0.0.1", port=port)
