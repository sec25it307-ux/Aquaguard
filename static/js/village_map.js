(function () {
    "use strict";

    const mapEl = document.getElementById("sanitation-map");
    if (!mapEl || typeof L === "undefined") {
        return;
    }

    const userRole = (document.body && document.body.dataset.userRole) || "";
    const workersScript = document.getElementById("map-workers-json");
    let workersList = [];
    if (workersScript) {
        try {
            workersList = JSON.parse(workersScript.textContent || "[]");
        } catch (e) {
            workersList = [];
        }
    }

    const map = L.map("sanitation-map").setView([11.0168, 76.9558], 13);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap contributors"
    }).addTo(map);

    const householdLayer = L.layerGroup().addTo(map);
    const complaintLayer = L.layerGroup().addTo(map);

    let currentStatusFilter = "all";
    let showHouseholds = true;
    let showComplaints = true;
    let pickMode = false;
    let firstLoad = true;

    const detailTitle = document.getElementById("detail-panel-title");
    const detailSub = document.getElementById("detail-panel-subtitle");
    const detailBody = document.getElementById("detail-panel-body");
    const emptyNotice = document.getElementById("map-empty-notice");
    const pollStatus = document.getElementById("map-poll-status");

    function escapeHtml(str) {
        const div = document.createElement("div");
        div.textContent = str == null ? "" : String(str);
        return div.innerHTML;
    }

    function markerColorForComplaint(c) {
        const res = (c.resolution_status || c.status || "").toLowerCase();
        const ver = (c.verification_status || "").toLowerCase();
        if (res === "resolved") return "#16a34a";
        if (ver === "verified" || ver === "inspection assigned" || res === "in progress") return "#d97706";
        return "#dc2626";
    }

    function createCircleMarker(lat, lng, color, fillColor) {
        return L.circleMarker([lat, lng], {
            radius: 9,
            color: color,
            weight: 2.5,
            fillColor: fillColor,
            fillOpacity: 0.85
        });
    }

    function updateSummary() {
        return fetch("/api/map/summary")
            .then((r) => r.json())
            .then((data) => {
                const setVal = (id, val) => {
                    const el = document.getElementById(id);
                    if (el) el.textContent = String(val ?? 0);
                };
                setVal("kpi-map-households", data.total_households);
                setVal("kpi-map-complaints", data.mapped_complaints);
                setVal("kpi-map-awaiting", data.awaiting_verification);
                setVal("kpi-map-verified", data.verified_complaints);
                setVal("kpi-map-assigned", data.assigned_inspections);
                setVal("kpi-map-resolved", data.resolved_complaints);
            })
            .catch(() => {});
    }

    function showHouseholdDetails(h) {
        detailTitle.textContent = "Household " + h.house_id;
        detailSub.textContent = h.owner_name + " (" + h.ward + ")";
        const verifiedBadge = h.coordinate_verified
            ? '<span class="status-badge" style="background:#dcfce7;color:#14532d;">Verified</span>'
            : '<span class="status-badge" style="background:#fef3c7;color:#92400e;">Unverified</span>';

        detailBody.innerHTML = `
            <div class="stack-form" style="gap:0.45rem;">
                <div><strong>Address:</strong> ${escapeHtml(h.address)}</div>
                <div><strong>Tank Capacity:</strong> ${escapeHtml(h.tank_capacity_liters)} L</div>
                <div><strong>Coordinates:</strong> ${Number(h.latitude).toFixed(6)}, ${Number(h.longitude).toFixed(6)}</div>
                <div><strong>Coordinate Source:</strong> ${escapeHtml((h.coordinate_source || "manual").toUpperCase())} ${verifiedBadge}</div>
                <div><strong>Latest Sensor Status:</strong> ${escapeHtml(h.latest_status || "No Data")}</div>
                ${h.phone ? `<div><strong>Contact:</strong> ${escapeHtml(h.phone)}</div>` : ""}
            </div>
        `;
    }

    function showComplaintDetails(complaintId) {
        detailTitle.textContent = "Loading complaint...";
        detailSub.textContent = "Fetching live SQLite record";
        detailBody.innerHTML = '<p class="cell-secondary">Loading...</p>';

        fetch("/api/map/complaints/" + complaintId)
            .then((r) => r.json())
            .then((data) => {
                if (!data.complaint) {
                    detailTitle.textContent = "Error";
                    detailBody.innerHTML = `<p class="cell-secondary">${escapeHtml(data.error || "Unable to load complaint.")}</p>`;
                    return;
                }
                const c = data.complaint;
                detailTitle.textContent = c.complaint_code + " — " + c.category;
                detailSub.textContent = "Submitted " + c.created_at;

                let photoHtml = "";
                if (c.photo_path) {
                    photoHtml = `<div style="margin:0.5rem 0;"><img src="/uploads/complaints/${encodeURIComponent(c.photo_path)}" alt="Complaint Evidence" style="max-width:100%;max-height:180px;border-radius:8px;border:1px solid #cbd5e1;"></div>`;
                }

                let inspectionsHtml = "";
                if (c.inspections && c.inspections.length > 0) {
                    inspectionsHtml = '<div style="margin-top:0.5rem;"><strong>Inspection Reports:</strong><ul style="padding-left:1.1rem;margin:0.25rem 0;">' +
                        c.inspections.map((ins) => `<li><strong>${escapeHtml(ins.worker_name || "Worker")}:</strong> ${escapeHtml(ins.observations)} <em>(${escapeHtml(ins.action_taken || "")})</em></li>`).join("") +
                        "</ul></div>";
                }

                let actionHtml = "";
                if (userRole === "admin") {
                    const workerOpts = workersList.map((w) =>
                        `<option value="${w.id}" ${Number(c.assigned_worker_id) === Number(w.id) ? "selected" : ""}>${escapeHtml(w.name)}</option>`
                    ).join("");
                    actionHtml = `
                        <hr style="margin:0.75rem 0;border:none;border-top:1px solid #e2e8f0;">
                        <div class="stack-form" style="gap:0.5rem;">
                            <strong style="color:#14532d;">Panchayat Verification</strong>
                            <input type="text" id="map-ver-remark" placeholder="Verification / rejection remark *" value="${escapeHtml(c.verification_remark || "")}">
                            <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
                                <button type="button" class="btn btn-sm btn-primary" data-ver-decision="Verified">Verify</button>
                                <button type="button" class="btn btn-sm btn-secondary" data-ver-decision="Rejected">Reject</button>
                                <button type="button" class="btn btn-sm btn-secondary" data-ver-decision="Resolved">Mark Resolved</button>
                            </div>
                            <strong style="color:#14532d;margin-top:0.35rem;">Assign Sanitation Worker</strong>
                            <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
                                <select id="map-assign-worker"><option value="">-- Select Worker --</option>${workerOpts}</select>
                                <button type="button" id="map-assign-btn" class="btn btn-sm btn-primary">Assign</button>
                            </div>
                            <div id="map-action-feedback" class="cell-secondary"></div>
                        </div>
                    `;
                } else if (userRole === "worker") {
                    actionHtml = `
                        <hr style="margin:0.75rem 0;border:none;border-top:1px solid #e2e8f0;">
                        <form id="map-worker-inspection-form" class="stack-form" style="gap:0.45rem;">
                            <strong style="color:#14532d;">Submit Inspection Report</strong>
                            <textarea name="observations" rows="2" placeholder="Field inspection observations *" required></textarea>
                            <input type="text" name="recommended_action" placeholder="Recommended action / action taken (optional)">
                            <input type="file" name="inspection_photo" accept=".jpg,.jpeg,.png,image/jpeg,image/png">
                            <button type="submit" class="btn btn-sm btn-primary">Submit Inspection</button>
                            <div id="map-action-feedback" class="cell-secondary"></div>
                        </form>
                    `;
                }

                detailBody.innerHTML = `
                    <div class="stack-form" style="gap:0.4rem;">
                        <div><strong>Description:</strong> ${escapeHtml(c.description)}</div>
                        <div><strong>Location:</strong> ${escapeHtml(c.location_text)}</div>
                        <div><strong>Coordinates:</strong> ${c.latitude != null ? Number(c.latitude).toFixed(6) + ", " + Number(c.longitude).toFixed(6) : "N/A"} (${escapeHtml((c.location_method || "manual").toUpperCase())})</div>
                        <div><strong>Verification Status:</strong> <span class="status-badge">${escapeHtml(c.verification_status)}</span></div>
                        <div><strong>Assigned Worker:</strong> ${escapeHtml(c.assigned_worker_name || "Unassigned")}</div>
                        <div><strong>Resolution Status:</strong> <span class="status-badge">${escapeHtml(c.resolution_status)}</span></div>
                        ${c.verification_remark ? `<div><strong>Panchayat Remark:</strong> ${escapeHtml(c.verification_remark)}</div>` : ""}
                        ${c.worker_remarks ? `<div><strong>Worker Remarks:</strong> ${escapeHtml(c.worker_remarks)}</div>` : ""}
                        ${photoHtml}
                        ${inspectionsHtml}
                        <div style="margin-top:0.4rem;">
                            <a href="${escapeHtml(c.portal_url)}" class="btn btn-sm btn-secondary">Open Complete Record</a>
                        </div>
                        ${actionHtml}
                    </div>
                `;

                // Bind Admin actions
                detailBody.querySelectorAll("[data-ver-decision]").forEach((btn) => {
                    btn.addEventListener("click", function () {
                        const remark = (document.getElementById("map-ver-remark").value || "").trim();
                        const fb = document.getElementById("map-action-feedback");
                        fetch("/api/panchayat/complaints/" + c.id + "/verification", {
                            method: "PATCH",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ decision: this.dataset.verDecision, verification_remark: remark })
                        })
                            .then((r) => r.json().then((d) => ({ ok: r.ok, data: d })))
                            .then(({ ok, data: d }) => {
                                if (!ok) {
                                    fb.textContent = d.error || "Failed to update verification.";
                                    fb.style.color = "#b91c1c";
                                    return;
                                }
                                refreshAll().then(() => showComplaintDetails(c.id));
                            });
                    });
                });

                const assignBtn = document.getElementById("map-assign-btn");
                if (assignBtn) {
                    assignBtn.addEventListener("click", function () {
                        const workerId = document.getElementById("map-assign-worker").value;
                        const fb = document.getElementById("map-action-feedback");
                        if (!workerId) {
                            fb.textContent = "Please select a sanitation worker.";
                            fb.style.color = "#b91c1c";
                            return;
                        }
                        fetch("/api/panchayat/complaints/" + c.id + "/assign-inspection", {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ assigned_worker_id: Number(workerId), priority: "Medium" })
                        })
                            .then((r) => r.json().then((d) => ({ ok: r.ok, data: d })))
                            .then(({ ok, data: d }) => {
                                if (!ok) {
                                    fb.textContent = d.error || "Failed to assign worker.";
                                    fb.style.color = "#b91c1c";
                                    return;
                                }
                                refreshAll().then(() => showComplaintDetails(c.id));
                            });
                    });
                }

                // Bind Worker inspection form
                const insForm = document.getElementById("map-worker-inspection-form");
                if (insForm) {
                    insForm.addEventListener("submit", function (ev) {
                        ev.preventDefault();
                        const fb = document.getElementById("map-action-feedback");
                        const fd = new FormData(insForm);
                        fetch("/api/panchayat/complaints/" + c.id + "/inspection-report", {
                            method: "POST",
                            body: fd
                        })
                            .then((r) => r.json().then((d) => ({ ok: r.ok, data: d })))
                            .then(({ ok, data: d }) => {
                                if (!ok) {
                                    fb.textContent = d.error || "Failed to submit inspection.";
                                    fb.style.color = "#b91c1c";
                                    return;
                                }
                                refreshAll().then(() => showComplaintDetails(c.id));
                            });
                    });
                }
            });
    }

    function renderUnmappedComplaints(list) {
        const tbody = document.getElementById("unmapped-complaints-body");
        const countEl = document.getElementById("unmapped-complaints-count");
        if (countEl) countEl.textContent = String(list.length);
        if (!tbody) return;
        if (list.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">All matching complaints have coordinates mapped above.</td></tr>';
            return;
        }
        tbody.innerHTML = list.map((c) => `
            <tr>
                <td><strong>${escapeHtml(c.complaint_code)}</strong></td>
                <td>${escapeHtml(c.category)}</td>
                <td>${escapeHtml(c.location_text)}</td>
                <td><span class="status-badge">${escapeHtml(c.verification_status)}</span></td>
                <td><span class="status-badge">${escapeHtml(c.resolution_status)}</span></td>
            </tr>
        `).join("");
    }

    function fitMapBounds() {
        const pts = [];
        if (showHouseholds) {
            householdLayer.eachLayer((l) => { if (l.getLatLng) pts.push(l.getLatLng()); });
        }
        if (showComplaints) {
            complaintLayer.eachLayer((l) => { if (l.getLatLng) pts.push(l.getLatLng()); });
        }
        if (pts.length > 0) {
            map.fitBounds(L.latLngBounds(pts), { padding: [35, 35], maxZoom: 16 });
        } else {
            map.setView([11.0168, 76.9558], 13);
        }
    }

    function refreshAll() {
        const hhReq = fetch("/api/map/households").then((r) => r.json());
        const cmpReq = fetch("/api/map/complaints?status=" + encodeURIComponent(currentStatusFilter)).then((r) => r.json());
        const sumReq = updateSummary();

        return Promise.all([hhReq, cmpReq, sumReq]).then(([hhData, cmpData]) => {
            householdLayer.clearLayers();
            complaintLayer.clearLayers();

            const households = hhData.households || [];
            const complaints = cmpData.complaints || [];

            if (showHouseholds) {
                households.forEach((h) => {
                    const marker = createCircleMarker(h.latitude, h.longitude, "#1d4ed8", "#2563eb");
                    marker.bindTooltip(h.house_id + " — " + h.owner_name);
                    marker.on("click", () => showHouseholdDetails(h));
                    marker.addTo(householdLayer);
                });
            }

            if (showComplaints) {
                complaints.forEach((c) => {
                    const col = markerColorForComplaint(c);
                    const marker = createCircleMarker(c.latitude, c.longitude, col, col);
                    marker.bindTooltip(c.complaint_code + " (" + c.verification_status + ")");
                    marker.on("click", () => showComplaintDetails(c.id));
                    marker.addTo(complaintLayer);
                });
            }

            renderUnmappedComplaints(cmpData.unmapped_complaints || []);

            const totalMapped = (showHouseholds ? households.length : 0) + (showComplaints ? complaints.length : 0);
            if (emptyNotice) {
                emptyNotice.style.display = totalMapped === 0 ? "block" : "none";
            }

            if (firstLoad) {
                firstLoad = false;
                fitMapBounds();
            }

            if (pollStatus) {
                pollStatus.textContent = "Last synced: " + new Date().toLocaleTimeString();
            }
        }).catch(() => {});
    }

    // Status filter buttons
    document.querySelectorAll(".map-filter-btn").forEach((btn) => {
        btn.addEventListener("click", function () {
            document.querySelectorAll(".map-filter-btn").forEach((b) => {
                b.classList.remove("btn-primary");
                b.classList.add("btn-secondary");
            });
            this.classList.remove("btn-secondary");
            this.classList.add("btn-primary");
            currentStatusFilter = this.dataset.status || "all";
            refreshAll();
        });
    });

    const hhToggle = document.getElementById("toggle-households");
    const cmpToggle = document.getElementById("toggle-complaints");
    if (hhToggle) hhToggle.addEventListener("change", function () { showHouseholds = this.checked; refreshAll(); });
    if (cmpToggle) cmpToggle.addEventListener("change", function () { showComplaints = this.checked; refreshAll(); });

    const centerBtn = document.getElementById("map-center-btn");
    const refreshBtn = document.getElementById("map-refresh-btn");
    if (centerBtn) centerBtn.addEventListener("click", fitMapBounds);
    if (refreshBtn) refreshBtn.addEventListener("click", refreshAll);

    // Admin Household Registration + Map Pick Mode
    const pickBtn = document.getElementById("toggle-pick-coords-btn");
    const mhLat = document.getElementById("mh-lat");
    const mhLng = document.getElementById("mh-lng");
    const mhSrc = document.getElementById("mh-source");
    const mhGpsBtn = document.getElementById("mh-gps-btn");
    const mhForm = document.getElementById("map-household-form");
    const mhFeedback = document.getElementById("mh-form-feedback");

    if (pickBtn) {
        pickBtn.addEventListener("click", function () {
            pickMode = !pickMode;
            this.textContent = pickMode ? "Click Map Now (Cancel Pick)" : "Pick Coordinates on Map";
            this.classList.toggle("btn-primary", pickMode);
            this.classList.toggle("btn-secondary", !pickMode);
        });
    }

    map.on("click", function (ev) {
        if (!pickMode || !mhLat || !mhLng) return;
        mhLat.value = ev.latlng.lat.toFixed(6);
        mhLng.value = ev.latlng.lng.toFixed(6);
        if (mhSrc) mhSrc.value = "manual";
        pickMode = false;
        if (pickBtn) {
            pickBtn.textContent = "Pick Coordinates on Map";
            pickBtn.classList.remove("btn-primary");
            pickBtn.classList.add("btn-secondary");
        }
    });

    if (mhGpsBtn) {
        mhGpsBtn.addEventListener("click", function () {
            if (!("geolocation" in navigator)) {
                if (mhFeedback) mhFeedback.textContent = "GPS is not supported in this browser. Enter coordinates manually.";
                return;
            }
            navigator.geolocation.getCurrentPosition(
                function (pos) {
                    if (mhLat) mhLat.value = pos.coords.latitude.toFixed(6);
                    if (mhLng) mhLng.value = pos.coords.longitude.toFixed(6);
                    if (mhSrc) mhSrc.value = "gps";
                    if (mhFeedback) mhFeedback.textContent = "GPS coordinates captured.";
                },
                function () {
                    if (mhFeedback) mhFeedback.textContent = "Unable to access GPS. Enter coordinates manually or pick on the map.";
                },
                { enableHighAccuracy: true, timeout: 8000 }
            );
        });
    }

    if (mhForm) {
        mhForm.addEventListener("submit", function (ev) {
            ev.preventDefault();
            const payload = {
                house_id: document.getElementById("mh-house-id").value.trim(),
                owner_name: document.getElementById("mh-owner").value.trim(),
                ward: document.getElementById("mh-ward").value.trim(),
                phone: document.getElementById("mh-phone").value.trim(),
                address: document.getElementById("mh-address").value.trim(),
                latitude: mhLat.value.trim(),
                longitude: mhLng.value.trim(),
                coordinate_source: mhSrc.value,
                coordinate_verified: document.getElementById("mh-verified").checked
            };
            fetch("/api/households", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload)
            })
                .then((r) => r.json().then((d) => ({ ok: r.ok, data: d })))
                .then(({ ok, data }) => {
                    if (!ok) {
                        mhFeedback.textContent = data.error || "Failed to register household.";
                        mhFeedback.style.color = "#b91c1c";
                        return;
                    }
                    mhFeedback.textContent = "Household " + data.household.house_id + " registered and plotted!";
                    mhFeedback.style.color = "#15803d";
                    mhForm.reset();
                    refreshAll().then(() => {
                        map.setView([data.household.latitude, data.household.longitude], 15);
                    });
                });
        });
    }

    refreshAll();
    setInterval(refreshAll, 15000);
})();
