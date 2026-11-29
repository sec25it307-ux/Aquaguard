"""
Simulated ESP32 Telemetry Sender for AQUAGUARD (Stage 5)
Tests POST /api/iot/sensor-data using a registered device token without physical hardware.

Usage:
    python scripts/simulate_esp32.py --device ESP32-H001 --house H001 --token <DEVICE_TOKEN>
"""

import argparse
import requests


def main():
    parser = argparse.ArgumentParser(description="Send simulated ESP32 telemetry to AQUAGUARD.")
    parser.add_argument("--url", default="http://127.0.0.1:5000/api/iot/sensor-data", help="AQUAGUARD IoT API URL")
    parser.add_argument("--device", required=True, help="Registered Device ID (e.g., ESP32-H001)")
    parser.add_argument("--house", required=True, help="Associated Household ID (e.g., H001)")
    parser.add_argument("--token", required=True, help="One-time device authentication token")
    parser.add_argument("--water", type=float, default=54.2, help="Water level percentage (0-100)")
    parser.add_argument("--flow", type=float, default=2.35, help="Flow rate in L/min")
    parser.add_argument("--leak", action="store_true", help="Simulate leakage sensor wet condition")
    parser.add_argument("--temp", type=float, default=28.5, help="Optional temperature in Celsius")
    args = parser.parse_args()

    payload = {
        "device_id": args.device,
        "house_id": args.house,
        "water_level": args.water,
        "flow_rate": args.flow,
        "leakage_status": args.leak,
        "temperature_c": args.temp,
    }

    resp = requests.post(
        args.url,
        json=payload,
        headers={"X-Device-Token": args.token},
        timeout=10,
    )
    print(f"HTTP {resp.status_code}: {resp.json()}")


if __name__ == "__main__":
    main()
