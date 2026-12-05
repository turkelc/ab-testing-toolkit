"""One-page PDF of a test plan, built with reportlab."""
from __future__ import annotations

import io
from datetime import date

from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Circle, Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor("#1F2937")
MUTED = colors.HexColor("#6B7280")
ACCENT = colors.HexColor("#C0392B")
BLUE = colors.HexColor("#4C78A8")
LIGHT = colors.HexColor("#F3F4F6")
LINE = colors.HexColor("#E5E7EB")


def _styles():
    base = dict(fontName="Helvetica", textColor=INK, alignment=TA_LEFT)
    return {
        "title": ParagraphStyle("title", fontSize=22, leading=26, fontName="Helvetica-Bold", textColor=INK),
        "sub": ParagraphStyle("sub", fontSize=9.5, leading=13, textColor=MUTED, fontName="Helvetica"),
        "h": ParagraphStyle("h", fontSize=12, leading=16, fontName="Helvetica-Bold", textColor=INK, spaceBefore=6),
        "body": ParagraphStyle("body", fontSize=10, leading=14, **base),
        "hyp": ParagraphStyle("hyp", fontSize=11.5, leading=16, fontName="Helvetica-Oblique", textColor=INK),
        "kpi_label": ParagraphStyle("kl", fontSize=8.5, leading=11, textColor=MUTED, fontName="Helvetica"),
        "kpi": ParagraphStyle("k", fontSize=19, leading=23, fontName="Helvetica-Bold", textColor=INK),
        "small": ParagraphStyle("small", fontSize=8, leading=11, textColor=MUTED, fontName="Helvetica"),
    }


def _chart(curve_x: list[float], curve_y: list[int], point: tuple[float, int], width=170 * mm, height=62 * mm):
    d = Drawing(width, height)
    lp = LinePlot()
    lp.x, lp.y = 38, 26
    lp.width, lp.height = width - 60, height - 44
    lp.data = [list(zip(curve_x, curve_y)), [point]]
    lp.lines[0].strokeColor = BLUE
    lp.lines[0].strokeWidth = 2
    lp.lines[1].strokeColor = colors.transparent
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = min(curve_x), max(curve_x)
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = 0, max(curve_y) * 1.05
    for ax in (lp.xValueAxis, lp.yValueAxis):
        ax.labels.fontName, ax.labels.fontSize, ax.labels.fillColor = "Helvetica", 7, MUTED
        ax.strokeColor = LINE
    lp.yValueAxis.labelTextFormat = lambda v: f"{v / 1000:,.0f}k" if v >= 1000 else f"{v:,.0f}"
    lp.xValueAxis.labelTextFormat = lambda v: f"{v:g}%"
    lp.yValueAxis.gridStrokeColor = LINE
    lp.yValueAxis.visibleGrid = True
    d.add(lp)
    # highlight the planned point
    px = lp.x + (point[0] - lp.xValueAxis.valueMin) / (lp.xValueAxis.valueMax - lp.xValueAxis.valueMin) * lp.width
    py = lp.y + point[1] / lp.yValueAxis.valueMax * lp.height
    d.add(Circle(px, py, 4, fillColor=ACCENT, strokeColor=colors.white, strokeWidth=1))
    d.add(String(px + 7, py + 3, f"{point[0]:g}% change: {point[1]:,} users per group", fontName="Helvetica-Bold",
                 fontSize=7.5, fillColor=ACCENT))
    d.add(String(lp.x, height - 10, "Smaller changes need many more users", fontName="Helvetica-Bold", fontSize=9,
                 fillColor=INK))
    d.add(String(lp.x + lp.width / 2, 6, "Smallest change worth detecting", fontName="Helvetica", fontSize=7.5,
                 fillColor=MUTED, textAnchor="middle"))
    return d


def build_plan_pdf(p: dict) -> bytes:
    """p keys: hypothesis, metric_kind, baseline_txt, target_txt, mde_rel, alpha, power, n_arms, split_txt,
    daily, n_per_group, total, days, weeks, curve_x, curve_y, author."""
    st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=14 * mm, title="A/B Test Plan", author=p.get("author", ""))
    w = doc.width
    story = []

    head = Table([[Paragraph("A/B Test Plan", st["title"]),
                   Paragraph(f"Prepared {date.today():%d %B %Y}", st["sub"])]], colWidths=[w * 0.65, w * 0.35])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                              ("LINEBELOW", (0, 0), (-1, 0), 2, ACCENT), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [head, Spacer(1, 10)]

    story.append(Paragraph("Hypothesis", st["h"]))
    hyp = Table([[Paragraph(p["hypothesis"], st["hyp"])]], colWidths=[w])
    hyp.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT),
                             ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [hyp, Spacer(1, 12)]

    kpis = [("Users per group", f"{p['n_per_group']}"), ("Users in total", f"{p['total']:,}"),
            ("Traffic needed", f"{p['days']} days"), ("Run the test for", f"{p['weeks']} week{'s' if p['weeks'] > 1 else ''}")]
    cells = [[Paragraph(lbl, st["kpi_label"]) for lbl, _ in kpis], [Paragraph(val, st["kpi"]) for _, val in kpis]]
    kt = Table(cells, colWidths=[w / 4] * 4)
    kt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("INNERGRID", (0, 0), (-1, -1), 0, colors.white),
                            ("LINEAFTER", (0, 0), (2, -1), 0.6, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                            ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, 1), (-1, 1), 10)]))
    story += [kt, Spacer(1, 8)]
    story.append(Paragraph(
        f"To detect a move from <b>{p['target_txt']}</b>, the test needs <b>{p['days']} days</b> of traffic at "
        f"{p['daily']:,} users per day. Run it for <b>{p['weeks'] * 7} days ({p['weeks']} full week"
        f"{'s' if p['weeks'] > 1 else ''})</b> so every weekday is equally represented, and read the result once, at "
        "the end.", st["body"]))
    story.append(Spacer(1, 12))

    story.append(Paragraph("Inputs", st["h"]))
    rows = [["Metric type", p["metric_kind"]], ["Today's value", p["baseline_txt"]],
            ["Smallest change worth detecting", f"{p['mde_rel']:g}% of today's value"],
            ["Significance level (alpha)", f"{p['alpha']:g}"], ["Power", f"{p['power']:.0%}"],
            ["Variants tested against control", str(p["n_arms"])], ["Traffic split", p["split_txt"]],
            ["Users entering the test per day", f"{p['daily']:,}"]]
    it = Table(rows, colWidths=[w * 0.5, w * 0.5])
    it.setStyle(TableStyle([("FONTNAME", (0, 0), (0, -1), "Helvetica"), ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
                            ("FONTSIZE", (0, 0), (-1, -1), 9.5), ("TEXTCOLOR", (0, 0), (0, -1), MUTED),
                            ("TEXTCOLOR", (1, 0), (1, -1), INK), ("LINEBELOW", (0, 0), (-1, -2), 0.5, LINE),
                            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [it, Spacer(1, 14)]

    story.append(_chart(p["curve_x"], p["curve_y"], (p["mde_rel"], int(p["n_c"]))))
    story.append(Spacer(1, 10))
    story.append(Paragraph(
        "Sample size per group uses the normal approximation for a two-sided test: "
        "n = (z<sub>1-α/2</sub> + z<sub>power</sub>)<super>2</super> × variance / effect<super>2</super>. With several variants, each one is "
        "compared with control separately. Decide the metric and the duration before the test starts; stopping "
        "as soon as the result looks significant inflates false winners.", st["small"]))
    story.append(Spacer(1, 6))
    story.append(Paragraph(f"Generated with the A/B Testing Toolkit by {p.get('author', '')}", st["small"]))
    doc.build(story)
    return buf.getvalue()
