"""Fake MOKO gateway with four cold-storage sensors, for demos without hardware.

Scenario (times from start):
- Vaccine Fridge A: normal 4-6 °C, a door opening every ~2 min gives a short spike
  that stays under the alarm delay, so no alarm (shows the delay feature).
- Vaccine Fridge B: compressor failure at 1:30 -> warms to ~12 °C -> HIGH alarm,
  repaired at 7:00 -> cools back -> RECOVERED.
- Freezer C: steady around -19 °C. Its data is sent as raw BLE bytes (S05T format)
  to exercise the raw decoder.
- Cold Room D: normal 1-3 °C.

Usage:  pip install paho-mqtt
        python simulate.py [--host 127.0.0.1] [--speed 1]
"""
import argparse
import json
import math
import random
import time

import paho.mqtt.client as mqtt


def s05t_raw(temp_c: float) -> str:
    """Raw advertising bytes in the MOKO 0xEA01 (S05T) format."""
    t = int(round(temp_c * 10)) & 0xFFFF
    payload = bytes([0x01, 0xEA, 0x40, 0x00]) + t.to_bytes(2, "big") + b"\xff\xff" + (2950).to_bytes(2, "big") + b"\x00\x00\x03"
    return (bytes([0x02, 0x01, 0x06, len(payload) + 1, 0x16]) + payload).hex().upper()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--topic", default="/galore_systems/demo")
    ap.add_argument("--speed", type=float, default=1.0, help="2 = scenario runs twice as fast")
    args = ap.parse_args()

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="coldchain-simulator")
    c.connect(args.host, args.port)
    c.loop_start()
    print(f"Publishing to {args.host}:{args.port} {args.topic}  (Ctrl+C to stop)")

    start = time.time()
    b_temp = 5.0
    while True:
        t = (time.time() - start) * args.speed
        # Fridge A: door opening spike for 40 s every 120 s
        door = (t % 120) < 40
        a_temp = 4.8 + random.gauss(0, .15) + (4.5 * math.sin(math.pi * (t % 120) / 40) if door else 0)
        # Fridge B: failure between 90 s and 420 s
        target = 12.5 if 90 <= t < 420 else 5.0
        b_temp += (target - b_temp) * 0.02 + random.gauss(0, .05)
        f_temp = -19.2 + random.gauss(0, .3)
        d_temp = 2.0 + random.gauss(0, .2)

        packets = [
            {"Format": "Gateway", "GatewayMAC": "E438191FD676"},
            {"Format": "BXP-T&H", "BLEMAC": "51A000000001", "RSSI": random.randint(-70, -50),
             "Temperature": round(a_temp, 1), "Humidity": round(45 + random.gauss(0, 1), 1), "BattVoltage": 2980},
            {"Format": "BXP-T&H", "BLEMAC": "51A000000002", "RSSI": random.randint(-70, -50),
             "Temperature": round(b_temp, 1), "Humidity": round(48 + random.gauss(0, 1), 1), "BattVoltage": 2940},
            {"Format": "RawData", "BLEMAC": "51A000000003", "RSSI": random.randint(-80, -60), "RawData": s05t_raw(f_temp)},
            {"Format": "BXP-T&H", "BLEMAC": "51A000000004", "RSSI": random.randint(-75, -55),
             "Temperature": round(d_temp, 1), "Humidity": round(70 + random.gauss(0, 1), 1), "BattVoltage": 2610},
        ]
        c.publish(args.topic, json.dumps(packets))
        if int(t) % 15 == 0:
            print(f"[{t:5.0f}s] A {a_temp:5.1f}  B {b_temp:5.1f}  C {f_temp:6.1f}  D {d_temp:4.1f}" + ("   <- B compressor failed" if 90 <= t < 420 else ""))
        time.sleep(1)


if __name__ == "__main__":
    main()
