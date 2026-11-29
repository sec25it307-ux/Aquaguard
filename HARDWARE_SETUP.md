# AQUAGUARD – ESP32 Hardware Integration Guide (Stage 5)

> **Safety Notice:** Use **low-voltage electronics only (3.3V / 5V USB or battery power)** for any prototype assembly. Do **not** use mains-powered wiring. Any physical assembly, soldering, or water-related testing should be supervised by a qualified adult.
>
> **Scope Disclaimer:** Physical sensors measure tank water level, discharge flow rate, optional moisture/leakage, and optional temperature. They do **not** determine water quality, potability, or confirm mosquito presence.

---

## 1. Hardware Component List & Purpose

| Component | Voltage | Purpose |
| :--- | :--- | :--- |
| **ESP32 Development Board** | 3.3V logic (5V USB) | Reads sensor signals and transmits JSON telemetry over Wi-Fi to AQUAGUARD |
| **Water-Level Sensor** (Ultrasonic `HC-SR04` / `JSN-SR04T` or float/capacitive) | 3.3V / 5V | Measures greywater tank fill percentage (`0%`–`100%`) |
| **Water-Flow Sensor** (e.g., `YF-S201` Hall-effect) | 5V (pulse output) | Measures greywater outlet discharge rate in litres per minute (`L/min`) |
| **Optional Water-Leakage Sensor** (moisture/raindrop module) | 3.3V / 5V | Detects unexpected moisture/wetness near joints or tank base |
| **Optional Temperature Sensor** (e.g., `DS18B20` waterproof probe) | 3.3V | Records ambient/greywater temperature in `°C` |

---

## 2. Communication Architecture

```text
[Sensors] ---> [ESP32 Wi-Fi Node] ---> HTTPS / HTTP POST ---> [Flask: /api/iot/sensor-data] ---> [SQLite: sensor_readings]
                                           (X-Device-Token)
```

- Each ESP32 node authenticates with a unique **device token** passed in the `X-Device-Token` HTTP header.
- AQUAGUARD stores only the **hashed** token in the `iot_devices` table.
- Readings received via `/api/iot/sensor-data` are tagged `source = 'ESP32_HARDWARE'` (**LIVE HARDWARE DATA**), keeping them strictly separate from `SIMULATED` readings.

---

## 3. Expected Flask API Data Format

- **Endpoint**: `POST /api/iot/sensor-data`
- **Headers**:
  - `Content-Type: application/json`
  - `X-Device-Token: <your-one-time-device-token>`
- **JSON Payload**:
  ```json
  {
    "device_id": "ESP32-H001",
    "house_id": "H001",
    "water_level": 48.5,
    "flow_rate": 2.35,
    "leakage_status": false,
    "temperature_c": 28.4
  }
  ```
- **Success Response (`201 Created`)**:
  ```json
  {
    "message": "ESP32 hardware telemetry recorded.",
    "device_status": "Online",
    "reading": { "id": 15, "status": "Normal", "source": "ESP32_HARDWARE" },
    "maintenance_action": "none",
    "maintenance_id": null
  }
  ```

---

## 4. Example ESP32 Firmware Structure (Arduino C++)

```cpp
#include <WiFi.h>
#include <HTTPClient.h>

const char* WIFI_SSID = "YOUR_WIFI_SSID";
const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL = "http://<SERVER_IP>:5000/api/iot/sensor-data";
const char* DEVICE_ID = "ESP32-H001";
const char* HOUSE_ID = "H001";
const char* DEVICE_TOKEN = "PASTE_ONE_TIME_TOKEN_HERE";

void setup() {
  Serial.begin(115200);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
  }
}

void loop() {
  if (WiFi.status() == WL_CONNECTED) {
    float waterLevelPct = 45.0; // Replace with calibrated ultrasonic/level sensor reading
    float flowRateLpm = 2.4;    // Replace with calibrated Hall-effect pulse calculation
    bool leakageWet = false;    // Optional leakage digital/analog check

    HTTPClient http;
    http.begin(SERVER_URL);
    http.addHeader("Content-Type", "application/json");
    http.addHeader("X-Device-Token", DEVICE_TOKEN);

    String payload = String("{\"device_id\":\"") + DEVICE_ID +
                     "\",\"house_id\":\"" + HOUSE_ID +
                     "\",\"water_level\":" + String(waterLevelPct, 1) +
                     ",\"flow_rate\":" + String(flowRateLpm, 2) +
                     ",\"leakage_status\":" + (leakageWet ? "true" : "false") + "}";

    int code = http.POST(payload);
    Serial.printf("HTTP Response: %d\n", code);
    http.end();
  }
  delay(30000); // Send telemetry every 30 seconds
}
```

---

## 5. Sensor Calibration Requirements

- **Water-Level Sensor**: Measure the empty tank height (`H_empty` cm) and full tank height (`H_full` cm) to map distance `d` to percentage: `clamp((H_empty - d) / (H_empty - H_full) * 100, 0, 100)`.
- **Flow Sensor (`YF-S201`)**: Calibrate pulses-per-litre using a known 1-litre container test (`L/min = pulse_count / calibration_factor`).
- **Leakage Sensor**: Adjust potentiometer sensitivity in a dry vs damp cloth test before mounting.

---

## 6. Device Registration & Testing Without Hardware

1. Sign in as **Panchayat Administrator** (`admin` / `admin123`).
2. Open **IoT Devices** (`/devices`).
3. Enter a Device ID (e.g., `ESP32-H001`), select the household (e.g., `H001`), and click **Register Device & Generate Token**.
4. Copy the one-time token shown on screen.
5. Test without physical hardware using the included simulator script:
   ```powershell
   .\.venv\Scripts\python.exe scripts\simulate_esp32.py --device ESP32-H001 --house H001 --token <YOUR_TOKEN>
   ```

---

## 7. Troubleshooting

- **`401 Invalid or missing device authentication token`**: Verify `X-Device-Token` matches the one-time token generated during registration.
- **`403 Device is disabled`**: Re-enable the device in the **IoT Devices** page.
- **`403 Device is not associated with the specified household`**: Ensure `house_id` in JSON matches the household linked to `device_id`.
- **Device shows `DEVICE OFFLINE`**: No telemetry was received within the configured `offline_minutes` window (default: 15 minutes).
