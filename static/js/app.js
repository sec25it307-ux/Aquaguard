/**
 * AQUAGUARD – Frontend Interactive Controller (Stages 1–4)
 * Handles demo credential autofill, live dashboard polling, Community Dashboard
 * Chart.js charts, Monitoring charts & AJAX simulator, Leaflet.js Sanitation Map,
 * and maintenance filters.
 */

(function () {
    "use strict";

    let waterChart = null;
    let flowChart = null;

    function statusSlug(statusText) {
        return (statusText || "No Data").toLowerCase().replace(/\s+/g, "-");
    }

    function escapeHtml(value) {
        if (value === null || value === undefined) return "";
        return String(value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function formatShortTime(timestampStr) {
        if (!timestampStr) return "";
        const parts = timestampStr.split(" ");
        if (parts.length === 2) {
            return parts[1].slice(0, 5);
        }
        return timestampStr;
    }

    // -----------------------------------------------------------------------
    // 1. Login Page Demo Credential Buttons
    // -----------------------------------------------------------------------
    function initLoginDemoButtons() {
        const demoButtons = document.querySelectorAll(".demo-btn");
        if (!demoButtons.length) return;

        const usernameInput = document.getElementById("username");
        const passwordInput = document.getElementById("password");

        demoButtons.forEach((btn) => {
            btn.addEventListener("click", () => {
                if (usernameInput && passwordInput) {
                    usernameInput.value = btn.dataset.user || "";
                    passwordInput.value = btn.dataset.pass || "";
                    usernameInput.focus();
                }
            });
        });
    }

    // -----------------------------------------------------------------------
    // 2. Dashboard Live Refresh & Stage 4 Community Charts
    // -----------------------------------------------------------------------
    async function refreshDashboardData() {
        const table = document.getElementById("dashboard-households-table");
        if (!table) return;

        try {
            const resp = await fetch("/api/monitoring/latest");
            if (!resp.ok) return;
            const data = await resp.json();
            const households = data.households || [];

            let normalCount = 0;
            let alertCount = 0;

            households.forEach((h) => {
                if (h.latest_status === "Normal") normalCount += 1;
                if (h.latest_is_alert === 1) alertCount += 1;

                const row = table.querySelector(`tr[data-house-id="${CSS.escape(h.house_id)}"]`);
                if (!row) return;

                const waterCell = row.querySelector(".col-water");
                const flowCell = row.querySelector(".col-flow");
                const statusCell = row.querySelector(".col-status");
                const sourceCell = row.querySelector(".col-source");
                const timeCell = row.querySelector(".col-time");

                if (waterCell) {
                    waterCell.innerHTML =
                        h.latest_water_level !== null && h.latest_water_level !== undefined
                            ? `${Number(h.latest_water_level).toFixed(1)}%`
                            : '<span class="muted">No data</span>';
                }
                if (flowCell) {
                    flowCell.innerHTML =
                        h.latest_flow_rate !== null && h.latest_flow_rate !== undefined
                            ? `${Number(h.latest_flow_rate).toFixed(2)} L/min`
                            : '<span class="muted">No data</span>';
                }
                if (statusCell) {
                    const st = h.latest_status || "No Data";
                    statusCell.innerHTML = `<span class="status-badge status-${statusSlug(st)}">${escapeHtml(st)}</span>`;
                }
                if (sourceCell) {
                    sourceCell.innerHTML = h.latest_source
                        ? `<span class="source-badge source-${h.latest_source.toLowerCase()}">${escapeHtml(h.latest_source)}</span>`
                        : '<span class="muted">&mdash;</span>';
                }
                if (timeCell) {
                    timeCell.textContent = h.latest_recorded_at || "Not recorded";
                }
            });

            const totalEl = document.getElementById("kpi-total-households");
            const normalEl = document.getElementById("kpi-normal-count");
            const alertEl = document.getElementById("kpi-alert-count");
            const syncEl = document.getElementById("dashboard-last-sync");

            if (totalEl) totalEl.textContent = households.length;
            if (normalEl) normalEl.textContent = normalCount;
            if (alertEl) alertEl.textContent = alertCount;
            if (syncEl) {
                syncEl.textContent = `Updated ${new Date().toLocaleTimeString()}`;
            }
        } catch (err) {
            console.error("Dashboard live refresh failed:", err);
        }
    }

    async function initCommunityCharts() {
        const statusCanvas = document.getElementById("complaintStatusChart");
        const categoryCanvas = document.getElementById("complaintCategoryChart");
        const monitoringCanvas = document.getElementById("monitoringSummaryChart");
        const trendCanvas = document.getElementById("monthlyTrendChart");

        if (!statusCanvas || typeof Chart === "undefined") return;

        try {
            const resp = await fetch("/api/community-stats");
            if (!resp.ok) return;
            const stats = await resp.json();

            const statusLabels = Object.keys(stats.complaint_status || {});
            const statusValues = Object.values(stats.complaint_status || {});
            new Chart(statusCanvas, {
                type: "doughnut",
                data: {
                    labels: statusLabels.length ? statusLabels : ["No Complaints"],
                    datasets: [
                        {
                            data: statusValues.length ? statusValues : [0],
                            backgroundColor: ["#f59e0b", "#1d4ed8", "#0284c7", "#166534"],
                        },
                    ],
                },
                options: { responsive: true, maintainAspectRatio: false },
            });

            const catLabels = Object.keys(stats.complaint_category || {});
            const catValues = Object.values(stats.complaint_category || {});
            new Chart(categoryCanvas, {
                type: "bar",
                data: {
                    labels: catLabels.length ? catLabels : ["No Data"],
                    datasets: [
                        {
                            label: "Complaints",
                            data: catValues.length ? catValues : [0],
                            backgroundColor: "#1d4ed8",
                            borderRadius: 5,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
                    plugins: { legend: { display: false } },
                },
            });

            const monLabels = Object.keys(stats.monitoring_summary || {});
            const monValues = Object.values(stats.monitoring_summary || {});
            new Chart(monitoringCanvas, {
                type: "bar",
                data: {
                    labels: monLabels,
                    datasets: [
                        {
                            label: "Households",
                            data: monValues,
                            backgroundColor: ["#166534", "#dc2626", "#f59e0b", "#991b1b", "#94a3b8"],
                            borderRadius: 5,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
                    plugins: { legend: { display: false } },
                },
            });

            const trendRows = stats.monthly_trend || [];
            new Chart(trendCanvas, {
                type: "line",
                data: {
                    labels: trendRows.length ? trendRows.map((r) => r.month) : ["No Data"],
                    datasets: [
                        {
                            label: "Monthly Complaints",
                            data: trendRows.length ? trendRows.map((r) => r.count) : [0],
                            borderColor: "#166534",
                            backgroundColor: "rgba(22, 101, 52, 0.14)",
                            borderWidth: 2.5,
                            tension: 0.25,
                            fill: true,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
                },
            });
        } catch (err) {
            console.error("Failed to load community dashboard charts:", err);
        }
    }

    function initDashboard() {
        const refreshBtn = document.getElementById("refresh-dashboard-btn");
        if (!document.getElementById("dashboard-households-table")) return;

        if (refreshBtn) {
            refreshBtn.addEventListener("click", refreshDashboardData);
        }
        initCommunityCharts();
        setInterval(refreshDashboardData, 15000);
    }

    // -----------------------------------------------------------------------
    // 3. Monitoring Page (Charts, Live Cards, Simulator)
    // -----------------------------------------------------------------------
    function renderCharts(history) {
        const waterCanvas = document.getElementById("waterLevelChart");
        const flowCanvas = document.getElementById("flowRateChart");
        if (!waterCanvas || !flowCanvas || typeof Chart === "undefined") return;

        const labels = history.map((item) => formatShortTime(item.recorded_at));
        const waterData = history.map((item) => Number(item.water_level));
        const flowData = history.map((item) => Number(item.flow_rate));

        if (waterChart) waterChart.destroy();
        if (flowChart) flowChart.destroy();

        waterChart = new Chart(waterCanvas, {
            type: "line",
            data: {
                labels,
                datasets: [
                    {
                        label: "Water Level (%)",
                        data: waterData,
                        borderColor: "#1d4ed8",
                        backgroundColor: "rgba(29, 78, 216, 0.12)",
                        borderWidth: 2.5,
                        pointRadius: 3.5,
                        tension: 0.25,
                        fill: true,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        min: 0,
                        max: 100,
                        title: { display: true, text: "Level (%)" },
                    },
                },
                plugins: {
                    legend: { display: true, position: "top" },
                },
            },
        });

        flowChart = new Chart(flowCanvas, {
            type: "line",
            data: {
                labels,
                datasets: [
                    {
                        label: "Flow Rate (L/min)",
                        data: flowData,
                        borderColor: "#166534",
                        backgroundColor: "rgba(22, 101, 52, 0.14)",
                        borderWidth: 2.5,
                        pointRadius: 3.5,
                        tension: 0.25,
                        fill: true,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        beginAtZero: true,
                        title: { display: true, text: "L/min" },
                    },
                },
                plugins: {
                    legend: { display: true, position: "top" },
                },
            },
        });
    }

    function updateMonitoringUI(payload) {
        const household = payload.household;
        const device = payload.device;
        const latest = payload.latest;
        const history = payload.history || [];
        const recentDesc = payload.recent_desc || [];
        const pendingTasks = payload.pending_maintenance || [];

        const waterEl = document.getElementById("latest-water-level");
        const tankEl = document.getElementById("latest-tank-info");
        const flowEl = document.getElementById("latest-flow-rate");
        const extraEl = document.getElementById("latest-extra-sensors");
        const statusEl = document.getElementById("latest-status-badge");
        const sourceEl = document.getElementById("latest-source-meta");
        const timeEl = document.getElementById("latest-recorded-at");
        const deviceMetaEl = document.getElementById("latest-device-meta");
        const modeBadge = document.getElementById("monitoring-mode-badge");
        const devPill = document.getElementById("device-status-pill");

        if (tankEl && household) {
            tankEl.textContent = `Tank capacity: ${household.tank_capacity_liters} L (${household.ward})`;
        }

        if (devPill && deviceMetaEl) {
            if (!device) {
                devPill.className = "source-badge source-simulated";
                devPill.textContent = "DEVICE OFFLINE";
                deviceMetaEl.textContent = "No ESP32 registered for this household";
            } else if (device.connection_status === "Online") {
                devPill.className = "source-badge source-esp32_hardware";
                devPill.textContent = "ESP32 ONLINE";
                deviceMetaEl.textContent = `Device: ${device.device_id} (Last seen: ${device.last_seen_at || "Just now"})`;
            } else {
                devPill.className = "source-badge source-simulated";
                devPill.textContent = device.connection_status === "Disabled" ? "DEVICE DISABLED" : "DEVICE OFFLINE";
                deviceMetaEl.textContent = `Device: ${device.device_id} (Last seen: ${device.last_seen_at || "Never"})`;
            }
        }

        if (modeBadge) {
            if (latest && latest.source === "ESP32_HARDWARE") {
                modeBadge.textContent = "LIVE HARDWARE DATA – ESP32 CONNECTED";
                modeBadge.className = "sim-banner-pill live-hw-pill";
            } else {
                modeBadge.textContent = "SIMULATED DATA – ESP32 NOT CONNECTED";
                modeBadge.className = "sim-banner-pill";
            }
        }

        const alertBanner = document.getElementById("active-alert-banner");
        const alertTitle = document.getElementById("alert-banner-title");
        const alertMsg = document.getElementById("alert-banner-message");

        if (latest) {
            if (waterEl) waterEl.textContent = `${Number(latest.water_level).toFixed(1)}%`;
            if (flowEl) flowEl.textContent = `${Number(latest.flow_rate).toFixed(2)} L/min`;
            if (extraEl) {
                const leakTxt =
                    latest.leakage_detected === 1
                        ? "WET (Leak!)"
                        : latest.leakage_detected === 0
                        ? "Dry"
                        : "N/A";
                const tempTxt =
                    latest.temperature_c !== null && latest.temperature_c !== undefined
                        ? `${Number(latest.temperature_c).toFixed(1)}°C`
                        : "N/A";
                extraEl.textContent = `Leakage: ${leakTxt} • Temp: ${tempTxt}`;
            }
            if (statusEl) {
                statusEl.className = `status-badge status-${statusSlug(latest.status)}`;
                statusEl.textContent = latest.status;
            }
            if (sourceEl) {
                sourceEl.textContent =
                    latest.source === "ESP32_HARDWARE" ? "Source: LIVE HARDWARE DATA" : "Source: SIMULATED DATA";
            }
            if (timeEl) timeEl.textContent = latest.recorded_at;

            if (alertBanner) {
                if (latest.is_alert === 1) {
                    alertBanner.classList.remove("hidden");
                    if (alertTitle) alertTitle.textContent = `ALERT: ${latest.status} (${household.house_id})`;
                    if (alertMsg) alertMsg.textContent = latest.alert_message || "Abnormal greywater reading detected.";
                } else {
                    alertBanner.classList.add("hidden");
                }
            }
        } else {
            if (waterEl) waterEl.textContent = "--%";
            if (flowEl) flowEl.textContent = "-- L/min";
            if (extraEl) extraEl.textContent = "Leakage: N/A • Temp: N/A";
            if (statusEl) {
                statusEl.className = "status-badge status-no-data";
                statusEl.textContent = "No Data";
            }
            if (sourceEl) sourceEl.textContent = "Source: --";
            if (timeEl) timeEl.textContent = "Not recorded";
            if (alertBanner) alertBanner.classList.add("hidden");
        }

        const tbody = document.querySelector("#readings-history-table tbody");
        if (tbody) {
            if (!recentDesc.length) {
                tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">No sensor readings recorded for this household yet.</td></tr>';
            } else {
                tbody.innerHTML = recentDesc
                    .map((r) => {
                        const note = r.alert_message ? escapeHtml(r.alert_message) : '<span class="muted">Normal operation</span>';
                        const leakPart = r.leakage_detected === 1 ? "Leak: Wet" : r.leakage_detected === 0 ? "Leak: Dry" : "";
                        const tempPart = r.temperature_c !== null && r.temperature_c !== undefined ? `${Number(r.temperature_c).toFixed(1)}°C` : "";
                        const extras = [leakPart, tempPart].filter(Boolean).join(" • ") || "—";
                        const srcLabel = r.source === "ESP32_HARDWARE" ? "LIVE HARDWARE DATA" : "SIMULATED DATA";
                        return `
                            <tr>
                                <td class="cell-secondary">${escapeHtml(r.recorded_at)}</td>
                                <td><strong>${Number(r.water_level).toFixed(1)}%</strong></td>
                                <td><strong>${Number(r.flow_rate).toFixed(2)} L/min</strong></td>
                                <td class="cell-secondary">${escapeHtml(extras)}</td>
                                <td><span class="status-badge status-${statusSlug(r.status)}">${escapeHtml(r.status)}</span></td>
                                <td><span class="source-badge source-${r.source.toLowerCase()}">${srcLabel}</span></td>
                                <td>${note}</td>
                            </tr>
                        `;
                    })
                    .join("");
            }
        }

        const maintContainer = document.getElementById("household-pending-maintenance");
        if (maintContainer) {
            if (!pendingTasks.length) {
                maintContainer.innerHTML = '<p class="muted">No unresolved maintenance tasks for this household.</p>';
            } else {
                maintContainer.innerHTML = pendingTasks
                    .map(
                        (task) => `
                        <div class="mini-task-item">
                            <strong>#M-${task.id} &bull; ${escapeHtml(task.issue_type)} (${escapeHtml(task.priority)})</strong>
                            <span>${escapeHtml(task.description)}</span>
                        </div>
                    `
                    )
                    .join("");
            }
        }

        renderCharts(history);
    }

    async function loadHouseholdMonitoring(houseId) {
        if (!houseId) return;
        try {
            const resp = await fetch(`/api/households/${encodeURIComponent(houseId)}/readings?limit=25`);
            if (!resp.ok) return;
            const data = await resp.json();
            updateMonitoringUI(data);
        } catch (err) {
            console.error("Failed to load household monitoring data:", err);
        }
    }

    function showSimulatorFeedback(message, type) {
        const box = document.getElementById("simulator-feedback");
        if (!box) return;
        box.className = `alert alert-${type}`;
        box.textContent = message;
        box.classList.remove("hidden");
    }

    function initMonitoring() {
        const houseSelect = document.getElementById("monitor-house-select");
        if (!houseSelect) return;

        const simHouseInput = document.getElementById("sim-house-id");
        const refreshBtn = document.getElementById("refresh-monitoring-btn");
        const simForm = document.getElementById("sensor-simulator-form");
        const presetButtons = document.querySelectorAll(".btn-preset");

        const syncSelectedHouse = () => {
            const houseId = houseSelect.value;
            if (simHouseInput) simHouseInput.value = houseId;
            loadHouseholdMonitoring(houseId);
        };

        houseSelect.addEventListener("change", syncSelectedHouse);
        if (refreshBtn) {
            refreshBtn.addEventListener("click", () => loadHouseholdMonitoring(houseSelect.value));
        }

        presetButtons.forEach((btn) => {
            btn.addEventListener("click", () => {
                const waterInput = document.getElementById("sim-water-level");
                const flowInput = document.getElementById("sim-flow-rate");
                if (waterInput && flowInput) {
                    waterInput.value = btn.dataset.water || "";
                    flowInput.value = btn.dataset.flow || "";
                }
            });
        });

        if (simForm) {
            simForm.addEventListener("submit", async (e) => {
                e.preventDefault();
                const houseId = houseSelect.value;
                const waterLevel = document.getElementById("sim-water-level").value;
                const flowRate = document.getElementById("sim-flow-rate").value;
                const leakageEl = document.getElementById("sim-leakage");
                const tempEl = document.getElementById("sim-temp");
                const submitBtn = document.getElementById("sim-submit-btn");

                if (submitBtn) submitBtn.disabled = true;

                try {
                    const resp = await fetch("/api/simulator/readings", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            house_id: houseId,
                            water_level: waterLevel,
                            flow_rate: flowRate,
                            leakage_detected: leakageEl && leakageEl.value !== "" ? leakageEl.value : null,
                            temperature_c: tempEl && tempEl.value !== "" ? tempEl.value : null,
                        }),
                    });

                    const result = await resp.json();
                    if (!resp.ok) {
                        showSimulatorFeedback(result.error || "Failed to record simulated reading.", "error");
                    } else {
                        const r = result.reading;
                        let msg = `Recorded: ${r.water_level}% water, ${r.flow_rate} L/min → Status: ${r.status}.`;
                        if (result.maintenance_action === "created") {
                            msg += ` Maintenance task #M-${result.maintenance_id} created.`;
                        } else if (result.maintenance_action === "existing_pending") {
                            msg += ` Linked to existing pending task #M-${result.maintenance_id} (duplicate prevented).`;
                        }
                        showSimulatorFeedback(msg, r.is_alert ? "info" : "success");
                        await loadHouseholdMonitoring(houseId);
                    }
                } catch (err) {
                    showSimulatorFeedback("Network error while submitting reading.", "error");
                } finally {
                    if (submitBtn) submitBtn.disabled = false;
                }
            });
        }

        syncSelectedHouse();
        setInterval(() => loadHouseholdMonitoring(houseSelect.value), 15000);
    }

    // -----------------------------------------------------------------------
    // 4. Village Sanitation Map (Leaflet.js + OpenStreetMap)
    // -----------------------------------------------------------------------
    async function initSanitationMap() {
        const mapEl = document.getElementById("sanitation-map");
        if (!mapEl || typeof L === "undefined") return;

        const map = L.map("sanitation-map").setView([11.0168, 76.9558], 13);
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: "&copy; OpenStreetMap contributors",
        }).addTo(map);

        try {
            const resp = await fetch("/api/map/markers");
            if (!resp.ok) return;
            const data = await resp.json();
            const markers = data.markers || [];

            if (!markers.length) {
                const emptyNotice = document.getElementById("map-empty-notice");
                if (emptyNotice) emptyNotice.classList.remove("hidden");
                return;
            }

            const bounds = [];
            markers.forEach((m) => {
                let color = "#1d4ed8";
                if (m.resolved) {
                    color = "#166534";
                } else if (m.kind === "complaint") {
                    color = "#dc2626";
                } else if (m.kind === "hotspot") {
                    color = "#d97706";
                }

                const marker = L.circleMarker([m.lat, m.lng], {
                    radius: 9,
                    color: "#ffffff",
                    weight: 2,
                    fillColor: color,
                    fillOpacity: 0.9,
                }).addTo(map);

                marker.bindPopup(
                    `<strong>${escapeHtml(m.title)}</strong><br>` +
                    `Location: ${escapeHtml(m.location)}<br>` +
                    `Status: <strong>${escapeHtml(m.status)}</strong><br>` +
                    `GPS: ${Number(m.lat).toFixed(5)}, ${Number(m.lng).toFixed(5)}`
                );

                bounds.push([m.lat, m.lng]);
            });

            if (bounds.length === 1) {
                map.setView(bounds[0], 15);
            } else if (bounds.length > 1) {
                map.fitBounds(bounds, { padding: [35, 35] });
            }
        } catch (err) {
            console.error("Failed to load sanitation map markers:", err);
        }
    }

    // -----------------------------------------------------------------------
    // 5. Maintenance Page Filter Tabs
    // -----------------------------------------------------------------------
    function initMaintenanceFilters() {
        const tabs = document.querySelectorAll(".filter-tab");
        const sections = document.querySelectorAll(".maintenance-section");
        if (!tabs.length || !sections.length) return;

        tabs.forEach((tab) => {
            tab.addEventListener("click", () => {
                tabs.forEach((t) => t.classList.remove("active"));
                tab.classList.add("active");

                const filter = tab.dataset.filter;
                sections.forEach((sec) => {
                    if (filter === "all" || sec.dataset.section === filter) {
                        sec.classList.remove("hidden");
                    } else {
                        sec.classList.add("hidden");
                    }
                });
            });
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        initLoginDemoButtons();
        initDashboard();
        initMonitoring();
        initSanitationMap();
        initMaintenanceFilters();
    });
})();
