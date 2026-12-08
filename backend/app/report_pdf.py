"""Temperature compliance report (PDF) for one sensor and period."""
import io
from datetime import datetime, timedelta

from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Line, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import analytics, config

BRAND = colors.HexColor("#0e7490")
RED = colors.HexColor("#dc2626")
GREEN = colors.HexColor("#16a34a")
GREY = colors.HexColor("#64748b")
LIGHT = colors.HexColor("#f1f5f9")


def _f(v, unit=" °C", nd=1):
    return "—" if v is None else f"{v:.{nd}f}{unit}"


def _chart(sensor: dict, rows: list[dict], width: float) -> Drawing:
    h = 70 * mm
    d = Drawing(width, h)
    pts = analytics.downsample(rows, 500)
    if len(pts) < 2:
        d.add(String(width / 2, h / 2, "Not enough readings for a chart", textAnchor="middle", fillColor=GREY))
        return d
    t0 = datetime.strptime(pts[0]["ts"], "%Y-%m-%d %H:%M:%S")
    data = [((datetime.strptime(p["ts"], "%Y-%m-%d %H:%M:%S") - t0).total_seconds() / 3600, p["temp"]) for p in pts]
    lo, hi = sensor["min_temp"], sensor["max_temp"]
    temps = [p["temp"] for p in pts]
    ymin = min(min(temps), lo) - 1.5
    ymax = max(max(temps), hi) + 1.5
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 14 * mm, 10 * mm, width - 20 * mm, h - 16 * mm
    lp.data = [data]
    lp.lines[0].strokeColor = BRAND
    lp.lines[0].strokeWidth = 1.2
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = 0, max(data[-1][0], 0.01)
    lp.xValueAxis.labelTextFormat = lambda x: (t0 + timedelta(hours=x)).strftime("%d %b %H:%M")
    lp.xValueAxis.labels.fontSize = 6.5
    lp.xValueAxis.valueSteps = [data[-1][0] * i / 5 for i in range(6)]
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = ymin, ymax
    lp.yValueAxis.labels.fontSize = 7
    lp.yValueAxis.labelTextFormat = "%.0f°"
    lp.yValueAxis.gridStrokeColor = colors.HexColor("#e2e8f0")
    lp.yValueAxis.visibleGrid = True
    d.add(lp)

    def yline(v, label):
        y = lp.y + (v - ymin) / (ymax - ymin) * lp.height
        d.add(Line(lp.x, y, lp.x + lp.width, y, strokeColor=RED, strokeDashArray=[3, 2], strokeWidth=0.8))
        d.add(String(lp.x + lp.width - 2, y + 2, label, fontSize=6.5, fillColor=RED, textAnchor="end"))

    yline(hi, f"max {hi:.1f} °C")
    yline(lo, f"min {lo:.1f} °C")
    return d


def build(sensor: dict, start: datetime, end: datetime) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"Compliance report - {sensor['name']}")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], alignment=0, fontSize=19, textColor=colors.HexColor("#0f172a"), spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12.5, textColor=BRAND, spaceBefore=10, spaceAfter=6)
    small = ParagraphStyle("s", parent=ss["Normal"], fontSize=8.5, textColor=GREY)
    body = ParagraphStyle("b", parent=ss["Normal"], fontSize=9.5, leading=13)

    stats = analytics.summary(sensor, start, end)
    rows = analytics.readings(sensor["mac"], start, end)
    exc = analytics.excursions(sensor["mac"], start, end)
    days = analytics.daily(sensor, start, end)
    end_shown = end - timedelta(seconds=1)

    story = [
        Paragraph("Temperature Compliance Report", h1),
        Paragraph(f"{config.ORG_NAME} · generated {datetime.now():%d %b %Y %H:%M}", small),
        Spacer(1, 8),
    ]

    info = [
        ["Storage unit", sensor["name"], "Period", f"{start:%d %b %Y %H:%M} – {end_shown:%d %b %Y %H:%M}"],
        ["Location", sensor["location"] or "—", "Required range", f"{sensor['min_temp']:.1f} to {sensor['max_temp']:.1f} °C"],
        ["Sensor ID", sensor["mac"], "Alarm delay", f"{sensor['alarm_delay_s'] // 60} min {sensor['alarm_delay_s'] % 60} s"],
    ]
    t = Table(info, colWidths=[28 * mm, 55 * mm, 30 * mm, 65 * mm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (0, -1), GREY),
                           ("TEXTCOLOR", (2, 0), (2, -1), GREY), ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
                           ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [t, Spacer(1, 8)]

    verdict = "COMPLIANT" if stats["compliant"] else ("NO DATA" if not stats["count"] else "EXCURSIONS RECORDED")
    vcol = GREEN if stats["compliant"] else RED
    vt = Table([[Paragraph(f"<font color='white'><b>Result: {verdict}</b></font>", ParagraphStyle("v", fontSize=12)),
                 Paragraph(f"<font color='white'>{stats['excursions']} excursion(s), "
                           f"{stats['excursion_minutes']} min out of range in total</font>", ParagraphStyle("v2", fontSize=9.5))]],
               colWidths=[84 * mm, 94 * mm])
    vt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), vcol), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                            ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
    story += [vt]

    story.append(Paragraph("Summary", h2))
    summ = [["Readings", "Minimum", "Maximum", "Average", "MKT*", "Time in range", "Data coverage"],
            [str(stats["count"]), _f(stats["min"]), _f(stats["max"]), _f(stats["avg"]), _f(stats["mkt"]),
             _f(stats["in_range_pct"], " %"), _f(stats["completeness_pct"], " %", 0)]]
    st = Table(summ, colWidths=[178 * mm / 7] * 7)
    st.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("FONTSIZE", (0, 0), (-1, 0), 8),
                            ("TEXTCOLOR", (0, 0), (-1, 0), GREY), ("FONTSIZE", (0, 1), (-1, 1), 11),
                            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0"))]))
    story += [st, Paragraph("*Mean Kinetic Temperature, activation energy 83.144 kJ/mol (dH/R = 10,000 K), as in USP &lt;1079&gt;.", small)]

    story.append(Paragraph("Temperature over the period", h2))
    story.append(_chart(sensor, rows, 178 * mm))

    story.append(Paragraph("Excursions", h2))
    if exc:
        data = [["#", "Type", "Start", "End", "Duration", "Peak", "Acknowledged by / action"]]
        for i, e in enumerate(exc, 1):
            ack = (e.get("ack_by") or "Not acknowledged") + (f": {e['ack_note']}" if e.get("ack_note") else "")
            data.append([str(i), e["kind"], e["start_ts"][5:16], (e["end_ts"] or "ongoing")[5:16],
                         f"{e['minutes']} min", _f(e["peak"]), Paragraph(ack, ParagraphStyle("a", fontSize=8))])
        et = Table(data, colWidths=[8 * mm, 14 * mm, 26 * mm, 26 * mm, 20 * mm, 18 * mm, 66 * mm], repeatRows=1)
        et.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                                ("TEXTCOLOR", (1, 1), (1, -1), RED), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0"))]))
        story.append(et)
    else:
        story.append(Paragraph("No temperature excursions in this period.", body))

    if days:
        story.append(Paragraph("Daily summary", h2))
        data = [["Date", "Min", "Max", "Average", "In range"]] + [
            [d["date"], _f(d["min"]), _f(d["max"]), _f(d["avg"]), _f(d["in_range_pct"], " %")] for d in days]
        dt = Table(data, colWidths=[40 * mm, 34 * mm, 34 * mm, 34 * mm, 36 * mm], repeatRows=1)
        style = [("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                 ("ALIGN", (1, 0), (-1, -1), "CENTER"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0"))]
        for i, d in enumerate(days, 1):
            if d["in_range_pct"] < 100:
                style.append(("TEXTCOLOR", (4, i), (4, i), RED))
        dt.setStyle(TableStyle(style))
        story.append(dt)

    sign = Table([["Reviewed by (name)", "Signature", "Date"], ["\n\n", "", ""]], colWidths=[70 * mm, 60 * mm, 48 * mm])
    sign.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, 0), 8.5), ("TEXTCOLOR", (0, 0), (-1, 0), GREY),
                              ("LINEBELOW", (0, 1), (-1, 1), 0.6, colors.black)]))
    story += [Spacer(1, 14), KeepTogether([Paragraph("Review and sign-off", h2), sign])]

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(GREY)
        canvas.drawString(16 * mm, 9 * mm, f"{config.ORG_NAME} · {sensor['name']} · cold-chain monitoring record")
        canvas.drawRightString(A4[0] - 16 * mm, 9 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
