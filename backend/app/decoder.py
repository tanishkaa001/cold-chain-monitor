"""Turn one MOKO gateway packet into a temperature reading.

Supported:
- JSON fields "Temperature" / "Humidity" (gateway formats such as BXP-T&H, used by the H4 Pro)
- Raw advertising data with MOKO service data 0xEA01 (S05T logger):
  last 9 bytes = temp x10 (int16) | humidity x10 (uint16, FFFF = none) | battery mV | tag id (3 bytes)
"""
from dataclasses import dataclass


@dataclass
class Reading:
    mac: str
    temp: float
    hum: float | None = None
    battery: float | None = None   # volts
    rssi: int | None = None


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ad_structures(raw: bytes):
    i = 0
    while i < len(raw):
        ln = raw[i]
        if ln == 0 or i + 1 + ln > len(raw):
            break
        yield raw[i + 1], raw[i + 2:i + 1 + ln]
        i += 1 + ln


def decode_raw(raw_hex: str) -> tuple[float | None, float | None, float | None]:
    try:
        raw = bytes.fromhex(raw_hex)
    except ValueError:
        return None, None, None
    for ad_type, data in _ad_structures(raw):
        if ad_type == 0x16 and len(data) >= 2 + 9 and data[0] == 0x01 and data[1] == 0xEA:
            tail = data[-9:]
            t_raw = int.from_bytes(tail[0:2], "big", signed=True)
            h_raw = int.from_bytes(tail[2:4], "big")
            mv = int.from_bytes(tail[4:6], "big")
            if t_raw == -1:  # 0xFFFF: no temperature in this frame
                return None, None, None
            return t_raw / 10, (None if h_raw == 0xFFFF else h_raw / 10), (mv / 1000 if 1000 < mv < 4000 else None)
    return None, None, None


def decode(packet: dict) -> Reading | None:
    mac = packet.get("BLEMAC")
    if not mac:
        return None
    temp, hum = _num(packet.get("Temperature")), _num(packet.get("Humidity"))
    batt = _num(packet.get("BattVoltage"))
    if batt and batt > 100:   # millivolts
        batt = batt / 1000
    if temp is None and packet.get("RawData"):
        temp, hum2, batt2 = decode_raw(str(packet["RawData"]))
        hum = hum if hum is not None else hum2
        batt = batt or batt2
    if temp is None or not (-60 <= temp <= 100):
        return None
    rssi = packet.get("RSSI")
    return Reading(mac=str(mac).upper().replace(":", ""), temp=round(temp, 2),
                   hum=None if hum is None else round(hum, 1), battery=batt,
                   rssi=int(rssi) if isinstance(rssi, (int, float)) else None)
