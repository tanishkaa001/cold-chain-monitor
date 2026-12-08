"""Statistics used by the dashboard and the compliance report."""
import math
from datetime import datetime, timedelta

from . import config, db

GAP_MINUTES = 15  # a silence longer than this counts as missing data
DELTA_H_OVER_R = 10000.0  # K  (ΔH = 83.144 kJ/mol, the ICH / USP default for Mean Kinetic Temperature)


def mean_kinetic_temperature(temps_c: list[float]) -> float | None:
    """MKT: a single temperature that has the same effect on product stability as the real,
    fluctuating temperatures. Required in pharma cold-chain reports (USP <1079>)."""
    if not temps_c:
        return None
    s = sum(math.exp(-DELTA_H_OVER_R / (t + 273.15)) for t in temps_c) / len(temps_c)
    return DELTA_H_OVER_R / (-math.log(s)) - 273.15


def readings(mac: str, start: datetime, end: datetime) -> list[dict]:
    with db.session() as c:
        return [dict(r) for r in c.execute(
            "SELECT ts, temp, hum FROM readings WHERE mac = ? AND ts >= ? AND ts < ? ORDER BY ts",
            (mac, db.ts(start), db.ts(end)))]


def excursions(mac: str, start: datetime, end: datetime) -> list[dict]:
    with db.session() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT e.*, a.ack_by, a.ack_note FROM excursions e "
            "LEFT JOIN alerts a ON a.excursion_id = e.id AND a.kind IN ('HIGH','LOW') "
            "WHERE e.mac = ? AND e.start_ts < ? AND (e.end_ts IS NULL OR e.end_ts >= ?) ORDER BY e.start_ts",
            (mac, db.ts(end), db.ts(start)))]
    for r in rows:
        stop = db.parse(r["end_ts"]) if r["end_ts"] else min(datetime.now(), end)
        r["minutes"] = max(0, int((stop - db.parse(r["start_ts"])).total_seconds() // 60))
    return rows


def summary(sensor: dict, start: datetime, end: datetime) -> dict:
    rows = readings(sensor["mac"], start, end)
    temps = [r["temp"] for r in rows]
    lo, hi = sensor["min_temp"], sensor["max_temp"]
    inside = sum(1 for t in temps if lo <= t <= hi)
    exc = excursions(sensor["mac"], start, end)
    # Data coverage: share of the period not inside a gap longer than GAP_MINUTES.
    stop = min(end, datetime.now())
    span = max(1.0, (stop - start).total_seconds())
    gap_limit = max(GAP_MINUTES * 60, 3 * config.READING_INTERVAL_SECONDS)
    times = [start] + [db.parse(r["ts"]) for r in rows] + [stop]
    missing = sum(max(0.0, (b - a).total_seconds()) for a, b in zip(times, times[1:]) if (b - a).total_seconds() > gap_limit)
    mkt = mean_kinetic_temperature(temps)
    return {
        "count": len(temps),
        "min": min(temps) if temps else None,
        "max": max(temps) if temps else None,
        "avg": sum(temps) / len(temps) if temps else None,
        "mkt": mkt,
        "in_range_pct": 100 * inside / len(temps) if temps else None,
        "excursions": len(exc),
        "excursion_minutes": sum(e["minutes"] for e in exc),
        "completeness_pct": max(0.0, 100 * (1 - missing / span)),
        "compliant": bool(temps) and not exc and (mkt is None or lo <= mkt <= hi),
    }


def daily(sensor: dict, start: datetime, end: datetime) -> list[dict]:
    rows = readings(sensor["mac"], start, end)
    by_day: dict[str, list[float]] = {}
    for r in rows:
        by_day.setdefault(r["ts"][:10], []).append(r["temp"])
    lo, hi = sensor["min_temp"], sensor["max_temp"]
    return [{"date": d, "min": min(v), "max": max(v), "avg": sum(v) / len(v),
             "in_range_pct": 100 * sum(1 for t in v if lo <= t <= hi) / len(v)} for d, v in sorted(by_day.items())]


def downsample(rows: list[dict], max_points: int = 600) -> list[dict]:
    """Thin out readings for charts but keep each bucket's lowest and highest point,
    so short excursions never disappear from the graph."""
    if len(rows) <= max_points:
        return rows
    buckets = max(1, max_points // 2)
    size = len(rows) / buckets
    out: list[dict] = []
    for i in range(buckets):
        chunk = rows[int(i * size):int((i + 1) * size)]
        if not chunk:
            continue
        lo = min(chunk, key=lambda r: r["temp"])
        hi = max(chunk, key=lambda r: r["temp"])
        out.extend(sorted({id(lo): lo, id(hi): hi}.values(), key=lambda r: r["ts"]))
    return out


def period(start: str | None, end: str | None, default_days: int = 7) -> tuple[datetime, datetime]:
    e = datetime.fromisoformat(end) + timedelta(days=1) if end else datetime.now()
    s = datetime.fromisoformat(start) if start else e - timedelta(days=default_days)
    return s, e
