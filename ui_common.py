"""Shared UI pieces: help texts, formatting and charts."""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import abstats as s

COLORS = {"control": "#4C78A8", "treatment": "#F58518"}
HELP = {
    "metric_type": "Rate: a yes/no outcome per user (converted, retained). Average: a number per user "
                   "(revenue, sessions).",
    "alpha": "Significance level: the false positive rate you accept. With 0.05, if the change truly does "
             "nothing, you will still call it significant about 5% of the time. Lower alpha = stricter, "
             "needs more users.",
    "power": "Power: the chance of detecting the effect if it really exists at the size you entered. With 0.8, "
             "a real effect of that size is missed about 20% of the time. Higher power needs more users.",
    "split": "Share of users in control vs treatment. 50 / 50 needs the fewest users in total. Uneven splits "
             "(e.g. 80 / 20) limit exposure to a risky change but need a bigger total sample.",
    "baseline_rate": "Current value of the metric in control, e.g. today's D7 retention or conversion rate.",
    "baseline_mean": "Current average of the metric in control, e.g. today's revenue per user.",
    "sd": "Standard deviation of the metric per user. Take it from historical data; for skewed metrics like "
          "revenue it is often several times the mean.",
    "mde": "Minimum detectable effect, relative to the baseline. 5% on a 19% rate means detecting a move to "
           "19.95%. Smaller effects need many more users (halving the MDE roughly quadruples the sample).",
    "daily": "Users entering the experiment per day, both groups together. Used to estimate the test length.",
    "srm": "Sample ratio mismatch: checks whether the groups were split as planned. A very small p-value "
           "(< 0.001) usually means a bug in assignment or logging, and results should not be trusted.",
    "primary": "The one metric the decision is based on. Choose it before looking at results.",
    "guardrail": "Metrics that must not get significantly worse, even if the primary metric improves.",
    "bootstrap": "Number of resamples used to build confidence intervals for averages. More = more stable, slower.",
    "winsor": "Caps extreme values at this percentile (of non-zero values) before comparing averages, so a few "
              "whales or bots do not dominate the result.",
    "lower_better": "Metrics where a decrease is good news, such as churn, cost or load time.",
    "planned_share": "The split you intended when launching the test. Used by the SRM check.",
}

VERDICT_BOX = {"green": st.success, "red": st.error, "orange": st.warning, "gray": st.info}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_csv(raw: bytes) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(raw))


def fmt_value(r: s.MetricResult, v: float) -> str:
    return f"{v:.2%}" if r.kind == "binary" else f"{v:,.3f}"


def fmt_diff(r: s.MetricResult, v: float) -> str:
    return f"{v * 100:+.2f} pp" if r.kind == "binary" else f"{v:+,.3f}"


def results_table(results: list[s.MetricResult]) -> pd.DataFrame:
    rows = []
    for r in results:
        rows.append({
            "Metric": r.metric,
            "Type": r.kind,
            "Control": fmt_value(r, r.control_value),
            "Treatment": fmt_value(r, r.treatment_value),
            "Abs. diff": fmt_diff(r, r.abs_diff),
            "CI (abs.)": f"[{fmt_diff(r, r.abs_ci_low)}, {fmt_diff(r, r.abs_ci_high)}]",
            "Rel. diff": f"{r.rel_diff:+.2%}" if np.isfinite(r.rel_diff) else "n/a",
            "p-value": f"{r.p_value:.4g}",
            "Adj. p (Holm)": f"{r.p_value_adjusted:.4g}",
            "Mann-Whitney p": f"{r.p_value_secondary:.4g}" if r.p_value_secondary is not None else "",
            "Significant": "Yes" if r.significant else "No",
            "MDE (80% power)": fmt_diff(r, r.mde_abs).lstrip("+") if r.mde_abs else "",
        })
    return pd.DataFrame(rows)


def _bar(low: float, high: float, lo_axis: float, hi_axis: float, width: int = 140) -> str:
    """Confidence interval on an axis centred at zero: grey track, zero line in the middle,
    the interval drawn red below zero and green above, with end caps marking its borders."""
    span = (hi_axis - lo_axis) or 1.0
    pos = lambda v: max(0.0, min(width, (v - lo_axis) / span * width))
    parts = [f'<div style="position:absolute;left:0;width:{width}px;top:9px;height:2px;background:#E5E7EB"></div>']
    if low < 0:
        a, b = pos(low), pos(min(0.0, high))
        parts.append(f'<div style="position:absolute;left:{a:.1f}px;width:{max(b - a, 1):.1f}px;top:4px;height:12px;'
                     f'background:#D24B3E"></div>')
    if high > 0:
        a, b = pos(max(0.0, low)), pos(high)
        parts.append(f'<div style="position:absolute;left:{a:.1f}px;width:{max(b - a, 1):.1f}px;top:4px;height:12px;'
                     f'background:#3C8D4F"></div>')
    for v in (low, high):  # end caps = the interval's borders
        parts.append(f'<div style="position:absolute;left:{pos(v) - 1:.1f}px;top:1px;width:2px;height:18px;'
                     f'background:#374151"></div>')
    parts.append(f'<div style="position:absolute;left:{pos(0):.1f}px;top:-2px;width:1px;height:24px;'
                 f'background:#6B7280"></div>')
    return f'<div style="position:relative;width:{width}px;height:20px">{"".join(parts)}</div>'


def _fmt_val(v: float, is_rate: bool) -> str:
    if is_rate:
        return f"{v:.2%}"
    return f"{v:,.2f}" if abs(v) >= 100 else f"{v:,.4g}"


def detectable_change(r: s.MetricResult) -> float:
    """Smallest relative change the test could reliably detect (80% power), e.g. 0.08 = 8%."""
    return r.mde_abs / abs(r.control_value) if r.mde_abs and r.control_value else float("nan")


def power_note(metric: str, rows: list) -> str:
    """Plain-language reading of power for one metric. rows: list of (label, n, MetricResult)."""
    d = max(detectable_change(r) for _, _, r in rows)
    lines = [f"**Was the test big enough for {metric}?** With these group sizes it could reliably detect a change "
             f"of about **{d:.0%}** or more."]
    for label, _, r in rows:
        lo, hi = r.rel_ci_low, r.rel_ci_high
        if not r.significant:
            lines.append(f"- {label}: not significant, but a change smaller than about {detectable_change(r):.0%} "
                         "cannot be ruled out. 'No difference found' is not the same as 'no difference'.")
        elif (hi - lo) > abs(r.rel_diff):
            lines.append(f"- {label}: the effect is real, but its size is uncertain: anywhere from {lo:+.0%} to "
                         f"{hi:+.0%}. Treat the {r.rel_diff:+.0%} estimate as rough; it is likely overstated.")
        else:
            lines.append(f"- {label}: the effect is real and measured precisely ({lo:+.0%} to {hi:+.0%}).")
    return "\n".join(lines)


def variant_table(control: str, n_control: int, rows: list, higher_is_better: bool = True,
                  n_label: str = "Users") -> str:
    """HTML results table for one metric: control first, then one row per treatment.

    rows: list of (label, n_treatment, MetricResult) tuples.
    """
    if not rows:
        return ""
    first = rows[0][2]
    is_rate = first.kind == "binary"
    unit = "rate" if is_rate else "average"
    finite = [abs(x) for _, _, r in rows for x in (r.rel_ci_low * 100, r.rel_ci_high * 100) if np.isfinite(x)]
    half = (max(finite) if finite else 1.0) * 1.1 or 1.0
    lo_axis, hi_axis = -half, half  # zero sits in the middle
    th = 'style="text-align:left;padding:10px 10px;font-weight:500;color:#666;border-bottom:1px solid #ddd;white-space:nowrap"'
    td = 'style="padding:12px 10px;border-bottom:1px solid #eee;vertical-align:middle;white-space:nowrap"'
    html = [f"""<table style="width:100%;border-collapse:collapse;font-size:14px">
  <tr><th {th}>Variant</th><th {th}>{n_label}</th><th {th}>{first.metric} ({unit})</th><th {th}>Diff</th>
      <th {th}>Diff %</th><th {th}>Confidence interval</th>
      <th {th} title="Smallest % change this test could reliably detect (80% power)">Detectable</th><th {th}>Result</th></tr>
  <tr><td {td}><b>{control}</b> (control)</td><td {td}>{n_control:,}</td><td {td}>{_fmt_val(first.control_value, is_rate)}</td>
      <td {td}>–</td><td {td}>–</td><td {td}></td><td {td}></td><td {td}></td></tr>"""]
    for label, n_t, r in rows:
        diff = f"{r.abs_diff * 100:+.2f} pp" if is_rate else f"{r.abs_diff:+,.4g}"
        up = r.rel_diff >= 0
        good = up == higher_is_better
        arrow = f'<span style="color:{"#3C8D4F" if good else "#D24B3E"}">{"▲" if up else "▼"}</span>'
        lo, hi = r.rel_ci_low * 100, r.rel_ci_high * 100
        if np.isfinite(lo) and np.isfinite(hi):
            ci = (f'<div style="display:flex;align-items:center;gap:8px"><span style="min-width:50px;text-align:right;'
                  f'color:#374151">{lo:+.1f}%</span>{_bar(lo, hi, lo_axis, hi_axis)}'
                  f'<span style="min-width:50px;color:#374151">{hi:+.1f}%</span></div>')
        else:
            ci = '<span style="color:#888">n/a (variance missing)</span>'
        d_rel = detectable_change(r)
        detect = f"±{d_rel:.0%}" if np.isfinite(d_rel) else "–"
        sig = ('<span style="color:#3C8D4F;font-weight:600">Significant</span>' if r.significant and good else
               '<span style="color:#D24B3E;font-weight:600">Significant</span>' if r.significant else
               '<span style="color:#888">Not significant</span>')
        html.append(f"""  <tr><td {td}>{label}</td><td {td}>{n_t:,}</td><td {td}>{_fmt_val(r.treatment_value, is_rate)}</td>
      <td {td}>{diff}</td><td {td}>{arrow} {r.rel_diff * 100:+.2f}%</td><td {td}>{ci}</td>
      <td {td}>{detect}</td><td {td}>{sig}</td></tr>""")
    html.append("</table>")
    return "\n".join(html)
