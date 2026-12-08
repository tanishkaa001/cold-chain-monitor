# ColdTrack — Cold-Chain Temperature Monitoring

Bluetooth temperature sensors sit inside fridges, freezers and cold rooms (pharma, vaccines, food). ColdTrack watches every unit around the clock, **alerts staff by email, Telegram or SMS** when a temperature leaves its safe range, records who responded, and produces a **signed-off compliance PDF**. Pharma and food businesses need that PDF for audits.

```
 BLE temp sensors ──► MKGW1-BW Pro gateway ──MQTT──► Mosquitto ──► FastAPI backend ──► SQLite
 (H4 Pro, S05T …)                                                     │
                                                                      ├─► Alert engine ──► Email · Telegram · SMS
                                                                      ├─► Web dashboard (live cards, graphs, alerts)
                                                                      └─► Compliance PDF (MKT, excursions, sign-off)
```

## What makes it "real-world"

| Feature | Why it matters |
|---|---|
| **Alarm delay per sensor** | A fridge door opened for a minute is not an emergency. Only readings out of range for longer than the delay (e.g. 2 min) raise an alarm. |
| **Excursion tracking** | Every out-of-range period is stored with start, end, duration and peak temperature. |
| **Hysteresis** | The unit must come 0.3 °C back inside the range to recover, so a reading sitting on the limit doesn't send dozens of alerts. |
| **Acknowledgement** | Staff record their name and the action they took. Both appear in the report. |
| **Offline detection** | No data for 10 min raises an alert, because a dead sensor is a compliance risk too. |
| **Mean Kinetic Temperature (MKT)** | The pharma-standard single figure for heat exposure (USP ⟨1079⟩, ΔH/R = 10,000 K). |
| **Data coverage %** | Auditors check for gaps in the record. |
| **PDF report** | Verdict, summary, graph with limits, excursion log, daily table and a sign-off box. |

## Project structure
```
cold-chain-monitor/
├── backend/
│   ├── app/
│   │   ├── main.py        # FastAPI routes
│   │   ├── monitor.py     # live state + excursion / alert engine
│   │   ├── decoder.py     # gateway JSON + raw BLE (S05T 0xEA01) → temperature
│   │   ├── mqtt_ingest.py # MQTT listener
│   │   ├── notifier.py    # email (SMTP), Telegram, SMS (Twilio)
│   │   ├── analytics.py   # MKT, stats, excursions, downsampling
│   │   ├── report_pdf.py  # compliance PDF (ReportLab)
│   │   ├── db.py          # SQLite schema + demo sensors
│   │   └── config.py
│   ├── static/index.html  # dashboard (no build step)
│   ├── seed_history.py    # 14 days of sample data with excursions
│   ├── requirements.txt
│   └── .env.example
└── simulator/simulate.py  # fake gateway with a "compressor failure" scenario
```

## Run it
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate                 # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                 # then add your alert channels (optional)
python seed_history.py                 # optional: 2 weeks of history for reports
uvicorn app.main:app --host 0.0.0.0 --port 8100
```
- **Dashboard:** http://localhost:8100
- **API docs:** http://localhost:8100/docs

**Live data:**
- **Real sensors:** your H4 Pro and S05T are pre-added with a demo range of 18–30 °C. Hold one in your hand or near something warm to trigger an alarm after 60 s.
- **Simulator** (Mosquitto must be running):
  ```bash
  pip install paho-mqtt
  python simulator/simulate.py           # Fridge B "fails" at 1:30 and is repaired at 7:00
  ```

## Alert channels (`backend/.env`)
| Channel | Settings | How to get them |
|---|---|---|
| Email | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_EMAIL_TO` | Gmail: `smtp.gmail.com`, `587`, and a Google **App Password** |
| Telegram push | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Create a bot with @BotFather, send it a message, then get your chat id from @userinfobot |
| SMS | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM`, `ALERT_SMS_TO` | Twilio account (trial works for verified numbers) |

Channels switch on automatically when their settings are filled in. Use **Send test alert** on the dashboard to check them. Alerts are sent in the background, so a slow mail server never delays monitoring.

## API
| Method | Path | What |
|---|---|---|
| GET | `/api/sensors` | All sensors with live temperature and status (OK / WARNING / HIGH / LOW / OFFLINE) |
| POST / PUT / DELETE | `/api/sensors[/{mac}]` | Add, edit (range, alarm delay) or remove a sensor |
| GET | `/api/sensors/{mac}/readings?hours=24` | History for graphs, plus stats |
| GET | `/api/alerts?unacked=true` | Alert log |
| POST | `/api/alerts/{id}/ack` | Acknowledge with name and action |
| GET | `/api/excursions?mac=&start=&end=` | Excursion log |
| GET | `/api/reports/compliance.pdf?mac=&start=&end=` | Compliance PDF |
| GET / POST | `/api/notifications`, `/api/notifications/test` | Channel status and test message |

## Tech stack
Python, FastAPI, SQLite, paho-mqtt, ReportLab, httpx, Chart.js, Mosquitto, MOKO BLE sensors and gateway.

## Ideas for next versions
- Login with roles (viewer, pharmacist, admin) and an audit trail of setting changes
- Escalation: if nobody acknowledges within 15 min, alert the manager
- Monthly scheduled reports emailed automatically
- Humidity limits, and door sensors next to each fridge
