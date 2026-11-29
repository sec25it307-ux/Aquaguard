"""
Automated End-to-End Test Suite for AQUAGUARD (Stages 1–6).
Uses an isolated temporary SQLite database so the main database is never modified.
"""

import io
import os
import re
import tempfile
import unittest

import app as aquaguard


class AquaguardTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_db_path = aquaguard.DATABASE_PATH
        self.orig_upload_dir = aquaguard.COMPLAINT_UPLOAD_DIR
        aquaguard.DATABASE_PATH = os.path.join(self.tmp_dir.name, "test_aquaguard.db")
        aquaguard.COMPLAINT_UPLOAD_DIR = os.path.join(self.tmp_dir.name, "uploads")
        os.makedirs(aquaguard.COMPLAINT_UPLOAD_DIR, exist_ok=True)
        aquaguard.app.config["TESTING"] = True
        aquaguard.initialize_database()
        self.client = aquaguard.app.test_client()

    def tearDown(self):
        aquaguard.DATABASE_PATH = self.orig_db_path
        aquaguard.COMPLAINT_UPLOAD_DIR = self.orig_upload_dir
        self.tmp_dir.cleanup()

    def login(self, username, password):
        return self.client.post(
            "/",
            data={"username": username, "password": password},
            follow_redirects=True,
        )

    def logout(self):
        return self.client.get("/logout", follow_redirects=True)

    def test_01_login_logout_and_role_permissions(self):
        r = self.login("admin", "wrongpass")
        self.assertIn(b"Invalid username or password", r.data)

        r = self.login("resident", "resident123")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"AQUAGUARD Community", r.data)

        # Resident cannot access admin-only pages or simulator API
        self.assertEqual(self.client.get("/devices").status_code, 302)
        self.assertEqual(self.client.get("/analytics").status_code, 302)
        self.assertEqual(
            self.client.post("/api/simulator/readings", json={"house_id": "H001", "water_level": 50, "flow_rate": 2.0}).status_code,
            403,
        )
        # Resident cannot view another household's readings
        self.assertEqual(self.client.get("/api/households/H002/readings").status_code, 403)

        r = self.logout()
        self.assertIn(b"Portal Sign In", r.data)

    def test_02_household_registration_and_simulated_readings(self):
        self.login("admin", "admin123")
        r = self.client.post(
            "/households/register",
            data={
                "house_id": "H006",
                "owner_name": "Senthil Kumar",
                "ward": "Ward 3",
                "address": "10 Main Road",
                "phone": "9876500001",
                "tank_capacity_liters": "600",
                "latitude": "11.0201",
                "longitude": "76.9605",
            },
            follow_redirects=True,
        )
        self.assertIn(b"H006", r.data)

        # Validation error
        r_bad = self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 150, "flow_rate": 2.0})
        self.assertEqual(r_bad.status_code, 400)

        # Normal -> Normal -> Low Flow -> High Water Level -> Duplicate High Water -> No Flow -> Leakage
        self.assertEqual(self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 40, "flow_rate": 4.0}).get_json()["reading"]["status"], "Normal")
        self.assertEqual(self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 45, "flow_rate": 4.0}).get_json()["reading"]["status"], "Normal")

        r_low = self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 48, "flow_rate": 1.2}).get_json()
        self.assertEqual(r_low["reading"]["status"], "Low Flow")
        self.assertEqual(r_low["maintenance_action"], "created")

        r_high1 = self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 92, "flow_rate": 2.0}).get_json()
        self.assertEqual(r_high1["reading"]["status"], "High Water Level")
        self.assertEqual(r_high1["maintenance_action"], "created")

        r_high2 = self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 95, "flow_rate": 2.0}).get_json()
        self.assertEqual(r_high2["maintenance_action"], "existing_pending")

        r_noflow = self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 50, "flow_rate": 0.05}).get_json()
        self.assertEqual(r_noflow["reading"]["status"], "No Flow")

        r_leak = self.client.post("/api/simulator/readings", json={"house_id": "H006", "water_level": 50, "flow_rate": 2.0, "leakage_detected": 1}).get_json()
        self.assertEqual(r_leak["reading"]["status"], "Possible Leakage")

    def test_03_esp32_device_registration_auth_and_disable(self):
        self.login("admin", "admin123")
        r = self.client.post(
            "/devices/register",
            data={
                "device_id": "ESP32-H001",
                "household_id": "1",
                "has_leakage_sensor": "on",
                "has_temp_sensor": "on",
            },
            follow_redirects=True,
        )
        self.assertEqual(r.status_code, 200)
        match = re.search(r"<code>([A-Za-z0-9_\-]+)</code>", r.data.decode("utf-8"))
        self.assertIsNotNone(match, "One-time device token should be displayed once on registration")
        token = match.group(1)

        # Missing/invalid token rejected
        self.assertEqual(
            self.client.post("/api/iot/sensor-data", json={"device_id": "ESP32-H001", "house_id": "H001", "water_level": 45, "flow_rate": 2.1}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/iot/sensor-data", json={"device_id": "ESP32-H001", "house_id": "H001", "water_level": 45, "flow_rate": 2.1}, headers={"X-Device-Token": "wrong"}).status_code,
            401,
        )

        # Mismatched household rejected
        self.assertEqual(
            self.client.post("/api/iot/sensor-data", json={"device_id": "ESP32-H001", "house_id": "H002", "water_level": 45, "flow_rate": 2.1}, headers={"X-Device-Token": token}).status_code,
            403,
        )

        # Valid ESP32 telemetry succeeds and sets source=ESP32_HARDWARE
        r_ok = self.client.post(
            "/api/iot/sensor-data",
            json={"device_id": "ESP32-H001", "house_id": "H001", "water_level": 51.5, "flow_rate": 2.4, "leakage_status": False, "temperature_c": 27.8},
            headers={"X-Device-Token": token},
        )
        self.assertEqual(r_ok.status_code, 201)
        self.assertEqual(r_ok.get_json()["reading"]["source"], "ESP32_HARDWARE")
        self.assertEqual(r_ok.get_json()["device_status"], "Online")

        # Disable device -> 403
        self.client.post("/devices/1/toggle", follow_redirects=True)
        self.assertEqual(
            self.client.post("/api/iot/sensor-data", json={"device_id": "ESP32-H001", "house_id": "H001", "water_level": 51.5, "flow_rate": 2.4}, headers={"X-Device-Token": token}).status_code,
            403,
        )

    def test_04_full_workflow_complaints_hotspots_notifications_and_csv(self):
        # Resident submits complaint and hotspot
        self.login("resident", "resident123")
        r_cmp = self.client.post(
            "/complaints/submit",
            data={
                "category": "Drainage Blockage",
                "household_id": "1",
                "location_text": "14 North Street, Ward 1",
                "description": "Outlet pipe blocked",
            },
            follow_redirects=True,
        )
        self.assertIn(b"CMP-0004", r_cmp.data)

        r_hsp = self.client.post(
            "/hotspots/submit",
            data={
                "observed_condition": "Standing Greywater Pool",
                "location_text": "Ward 1 Culvert",
                "description": "Stagnant water near culvert",
                "latitude": "11.0185",
                "longitude": "76.9582",
            },
            follow_redirects=True,
        )
        self.assertIn(b"HSP-0003", r_hsp.data)
        self.logout()

        # Admin assigns complaint & hotspot, checks notifications, sanitation overview, analytics & CSV
        self.login("admin", "admin123")
        self.client.post("/complaints/4/assign", data={"assigned_worker_id": "2", "priority": "High"}, follow_redirects=True)
        self.client.post("/hotspots/3/assign", data={"assigned_worker_id": "2", "priority": "High"}, follow_redirects=True)

        r_notif = self.client.get("/notifications")
        self.assertIn(b"CMP-0004", r_notif.data)
        self.assertIn(b"HSP-0003", r_notif.data)
        self.client.post("/notifications/read-all", follow_redirects=True)

        self.assertEqual(self.client.get("/sanitation-overview").status_code, 200)
        self.assertEqual(self.client.get("/analytics").status_code, 200)

        for rpt in ("complaints", "sensor_readings", "maintenance", "hotspots"):
            csv_resp = self.client.get(f"/analytics/export/{rpt}")
            self.assertEqual(csv_resp.status_code, 200)
            self.assertIn("text/csv", csv_resp.content_type)

        self.logout()

        # Worker updates task, completes maintenance
        self.login("worker", "worker123")
        r_wu = self.client.post("/complaints/4/worker-update", data={"status": "Resolved", "worker_remarks": "Cleared pipe"}, follow_redirects=True)
        self.assertIn(b"Pending Admin Review", r_wu.data)

        r_maint = self.client.post(
            "/maintenance/1/complete",
            data={
                "inspection_date": "2026-11-28",
                "maintenance_activity": "Overflow valve check",
                "resolution_notes": "Verified normal flow",
                "status": "Completed",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Overflow valve check", r_maint.data)
        self.logout()

        # Admin verifies complaint resolution
        self.login("admin", "admin123")
        r_rev = self.client.post("/complaints/4/review", follow_redirects=True)
        self.assertIn(b"Verified by Admin", r_rev.data)

    def test_05_stage7_lifecycle_filter_recommendations_and_schedules(self):
        # Worker inspects treatment stage and filter maintenance
        self.login("worker", "worker123")
        self.assertEqual(self.client.get("/treatment").status_code, 200)
        self.assertEqual(self.client.get("/treatment/1").status_code, 200)
        r_tr = self.client.post(
            "/treatment/1/inspect",
            data={
                "stage_number": "2",
                "inspection_date": "2026-11-28",
                "stage_status": "Maintenance Required",
                "observations": "Mesh silt trap needs rinsing",
                "action_taken": "Cleaned mesh",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Cleaned mesh", r_tr.data)

        self.assertEqual(self.client.get("/filter-maintenance").status_code, 200)
        self.assertEqual(self.client.get("/filter-maintenance/1").status_code, 200)
        r_fm = self.client.post(
            "/filter-maintenance/1/record",
            data={
                "inspection_date": "2026-11-28",
                "filter_condition": "Poor",
                "maintenance_performed": "Desilted mesh screen",
                "replacement_required": "yes",
                "next_inspection_date": "2026-12-15",
                "remarks": "Screen tearing observed",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Replacement Recommended", r_fm.data)
        self.logout()

        # Admin runs recommendation engine & creates schedule (with duplicate prevention)
        self.login("admin", "admin123")
        r_rec = self.client.post("/recommendations/generate", data={"household_id": ""}, follow_redirects=True)
        self.assertEqual(r_rec.status_code, 200)

        r_sched1 = self.client.post(
            "/schedules/create",
            data={
                "household_id": "1",
                "issue_type": "Filter Replacement",
                "description": "Replace torn mesh screen",
                "due_date": "2026-12-10",
                "priority": "High",
                "assigned_worker_id": "2",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Replace torn mesh screen", r_sched1.data)

        # Duplicate schedule for same household and issue must be prevented
        r_sched_dup = self.client.post(
            "/schedules/create",
            data={
                "household_id": "1",
                "issue_type": "Filter Replacement",
                "description": "Duplicate attempt",
                "due_date": "2026-12-12",
                "priority": "Medium",
                "assigned_worker_id": "2",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Duplicate prevented", r_sched_dup.data)
        self.logout()

        # Worker updates recommendation to 'Accepted' -> 'Completed' and completes schedule
        self.login("worker", "worker123")
        recs_page = self.client.get("/recommendations")
        self.assertEqual(recs_page.status_code, 200)
        rec_match = re.search(r"/recommendations/(\d+)/update", recs_page.data.decode("utf-8"))
        if rec_match:
            rec_id = rec_match.group(1)
            r_upd = self.client.post(
                f"/recommendations/{rec_id}/update",
                data={"status": "Inspection Scheduled", "worker_notes": "Scheduled visit"},
                follow_redirects=True,
            )
            self.assertIn(b"Inspection Scheduled", r_upd.data)

        sched_page = self.client.get("/schedules")
        sched_match = re.search(r"/schedules/(\d+)/complete", sched_page.data.decode("utf-8"))
        self.assertIsNotNone(sched_match)
        r_comp = self.client.post(
            f"/schedules/{sched_match.group(1)}/complete",
            data={"status": "Completed", "inspection_notes": "Filter replaced and verified"},
            follow_redirects=True,
        )
        self.assertIn(b"Filter replaced and verified", r_comp.data)

    def test_06_stage8_impact_insights_awareness_settings_tamil_and_demo(self):
        # Admin views Impact Dashboard (with household drill-down), Insights, Settings, Demo Mode
        self.login("admin", "admin123")
        r_imp = self.client.get("/impact-dashboard?household_id=1")
        self.assertEqual(r_imp.status_code, 200)
        self.assertIn(b"Healthy Village Impact Dashboard", r_imp.data)
        self.assertIn(b"Household Drill-Down: H001", r_imp.data)

        r_ins = self.client.get("/insights")
        self.assertEqual(r_ins.status_code, 200)
        self.assertIn(b"Greywater Management Insights", r_ins.data)

        r_set = self.client.post(
            "/settings",
            data={
                "village_name": "Periyar Nagar",
                "app_name": "AQUAGUARD",
                "default_language": "ta",
                "filter_inspection_interval_days": "60",
                "high_water_level_pct": "88",
                "no_flow_lpm": "0.1",
                "low_flow_ratio": "0.5",
                "offline_minutes": "15",
                "enable_worker_notifications": "1",
                "enable_resident_notifications": "1",
            },
            follow_redirects=True,
        )
        self.assertEqual(r_set.status_code, 200)
        # Verify Tamil nav label rendered
        self.assertIn("முகப்பு".encode("utf-8"), r_set.data)
        # Switch back to English
        self.client.get("/set-language/en", follow_redirects=True)

        # Backup & download
        self.assertEqual(self.client.get("/admin/backup").status_code, 302)
        dl = self.client.get("/admin/backup/download")
        self.assertEqual(dl.status_code, 200)
        dl.close()

        # Demo mode create & reset without deleting real households
        r_demo_create = self.client.post("/demo/create", follow_redirects=True)
        self.assertIn(b"DEMO-001", r_demo_create.data)
        r_demo_reset = self.client.post("/demo/reset", follow_redirects=True)
        self.assertIn(b"Real village data is untouched", r_demo_reset.data)

        # Publish awareness post
        r_aw = self.client.post(
            "/awareness/publish",
            data={
                "category": "Stagnant-Water Prevention",
                "title": "Keep Drains Covered",
                "content": "Cover open channels to prevent stagnant water.",
                "is_published": "1",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Keep Drains Covered", r_aw.data)
        self.logout()

        # Resident views awareness and submits feedback
        self.login("resident", "resident123")
        r_res_aw = self.client.get("/awareness")
        self.assertEqual(r_res_aw.status_code, 200)
        self.assertIn(b"Keep Drains Covered", r_res_aw.data)
        r_fb = self.client.post(
            "/feedback/submit",
            data={"post_id": "1", "helpful": "1", "feedback_text": "Very helpful guidance!"},
            follow_redirects=True,
        )
        self.assertIn(b"Very helpful guidance!", r_fb.data)

    def test_07_resident_complaint_location_photo_and_panchayat_verification(self):
        # Minimal valid 1x1 PNG header + bytes
        valid_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"

        # 1. Resident logs in and sees "Report a Sanitation Problem" on dashboard
        self.login("resident", "resident123")
        dash = self.client.get("/dashboard")
        self.assertIn(b"Report a Sanitation Problem", dash.data)
        self.assertIn(b"Share Problem Location", dash.data)

        # Invalid photograph format rejected
        r_bad_photo = self.client.post(
            "/complaints/submit",
            data={
                "category": "Stagnant Greywater",
                "description": "Test stagnant pool",
                "location_text": "Near North Street",
                "photo": (io.BytesIO(b"not an image"), "malware.txt"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Invalid photograph format", r_bad_photo.data)

        # Missing required location/description rejected via API
        r_bad_api = self.client.post(
            "/api/panchayat/complaints",
            json={"category": "Stagnant Greywater", "description": "", "location_text": ""},
        )
        self.assertEqual(r_bad_api.status_code, 400)

        # Valid complaint with GPS coordinates and valid PNG photograph
        r_ok = self.client.post(
            "/api/panchayat/complaints",
            data={
                "category": "Stagnant Greywater",
                "description": "Stagnant greywater pooling near drain",
                "location_text": "North Street Culvert, Ward 1",
                "location_method": "gps",
                "latitude": "11.018500",
                "longitude": "76.958200",
                "photo": (io.BytesIO(valid_png), "evidence.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(r_ok.status_code, 201)
        cmp_data = r_ok.get_json()["complaint"]
        cid = cmp_data["id"]
        self.assertEqual(cmp_data["verification_status"], "Awaiting Panchayat Review")
        self.assertIsNotNone(cmp_data["resident_photo_url"])

        # Manual-location complaint without GPS coordinates also succeeds
        r_manual = self.client.post(
            "/api/panchayat/complaints",
            json={
                "category": "Potential Mosquito-Risk Conditions",
                "description": "Uncovered soak pit channel",
                "location_text": "12 South Street, Ward 2",
                "location_method": "manual",
            },
        )
        self.assertEqual(r_manual.status_code, 201)
        self.assertIsNone(r_manual.get_json()["complaint"]["latitude"])

        # Resident cannot access Panchayat Verification or admin API
        self.assertEqual(self.client.get("/panchayat/verification").status_code, 302)
        self.assertEqual(self.client.get("/api/panchayat/complaints").status_code, 403)

        # Resident can view own complaints and own photo
        my_cmps = self.client.get("/api/resident/my-complaints")
        self.assertEqual(my_cmps.status_code, 200)
        photo_resp = self.client.get(cmp_data["resident_photo_url"])
        self.assertEqual(photo_resp.status_code, 200)
        photo_resp.close()
        self.logout()

        # 2. Worker cannot view unassigned complaint photo or submit report before assignment
        self.login("worker", "worker123")
        self.assertEqual(self.client.get(cmp_data["resident_photo_url"]).status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/api/panchayat/complaints/{cid}/inspection-report",
                json={"observations": "Unauthorized attempt"},
            ).status_code,
            403,
        )
        self.logout()

        # 3. Admin views Panchayat Verification dashboard & assigns worker
        self.login("admin", "admin123")
        ver_page = self.client.get("/panchayat/verification")
        self.assertEqual(ver_page.status_code, 200)
        self.assertIn(cmp_data["complaint_code"].encode("utf-8"), ver_page.data)

        r_assign = self.client.post(
            f"/api/panchayat/complaints/{cid}/assign-inspection",
            json={"assigned_worker_id": 2, "priority": "High"},
        )
        self.assertEqual(r_assign.status_code, 200)
        self.assertEqual(r_assign.get_json()["complaint"]["verification_status"], "Inspection Assigned")
        self.logout()

        # 4. Worker views assigned inspection, photo, and submits inspection report + photo
        self.login("worker", "worker123")
        wi_page = self.client.get("/worker/inspections")
        self.assertEqual(wi_page.status_code, 200)
        self.assertIn(cmp_data["complaint_code"].encode("utf-8"), wi_page.data)

        r_insp = self.client.post(
            f"/api/panchayat/complaints/{cid}/inspection-report",
            data={
                "inspection_datetime": "2026-11-28T14:30",
                "observations": "Confirmed stagnant greywater near culvert.",
                "stagnant_greywater_observed": "yes",
                "recommended_action": "Clear culvert silt and flush drain",
                "inspection_photo": (io.BytesIO(valid_png), "site.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(r_insp.status_code, 201)
        self.assertEqual(r_insp.get_json()["complaint"]["verification_status"], "Inspection Completed")
        self.logout()

        # 5. Admin verification requires remark; then verifies complaint & marks resolved
        self.login("admin", "admin123")
        r_no_rem = self.client.patch(
            f"/api/panchayat/complaints/{cid}/verification",
            json={"decision": "Verified", "verification_remark": ""},
        )
        self.assertEqual(r_no_rem.status_code, 400)

        r_ver = self.client.patch(
            f"/api/panchayat/complaints/{cid}/verification",
            json={"decision": "Verified", "verification_remark": "Field inspection confirmed stagnant greywater."},
        )
        self.assertEqual(r_ver.status_code, 200)
        self.assertEqual(r_ver.get_json()["complaint"]["verification_status"], "Verified")
        self.assertEqual(r_ver.get_json()["complaint"]["resolution_status"], "In Progress")

        r_res = self.client.patch(
            f"/api/panchayat/complaints/{cid}/verification",
            json={"decision": "Resolved", "verification_remark": "Culvert cleared and verified."},
        )
        self.assertEqual(r_res.status_code, 200)
        self.assertEqual(r_res.get_json()["complaint"]["resolution_status"], "Resolved")
        self.logout()

        # 6. Resident sees updated verification & resolution statuses
        self.login("resident", "resident123")
        r_my = self.client.get("/api/resident/my-complaints").get_json()["complaints"]
        target = next(item for item in r_my if item["id"] == cid)
        self.assertEqual(target["verification_status"], "Verified")
        self.assertEqual(target["resolution_status"], "Resolved")

    def test_08_multilingual_citizen_onboarding_and_settings(self):
        # 1. Logged-out visitor can open onboarding, choose Tamil, and retain choice in session
        r_ta = self.client.get("/onboarding?lang=ta")
        self.assertEqual(r_ta.status_code, 200)
        self.assertIn("AQUAGUARD-க்கு நல்வரவு", r_ta.text)
        self.assertIn("நீங்கள் எந்த மொழியைப் பயன்படுத்த விரும்புகிறீர்கள்?", r_ta.text)
        self.assertIn("கேளுங்கள்", r_ta.text)
        self.assertIn("மீண்டும் கேள்", r_ta.text)
        self.assertIn("தவிர்", r_ta.text)
        self.assertIn("இந்த சாதனத்தில் தமிழ் குரல் வழிகாட்டி கிடைக்கவில்லை", r_ta.text)
        self.assertNotIn("navigator.geolocation", r_ta.text)

        # 2. English onboarding has all 5 steps, controls, and ready message
        r_en = self.client.get("/onboarding?lang=en")
        self.assertEqual(r_en.status_code, 200)
        self.assertIn("Which language would you like to use?", r_en.text)
        self.assertIn("How to Report a Problem", r_en.text)
        self.assertIn("How to Submit a Complaint", r_en.text)
        self.assertIn("How to Share Photo and Location", r_en.text)
        self.assertIn("How Panchayat Handles the Complaint", r_en.text)
        self.assertIn("How to Track Complaint Status", r_en.text)
        self.assertIn("You&#39;re ready to use AQUAGUARD!", r_en.text)
        self.assertIn("Previous", r_en.text)
        self.assertIn("Next", r_en.text)
        self.assertIn("Skip Guide", r_en.text)
        self.assertIn("Listen", r_en.text)
        self.assertIn("Replay", r_en.text)
        self.assertIn("Stop", r_en.text)

        # 3. Admin and worker are not forced into resident onboarding
        r_adm = self.login("admin", "admin123")
        self.assertNotIn("/onboarding", r_adm.request.path)
        r_adm_ob = self.client.get("/onboarding", follow_redirects=False)
        self.assertEqual(r_adm_ob.status_code, 302)
        self.logout()

        # 4. First-time resident (onboarding_completed = 0) is redirected to /onboarding on login & /dashboard
        conn = aquaguard.get_db()
        conn.execute(
            "UPDATE users SET onboarding_completed = 0, preferred_language = 'en' WHERE username = 'resident'"
        )
        conn.commit()
        conn.close()

        r_first = self.client.post(
            "/",
            data={"username": "resident", "password": "resident123"},
            follow_redirects=False,
        )
        self.assertEqual(r_first.status_code, 302)
        self.assertIn("/onboarding", r_first.headers["Location"])

        r_dash_blocked = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(r_dash_blocked.status_code, 302)
        self.assertIn("/onboarding", r_dash_blocked.headers["Location"])

        # 5. Start interactive guided tour with Tamil selected -> lands on real /dashboard?tour=1&step=1
        r_start = self.client.post(
            "/onboarding/start",
            data={"lang": "ta"},
            follow_redirects=True,
        )
        self.assertEqual(r_start.status_code, 200)
        self.assertIn("guided_tour.js", r_start.text)
        self.assertIn("சுகாதார பிரச்சனையைத் தெரிவி", r_start.text)
        self.assertIn("res-cmp-photo-preview", r_start.text)

        # 6. Real complaint submission with real photo during tour -> saves to SQLite & redirects to Step 6 on /complaints
        from io import BytesIO
        fake_png = BytesIO(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde")
        r_sub = self.client.post(
            "/complaints/submit",
            data={
                "next_url": "dashboard",
                "tour_mode": "1",
                "location_method": "manual",
                "category": "Stagnant Greywater",
                "description": "Real-time onboarding test greywater stagnation near gate.",
                "location_text": "12 South Street, Ward 2",
                "photo": (fake_png, "test_evidence.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(r_sub.status_code, 302)
        self.assertIn("/complaints", r_sub.headers["Location"])
        self.assertIn("tour=1", r_sub.headers["Location"])
        self.assertIn("step=6", r_sub.headers["Location"])

        r_step6 = self.client.get(r_sub.headers["Location"])
        self.assertEqual(r_step6.status_code, 200)
        self.assertIn("Real-time onboarding test greywater stagnation near gate.", r_step6.text)
        self.assertIn("my-complaints-section", r_step6.text)

        # 7. Complete onboarding via JSON (Finish Tour) -> persists onboarding_completed = 1 & preferred_language
        r_comp = self.client.post(
            "/onboarding/complete",
            json={"lang": "ta"},
        )
        self.assertEqual(r_comp.status_code, 200)
        self.assertEqual(r_comp.get_json()["onboarding_completed"], 1)

        conn = aquaguard.get_db()
        u_row = conn.execute(
            "SELECT onboarding_completed, preferred_language FROM users WHERE username = 'resident'"
        ).fetchone()
        conn.close()
        self.assertEqual(u_row["onboarding_completed"], 1)
        self.assertEqual(u_row["preferred_language"], "ta")

        # 8. Returning resident login goes directly to dashboard with Help button & no forced tour
        self.logout()
        r_ret = self.client.post(
            "/",
            data={"username": "resident", "password": "resident123"},
            follow_redirects=False,
        )
        self.assertEqual(r_ret.status_code, 302)
        self.assertIn("/dashboard", r_ret.headers["Location"])
        r_dash = self.client.get("/dashboard")
        self.assertIn("help-how-to-use-btn", r_dash.text)
        self.assertIn("/resident/settings", r_dash.text)

        # 9. Admin and Worker dashboards remain unaffected (guided_tour.js not loaded)
        self.logout()
        r_wrk = self.login("worker", "worker123")
        self.assertNotIn("guided_tour.js", r_wrk.text)
        self.logout()

        # 10. Resident Settings allows switching language back to English without losing complaints
        self.login("resident", "resident123")
        conn = aquaguard.get_db()
        before_count = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE resident_id = (SELECT id FROM users WHERE username = 'resident')"
        ).fetchone()[0]
        conn.close()

        r_set = self.client.post(
            "/resident/settings",
            data={"preferred_language": "en"},
            follow_redirects=True,
        )
        self.assertEqual(r_set.status_code, 200)
        self.assertIn("Language preference saved.", r_set.text)

        conn = aquaguard.get_db()
        after_count = conn.execute(
            "SELECT COUNT(*) FROM complaints WHERE resident_id = (SELECT id FROM users WHERE username = 'resident')"
        ).fetchone()[0]
        conn.close()
        self.assertEqual(before_count, after_count)

    def test_09_real_village_sanitation_map_workflow(self):
        # 1. Admin registers a household with actual coordinates via POST /api/households
        self.login("admin", "admin123")
        r_bad_coords = self.client.post(
            "/api/households",
            json={
                "house_id": "H099",
                "owner_name": "Invalid Coords",
                "ward": "Ward 3",
                "address": "Test Street",
                "latitude": 120.0,
                "longitude": 76.95,
            },
        )
        self.assertEqual(r_bad_coords.status_code, 400)

        r_hh = self.client.post(
            "/api/households",
            json={
                "house_id": "H050",
                "owner_name": "M. Selvam",
                "ward": "Ward 3",
                "address": "45 Temple Street",
                "phone": "9876500001",
                "latitude": 11.0215,
                "longitude": 76.9612,
                "coordinate_source": "gps",
                "coordinate_verified": True,
            },
        )
        self.assertEqual(r_hh.status_code, 201)
        self.assertEqual(r_hh.get_json()["household"]["house_id"], "H050")

        # 2. Confirm its marker appears in GET /api/map/households
        r_map_hh = self.client.get("/api/map/households").get_json()
        h050 = next(h for h in r_map_hh["households"] if h["house_id"] == "H050")
        self.assertAlmostEqual(h050["latitude"], 11.0215, places=4)
        self.assertEqual(h050["coordinate_source"], "gps")
        self.assertTrue(h050["coordinate_verified"])
        self.logout()

        # 3. Resident submits a complaint WITH actual coordinates and another WITHOUT coordinates
        self.login("resident", "resident123")
        r_with_coords = self.client.post(
            "/complaints/submit",
            data={
                "category": "Drainage Blockage",
                "description": "Blocked culvert overflowing on Temple Street",
                "location_text": "Near Temple Street Junction",
                "location_method": "gps",
                "latitude": "11.022100",
                "longitude": "76.962300",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_with_coords.status_code, 302)

        r_no_coords = self.client.post(
            "/complaints/submit",
            data={
                "category": "Stagnant Greywater",
                "description": "Stagnant water behind community hall (no GPS)",
                "location_text": "Behind Community Hall, Ward 2",
                "location_method": "manual",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_no_coords.status_code, 302)

        # 4. Confirm mapped complaint appears in complaints and unmapped appears in unmapped_complaints
        r_res_map = self.client.get("/api/map/complaints").get_json()
        mapped_c = next(
            c for c in r_res_map["complaints"]
            if c["description"] == "Blocked culvert overflowing on Temple Street"
        )
        unmapped_c = next(
            c for c in r_res_map["unmapped_complaints"]
            if c["description"] == "Stagnant water behind community hall (no GPS)"
        )
        self.assertIsNotNone(mapped_c["latitude"])
        self.assertIsNone(unmapped_c["latitude"])
        cid = mapped_c["id"]

        # 5. Resident access permissions: cannot POST /api/households (403) and only sees own household
        r_res_hh_post = self.client.post(
            "/api/households",
            json={"house_id": "H051", "owner_name": "Blocked", "ward": "W1", "address": "A", "latitude": 11.0, "longitude": 76.9},
        )
        self.assertEqual(r_res_hh_post.status_code, 403)
        r_res_hh_list = self.client.get("/api/map/households").get_json()["households"]
        self.assertFalse(any(h["house_id"] == "H050" for h in r_res_hh_list))
        self.logout()

        # 6. Admin clicks marker -> GET /api/map/complaints/<id>, verifies, and assigns worker
        self.login("admin", "admin123")
        r_detail = self.client.get(f"/api/map/complaints/{cid}")
        self.assertEqual(r_detail.status_code, 200)
        self.assertEqual(r_detail.get_json()["complaint"]["complaint_code"], mapped_c["complaint_code"])

        r_ver = self.client.patch(
            f"/api/panchayat/complaints/{cid}/verification",
            json={"decision": "Verified", "verification_remark": "Evidence reviewed on map."},
        )
        self.assertEqual(r_ver.status_code, 200)

        r_ver_filter = self.client.get("/api/map/complaints?status=verified").get_json()["complaints"]
        self.assertTrue(any(c["id"] == cid for c in r_ver_filter))

        conn = aquaguard.get_db()
        worker_id = conn.execute("SELECT id FROM users WHERE username = 'worker'").fetchone()["id"]
        conn.close()

        r_assign = self.client.post(
            f"/api/panchayat/complaints/{cid}/assign-inspection",
            json={"assigned_worker_id": worker_id, "priority": "High"},
        )
        self.assertEqual(r_assign.status_code, 200)
        r_ass_filter = self.client.get("/api/map/complaints?status=assigned").get_json()["complaints"]
        self.assertTrue(any(c["id"] == cid for c in r_ass_filter))
        self.logout()

        # 7. Worker submits physical inspection report and cannot create households
        self.login("worker", "worker123")
        r_wrk_hh_post = self.client.post(
            "/api/households",
            json={"house_id": "H052", "owner_name": "Blocked", "ward": "W1", "address": "A", "latitude": 11.0, "longitude": 76.9},
        )
        self.assertEqual(r_wrk_hh_post.status_code, 403)

        r_ins = self.client.post(
            f"/api/panchayat/complaints/{cid}/inspection-report",
            json={"observations": "Cleared silt from culvert.", "recommended_action": "Drainage cleared"},
        )
        self.assertEqual(r_ins.status_code, 201)
        self.logout()

        # 8. Admin resolves complaint and map summary + resolved filter reflect updated status
        self.login("admin", "admin123")
        r_res = self.client.patch(
            f"/api/panchayat/complaints/{cid}/verification",
            json={"decision": "Resolved", "verification_remark": "Flow restored and verified."},
        )
        self.assertEqual(r_res.status_code, 200)

        r_res_filter = self.client.get("/api/map/complaints?status=resolved").get_json()["complaints"]
        self.assertTrue(any(c["id"] == cid for c in r_res_filter))

        r_sum = self.client.get("/api/map/summary").get_json()
        self.assertGreaterEqual(r_sum["total_households"], 1)
        self.assertGreaterEqual(r_sum["mapped_complaints"], 1)
        self.assertGreaterEqual(r_sum["resolved_complaints"], 1)

        r_map_page = self.client.get("/map")
        self.assertEqual(r_map_page.status_code, 200)
        self.assertIn("village_map.js", r_map_page.text)


if __name__ == "__main__":
    unittest.main()

