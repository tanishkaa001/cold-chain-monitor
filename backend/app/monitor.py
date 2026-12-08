"""Live sensor state and the excursion / alert engine.

For each sensor:
- Out of range for longer than its alarm delay  -> HIGH / LOW alert, an excursion starts.
  (Short spikes, like a fridge door opened for a minute, do not alarm.)
- Back inside the range by 0.3 °C               -> RECOVERED alert with duration and peak.
- No data for OFFLINE_AFTER_SECONDS             -> OFFLINE alert; data again -> ONLINE alert.
"""
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import config, db, notifier
from .decoder import Reading

HYSTERESIS = 0.3


@dataclass
class SensorState:
    temp: float | None = None
    hum: float | None = None
    battery: float | None = None
    rssi: int | None = None
    last_seen: datetime | None = None
    last_saved: datetime | None = None
    out_since: datetime | None = None      # first moment out of range (alarm delay running)
    out_kind: str | None = None
    excursion_id: int | None = None         # open excursion
    excursion_kind: str | None = None
    peak: float | None = None
    offline: bool = False


@dataclass
class Monitor:
    states: dict[str, SensorState] = field(default_factory=dict)
    sensors: dict[str, dict] = field(default_factory=dict)
    lock: threading.RLock = field(default_factory=threading.RLock)
    messages: int = 0
    last_message_at: datetime | None = None

    def reload(self) -> None:
        with db.session() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM sensors WHERE enabled = 1")]
            open_exc = {r["mac"]: dict(r) for r in c.execute("SELECT * FROM excursions WHERE end_ts IS NULL")}
        with self.lock:
            self.sensors = {r["mac"]: r for r in rows}
            for mac in self.sensors:
                st = self.states.setdefault(mac, SensorState())
                if mac in open_exc and st.excursion_id is None:   # resume after restart
                    st.excursion_id = open_exc[mac]["id"]
                    st.excursion_kind = open_exc[mac]["kind"]
                    st.peak = open_exc[mac]["peak"]

    # ───────── alerts ─────────

    def _alert(self, c, mac: str, kind: str, message: str, value: float | None = None,
               excursion_id: int | None = None, when: datetime | None = None) -> int:
        cur = c.execute("INSERT INTO alerts (mac, ts, kind, message, value, excursion_id) VALUES (?, ?, ?, ?, ?, ?)",
                        (mac, db.ts(when), kind, message, value, excursion_id))
        return cur.lastrowid

    def handle(self, r: Reading, when: datetime | None = None) -> None:
        now = when or datetime.now()
        notify: list[tuple[str, str, int]] = []
        with self.lock:
            s = self.sensors.get(r.mac)
            if s is None:
                return
            st = self.states.setdefault(r.mac, SensorState())
            st.temp, st.hum, st.rssi, st.last_seen = r.temp, r.hum, r.rssi, now
            if r.battery:
                st.battery = r.battery
            name, lo, hi = s["name"], s["min_temp"], s["max_temp"]

            with db.session() as c:
                if st.last_saved is None or (now - st.last_saved).total_seconds() >= config.READING_INTERVAL_SECONDS:
                    c.execute("INSERT INTO readings (mac, ts, temp, hum, battery, rssi) VALUES (?, ?, ?, ?, ?, ?)",
                              (r.mac, db.ts(now), r.temp, r.hum, st.battery, r.rssi))
                    st.last_saved = now

                if st.offline:
                    st.offline = False
                    aid = self._alert(c, r.mac, "ONLINE", f"{name} is reporting again ({r.temp:.1f} °C)", r.temp, when=now)
                    notify.append((f"✅ {name} back online", f"{name} ({s['location']}) is sending data again. Now {r.temp:.1f} °C.", aid))

                kind = "HIGH" if r.temp > hi else "LOW" if r.temp < lo else None

                if st.excursion_id is not None:
                    prev = st.peak if st.peak is not None else r.temp
                    st.peak = max(prev, r.temp) if st.excursion_kind == "HIGH" else min(prev, r.temp)
                    back = (r.temp <= hi - HYSTERESIS) if st.excursion_kind == "HIGH" else (r.temp >= lo + HYSTERESIS)
                    if back:
                        row = c.execute("SELECT start_ts FROM excursions WHERE id = ?", (st.excursion_id,)).fetchone()
                        mins = int((now - db.parse(row["start_ts"])).total_seconds() // 60) if row else 0
                        c.execute("UPDATE excursions SET end_ts = ?, peak = ? WHERE id = ?", (db.ts(now), st.peak, st.excursion_id))
                        msg = f"{name} back in range at {r.temp:.1f} °C after {mins} min (peak {st.peak:.1f} °C)"
                        aid = self._alert(c, r.mac, "RECOVERED", msg, r.temp, st.excursion_id, now)
                        notify.append((f"✅ {name} recovered", f"{msg}. Location: {s['location']}.", aid))
                        st.excursion_id = st.excursion_kind = st.peak = None
                        st.out_since = st.out_kind = None
                    else:
                        c.execute("UPDATE excursions SET peak = ? WHERE id = ?", (st.peak, st.excursion_id))
                elif kind:
                    if st.out_kind != kind:
                        st.out_since, st.out_kind = now, kind
                    if (now - st.out_since).total_seconds() >= s["alarm_delay_s"]:
                        limit = hi if kind == "HIGH" else lo
                        cur = c.execute("INSERT INTO excursions (mac, kind, start_ts, peak, limit_val) VALUES (?, ?, ?, ?, ?)",
                                        (r.mac, kind, db.ts(st.out_since), r.temp, limit))
                        st.excursion_id, st.excursion_kind, st.peak = cur.lastrowid, kind, r.temp
                        word = "above" if kind == "HIGH" else "below"
                        msg = f"{name} is {r.temp:.1f} °C, {word} the {limit:.1f} °C limit"
                        aid = self._alert(c, r.mac, kind, msg, r.temp, st.excursion_id, now)
                        icon = "🔥" if kind == "HIGH" else "❄️"
                        notify.append((f"{icon} {kind} TEMPERATURE: {name}",
                                       f"{msg}. Location: {s['location']}. Safe range {lo:.1f} to {hi:.1f} °C. "
                                       f"Out of range since {st.out_since:%H:%M}.", aid))
                else:
                    st.out_since = st.out_kind = None
        for subject, body, aid in notify:
            notifier.send_async(subject, body, aid)

    def sweep(self, now: datetime | None = None) -> None:
        """Raise OFFLINE alerts for sensors that went quiet."""
        now = now or datetime.now()
        limit = timedelta(seconds=config.OFFLINE_AFTER_SECONDS)
        notify = []
        with self.lock, db.session() as c:
            for mac, s in self.sensors.items():
                st = self.states.get(mac)
                if st and st.last_seen and not st.offline and now - st.last_seen > limit:
                    st.offline = True
                    msg = f"{s['name']} has sent no data since {st.last_seen:%H:%M}"
                    aid = self._alert(c, mac, "OFFLINE", msg, when=now)
                    notify.append((f"⚠️ {s['name']} offline", f"{msg}. Check the sensor battery and the gateway. Location: {s['location']}.", aid))
        for subject, body, aid in notify:
            notifier.send_async(subject, body, aid)

    def status_of(self, mac: str) -> str:
        st, s = self.states.get(mac), self.sensors.get(mac)
        if not st or st.last_seen is None:
            return "NO DATA"
        if st.offline:
            return "OFFLINE"
        if st.excursion_kind:
            return st.excursion_kind
        if st.out_kind:
            return "WARNING"
        return "OK"


monitor = Monitor()
