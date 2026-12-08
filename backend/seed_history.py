"""Adds 14 days of readings (every 5 min) with a few realistic excursions, for demo reports.

Usage:  python seed_history.py [--reset]
"""
import math
import random
import sys
from datetime import datetime, timedelta

from app import db

random.seed(11)
PROFILE = {  # mac: (normal temp, noise)
    "51A000000001": (4.8, 0.4),
    "51A000000002": (5.2, 0.5),
    "51A000000003": (-19.5, 0.8),
    "51A000000004": (2.2, 0.4),
}
EVENTS = {  # mac: list of (days ago, start hour, duration min, peak)
    "51A000000002": [(9, 14, 75, 11.8), (3, 2, 40, 9.4)],
    "51A000000003": [(6, 11, 95, -11.2)],
    "51A000000004": [(1, 22, 25, -1.4)],
}


def main():
    db.init_db()
    now = datetime.now().replace(second=0, microsecond=0)
    start = now - timedelta(days=14)
    with db.session() as c:
        if "--reset" in sys.argv:
            for t in ("readings", "excursions", "alerts"):
                c.execute(f"DELETE FROM {t}")
        sensors = {r["mac"]: dict(r) for r in c.execute("SELECT * FROM sensors")}
        n = 0
        for mac, (base, noise) in PROFILE.items():
            s = sensors[mac]
            evs = [(now.replace(hour=h, minute=0) - timedelta(days=d), dur, peak) for d, h, dur, peak in EVENTS.get(mac, [])]
            t = start
            rows = []
            while t < now:
                temp = base + random.gauss(0, noise) + 0.3 * math.sin(t.hour / 24 * 2 * math.pi)
                for ev_start, dur, peak in evs:
                    m = (t - ev_start).total_seconds() / 60
                    if 0 <= m <= dur:
                        temp = base + (peak - base) * math.sin(math.pi * m / dur)
                rows.append((mac, db.ts(t), round(temp, 2), round(random.uniform(40, 60), 1), 2.95, random.randint(-75, -50)))
                t += timedelta(minutes=5)
            c.executemany("INSERT INTO readings (mac, ts, temp, hum, battery, rssi) VALUES (?, ?, ?, ?, ?, ?)", rows)
            n += len(rows)
            for ev_start, dur, peak in evs:
                kind = "HIGH" if peak > s["max_temp"] else "LOW"
                limit = s["max_temp"] if kind == "HIGH" else s["min_temp"]
                frac = math.asin(min(1, (limit - base) / (peak - base))) / math.pi
                a = ev_start + timedelta(minutes=dur * frac)
                b = ev_start + timedelta(minutes=dur * (1 - frac))
                cur = c.execute("INSERT INTO excursions (mac, kind, start_ts, end_ts, peak, limit_val) VALUES (?, ?, ?, ?, ?, ?)",
                                (mac, kind, db.ts(a), db.ts(b), peak, limit))
                word = "above" if kind == "HIGH" else "below"
                c.execute("INSERT INTO alerts (mac, ts, kind, message, value, excursion_id, sent_via, ack_by, ack_note, ack_ts)"
                          " VALUES (?, ?, ?, ?, ?, ?, 'email,telegram', ?, ?, ?)",
                          (mac, db.ts(a + timedelta(seconds=s["alarm_delay_s"])), kind,
                           f"{s['name']} is {limit + (0.5 if kind == 'HIGH' else -0.5):.1f} °C, {word} the {limit:.1f} °C limit",
                           peak, cur.lastrowid, "Priya (Pharmacist)",
                           "Door left ajar during restock; closed and stock checked." if kind == "HIGH" else "Thermostat reset by maintenance.",
                           db.ts(b)))
                c.execute("INSERT INTO alerts (mac, ts, kind, message, value, excursion_id, sent_via) VALUES (?, ?, 'RECOVERED', ?, ?, ?, 'email,telegram')",
                          (mac, db.ts(b), f"{s['name']} back in range after {int((b - a).total_seconds() // 60)} min (peak {peak:.1f} °C)",
                           limit, cur.lastrowid))
    print(f"Added {n} readings for {len(PROFILE)} sensors.")


if __name__ == "__main__":
    main()
