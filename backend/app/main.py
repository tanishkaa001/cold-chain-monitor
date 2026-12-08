"""ColdTrack — cold-chain temperature monitoring backend.

Run:   uvicorn app.main:app --host 0.0.0.0 --port 8100
Open:  http://localhost:8100   (API docs at /docs)
"""
import asyncio
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator

from . import analytics, config, db, mqtt_ingest, notifier, report_pdf
from .monitor import monitor

STATIC = Path(__file__).resolve().parent.parent / "static"


async def _sweeper():
    while True:
        await asyncio.sleep(30)
        await asyncio.to_thread(monitor.sweep)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    monitor.reload()
    if not getattr(app.state, "no_mqtt", False):
        mqtt_ingest.start()
    task = asyncio.create_task(_sweeper())
    yield
    task.cancel()


app = FastAPI(title="ColdTrack - Cold-Chain Monitoring", version="1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class SensorIn(BaseModel):
    mac: str
    name: str = Field(min_length=1, max_length=60)
    location: str = ""
    min_temp: float
    max_temp: float
    alarm_delay_s: int = Field(120, ge=0, le=3600)

    @field_validator("mac")
    @classmethod
    def _mac(cls, v):
        v = db.norm_mac(v)
        if not re.fullmatch(r"[0-9A-F]{12}", v):
            raise ValueError("MAC must be 12 hex characters")
        return v

    @model_validator(mode="after")
    def _range(self):
        if self.min_temp >= self.max_temp:
            raise ValueError("Minimum must be lower than maximum")
        return self


class AckIn(BaseModel):
    by: str = Field(min_length=1, max_length=60)
    note: str = Field("", max_length=300)


def _sensor(mac: str) -> dict:
    with db.session() as c:
        row = c.execute("SELECT * FROM sensors WHERE mac = ?", (db.norm_mac(mac),)).fetchone()
    if not row:
        raise HTTPException(404, "Sensor not found")
    return dict(row)


@app.get("/api/sensors")
def sensors():
    with db.session() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM sensors WHERE enabled = 1 ORDER BY name")]
    now = datetime.now()
    out = []
    for s in rows:
        st = monitor.states.get(s["mac"])
        out.append({**s,
                    "temp": st.temp if st else None, "hum": st.hum if st else None,
                    "battery": st.battery if st else None, "rssi": st.rssi if st else None,
                    "seconds_ago": int((now - st.last_seen).total_seconds()) if st and st.last_seen else None,
                    "status": monitor.status_of(s["mac"]),
                    "out_since": st.out_since.strftime("%H:%M:%S") if st and st.out_since else None})
    return out


@app.post("/api/sensors", status_code=201)
def add_sensor(body: SensorIn):
    try:
        with db.session() as c:
            c.execute("INSERT INTO sensors (mac, name, location, min_temp, max_temp, alarm_delay_s) VALUES (?, ?, ?, ?, ?, ?)",
                      (body.mac, body.name, body.location, body.min_temp, body.max_temp, body.alarm_delay_s))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "A sensor with this MAC already exists")
    monitor.reload()
    return {"ok": True}


@app.put("/api/sensors/{mac}")
def edit_sensor(mac: str, body: SensorIn):
    _sensor(mac)
    with db.session() as c:
        c.execute("UPDATE sensors SET name=?, location=?, min_temp=?, max_temp=?, alarm_delay_s=? WHERE mac=?",
                  (body.name, body.location, body.min_temp, body.max_temp, body.alarm_delay_s, db.norm_mac(mac)))
    monitor.reload()
    return {"ok": True}


@app.delete("/api/sensors/{mac}")
def remove_sensor(mac: str):
    with db.session() as c:
        c.execute("UPDATE sensors SET enabled = 0 WHERE mac = ?", (db.norm_mac(mac),))
    monitor.reload()
    return {"ok": True}


@app.get("/api/sensors/{mac}/readings")
def sensor_readings(mac: str, hours: int = Query(24, ge=1, le=24 * 31)):
    s = _sensor(mac)
    end = datetime.now()
    start = end - timedelta(hours=hours)
    rows = analytics.downsample(analytics.readings(s["mac"], start, end), 800)
    return {"sensor": s, "readings": rows, "stats": analytics.summary(s, start, end)}


@app.get("/api/alerts")
def alerts(limit: int = Query(50, ge=1, le=500), unacked: bool = False):
    q = ("SELECT a.*, s.name, s.location FROM alerts a LEFT JOIN sensors s ON s.mac = a.mac "
         + ("WHERE a.ack_by IS NULL AND a.kind IN ('HIGH','LOW','OFFLINE') " if unacked else "")
         + "ORDER BY a.id DESC LIMIT ?")
    with db.session() as c:
        return [dict(r) for r in c.execute(q, (limit,))]


@app.post("/api/alerts/{alert_id}/ack")
def ack(alert_id: int, body: AckIn):
    with db.session() as c:
        cur = c.execute("UPDATE alerts SET ack_by=?, ack_note=?, ack_ts=? WHERE id=? AND ack_by IS NULL",
                        (body.by, body.note, db.ts(), alert_id))
        if cur.rowcount == 0:
            raise HTTPException(404, "Alert not found or already acknowledged")
    return {"ok": True}


@app.get("/api/excursions")
def excursions(mac: str, start: str | None = None, end: str | None = None):
    s = _sensor(mac)
    a, b = analytics.period(start, end, 30)
    return analytics.excursions(s["mac"], a, b)


@app.get("/api/reports/compliance.pdf")
def compliance_pdf(mac: str, start: str | None = None, end: str | None = None):
    s = _sensor(mac)
    a, b = analytics.period(start, end, 7)
    if (b - a).days > 92:
        raise HTTPException(400, "Choose a period of up to 92 days")
    pdf = report_pdf.build(s, a, b)
    name = f"compliance_{s['name'].replace(' ', '_')}_{a:%Y%m%d}_{(b - timedelta(seconds=1)):%Y%m%d}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/notifications")
def notification_status():
    return notifier.channels()


@app.post("/api/notifications/test")
def notification_test():
    if not any(notifier.channels().values()):
        raise HTTPException(400, "No channel configured. Add email, Telegram or Twilio settings to backend/.env")
    return notifier.send("🧪 ColdTrack test alert", "If you can read this, alerts will reach you.")


@app.get("/api/health")
def health():
    return {"mqtt": mqtt_ingest.status, "messages": monitor.messages,
            "last_message": monitor.last_message_at.strftime("%H:%M:%S") if monitor.last_message_at else None,
            "org": config.ORG_NAME}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
