"""A/B Testing Toolkit: plan a test, see a worked case study, analyze your own data.

Run locally:  streamlit run app.py
"""
from __future__ import annotations

from dataclasses import asdict

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import abstats as s
import analysis as A
from plan_pdf import build_plan_pdf
from ui_common import HELP, VERDICT_BOX, load_csv, power_note, results_table, variant_table

st.set_page_config(page_title="A/B Testing Toolkit", layout="wide")

AUTHOR = "Cem Turkel"
LINKEDIN_URL = "https://www.linkedin.com/in/cemturkel/"
GITHUB_URL = "https://github.com/turkelc/ab-testing-toolkit"

PAGES = ["Plan a test", "E-mail case study", "Analyze your own data"]
EMAILS = ["No E-Mail", "Mens E-Mail", "Womens E-Mail"]
OUTCOMES = {"visit": "Visited the site", "conversion": "Bought something", "spend": "Dollars spent"}
VALUE_LABELS = {"newbie": {"0": "Existing customer", "1": "New customer"}}

HELP.update({
    "id_col": "Column that identifies a user. Used to find users who appear more than once.",
    "dupes": "Users who appear more than once may have seen both versions. Removing them is the safe default.",
    "exposure": "A column that records what the user actually saw (e.g. landing_page). Rows where it does not "
                "match the assigned group are flagged.",
    "mismatch": "Rows where the user saw another group's version. Their outcome cannot be attributed to "
                "either version, so they are usually removed.",
    "variants": "How many new versions are tested against control. Each one needs as many users as control.",
})


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_hillstrom() -> pd.DataFrame:
    return pd.read_csv(A.HILLSTROM)


@st.cache_data(show_spinner="Analyzing...")
def run_analysis(df: pd.DataFrame, cfg_dict: dict) -> A.Analysis:
    return A.run(df, A.Config(**cfg_dict))


@st.cache_data(show_spinner="Simulating...")
def peeking_curve(base: float, n_per_group: int, alpha: float, max_looks: int = 30, sims: int = 2000) -> list[float]:
    """False winner rate when checking k times (k = 1..max_looks) and stopping at the first significant look."""
    n = max(n_per_group, max_looks)
    return [s.simulate_peeking(base, n, k, sims, alpha, seed=7)["fp_rate_with_peeking"] if k > 1
            else s.simulate_peeking(base, n, 2, sims, alpha, seed=7)["fp_rate_single_look"]
            for k in range(1, max_looks + 1)]


def plan_numbers(kind: str, alpha: float, power: float, share: int, baseline: float, mde_rel: float,
                 sd: float | None = None) -> tuple[int, int, float]:
    ratio = (100 - share) / share
    mde_abs = baseline * mde_rel
    if kind == "rate":
        n_c, n_t = s.sample_size_binary(baseline, mde_abs, alpha, power, ratio)
    else:
        n_c, n_t = s.sample_size_continuous(sd, mde_abs, alpha, power, ratio)
    return n_c, n_t, mde_abs


def formula_expander(kind, alpha, power, share, baseline, mde_abs, sd, n_c):
    with st.expander("How is this calculated?"):
        z_a, z_b = s.stats.norm.ppf(1 - alpha / 2), s.stats.norm.ppf(power)
        r = (100 - share) / share
        if kind == "rate":
            p2 = baseline + mde_abs
            var = baseline * (1 - baseline) + p2 * (1 - p2) / r
            st.latex(r"n_{control} = \frac{(z_{1-\alpha/2} + z_{power})^2 \left[p_1(1-p_1) + "
                     r"\frac{p_2(1-p_2)}{r}\right]}{(p_2 - p_1)^2}")
        else:
            var = sd ** 2 * (1 + 1 / r)
            st.latex(r"n_{control} = \frac{(z_{1-\alpha/2} + z_{power})^2 \, \sigma^2 (1 + 1/r)}{\Delta^2}")
        st.markdown(f"z(alpha) = {z_a:.4f}, z(power) = {z_b:.4f}, (z+z)² = {(z_a + z_b) ** 2:.4f}, "
                    f"variance term = {var:.5g}, effect² = {mde_abs ** 2:.6g}, r = treatment/control = {r:.2f}  \n"
                    f"n_control = {(z_a + z_b) ** 2:.4f} × {var:.5g} / {mde_abs ** 2:.6g} = **{n_c:,}** "
                    "(rounded up). With several variants, each one is compared with control separately.")


def show_results(an: A.Analysis, control: str, metrics: list[str], primary: str, guardrails: list[str],
                 lower_better: list[str], alpha: float, key: str):
    """Recommendation, one-metric results table and statistical details."""
    VERDICT_BOX[an.decision["color"]](f"**Recommendation: {an.decision['verdict']}**  \n{an.decision['reason']}")
    roles = {m: ("primary" if m == primary else "guardrail" if m in guardrails else "secondary") for m in metrics}
    show = st.selectbox("Metric", metrics, index=metrics.index(primary), key=f"{key}_metric",
                        format_func=lambda m: f"{m} ({roles[m]})")
    rows = [(t, an.counts.get(t, 0), an.result(t, show)) for t in an.results]
    st.html(variant_table(control, an.counts.get(control, 0), rows, higher_is_better=show not in lower_better))
    st.caption(f"Confidence interval: the range the true % change is likely in ({1 - alpha:.0%} confidence). "
               "If the bar crosses zero, the change could be positive or negative, so it is not significant.")
    st.info(power_note(show, rows))
    with st.expander("Statistical details"):
        detail = pd.concat([results_table(rs).assign(Variant=t) for t, rs in an.results.items()], ignore_index=True)
        st.dataframe(detail[["Variant"] + [c for c in detail.columns if c != "Variant"]], hide_index=True,
                     width="stretch")
        st.caption("p-values are adjusted for testing several metrics and variants at once (Holm). Rates use a "
                   "two-proportion z-test; averages use Welch's t-test with a bootstrap confidence interval, after "
                   "capping extreme values.")


def health_check(an: A.Analysis, control: str):
    cols = st.columns(len(an.counts) + 1)
    for i, (g, n) in enumerate(an.counts.items()):
        cols[i].metric(f"{'Control' if g == control else 'Variant'}: {g}", f"{n:,}")
    cols[-1].metric("Split check (SRM p-value)", f"{an.srm.p_value:.2f}" if an.srm.p_value >= 0.01
                    else f"{an.srm.p_value:.2g}", help=HELP["srm"])
    if an.srm.mismatch:
        st.error("The groups are not split as planned (sample ratio mismatch). Assignment or logging is probably "
                 "broken, so the results below should not be trusted.")
    else:
        st.success("The groups are split as planned, so they are comparable.")


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.title("A/B Testing Toolkit")
    page = st.radio("Go to", PAGES, label_visibility="collapsed")
    st.divider()
    st.markdown(f"Built by **{AUTHOR}**")
    st.caption("A small tool for the whole life of an A/B test: how many users it needs, whether it ran "
               "correctly, what the result is, and whether to ship.")
    links = [f"[LinkedIn]({LINKEDIN_URL})" if LINKEDIN_URL else "", f"[GitHub]({GITHUB_URL})" if GITHUB_URL else ""]
    if any(links):
        st.markdown(" · ".join(l for l in links if l))


# ---------------------------------------------------------------------------
# Page 1: Plan a test
# ---------------------------------------------------------------------------
def page_plan():
    st.header("Plan an A/B test")
    st.caption("How many users does a test need, and how long will it take? Change the inputs and everything "
               "updates.")

    left, right = st.columns([1, 1.4], gap="large")
    with left:
        kind = st.radio("What do you measure?", ["rate", "average"], horizontal=True, help=HELP["metric_type"],
                        format_func=lambda k: "A rate (e.g. conversion)" if k == "rate"
                        else "An average (e.g. revenue per user)")
        sd = None
        if kind == "rate":
            baseline = st.number_input("Today's rate (%)", 0.1, 99.9, 10.0, 1.0, format="%g", help=HELP["baseline_rate"]) / 100
        else:
            c = st.columns(2)
            baseline = c[0].number_input("Today's average", 0.01, 1e9, 20.0, 1.0, format="%g", help=HELP["baseline_mean"])
            sd = c[1].number_input("Standard deviation", 0.01, 1e9, 40.0, 1.0, format="%g", help=HELP["sd"])
        mde_rel = st.number_input("Smallest change worth detecting (% of today's value)", 0.5, 200.0, 5.0, 1.0,
                                  format="%g", help=HELP["mde"]) / 100
        c = st.columns(2)
        alpha = c[0].select_slider("Significance level (alpha)", [0.01, 0.05, 0.10], value=0.05, help=HELP["alpha"])
        power = c[1].select_slider("Power", [0.7, 0.8, 0.9, 0.95], value=0.8, help=HELP["power"])
        c = st.columns(2)
        n_arms = c[0].number_input("Number of variants", 1, 4, 1, help=HELP["variants"])
        if n_arms == 1:
            share = c[1].select_slider("Traffic split (control / variant)", list(range(10, 91, 5)), value=50,
                                       format_func=lambda v: f"{v} / {100 - v}", help=HELP["split"])
        else:
            share = 50
            c[1].markdown(f"**Traffic split**  \nEqual: {100 / (n_arms + 1):.0f}% per group")
        daily = st.number_input("Users entering the test per day", 1, 100_000_000, 5_000, 500, help=HELP["daily"])

    try:
        n_c, n_t, mde_abs = plan_numbers(kind, alpha, power, share, baseline, mde_rel, sd)
    except ValueError as e:
        st.error(str(e))
        return
    total = n_c + n_t * n_arms
    days = int(np.ceil(total / daily))
    weeks = int(np.ceil(days / 7))

    with right:
        k = st.columns(2) + st.columns(2)
        k[0].metric("Users per group", f"{n_c:,}" if n_arms > 1 or share == 50 else f"{n_c:,} / {n_t:,}",
                    help="Control and each variant." if n_arms > 1 or share == 50 else "Control / variant.")
        k[1].metric("Users in total", f"{total:,}")
        k[2].metric("Traffic needed", f"{days} day{'s' if days > 1 else ''}")
        k[3].metric("Run the test for", f"{weeks} week{'s' if weeks > 1 else ''}")
        target = (f"{baseline * 100:g}% → {(baseline + mde_abs) * 100:.3g}%" if kind == "rate"
                  else f"{baseline:,.2f} → {baseline + mde_abs:,.2f}")
        st.info(f"To detect a move from **{target}**, you need **{days} days** of traffic. Run it for "
                f"**{weeks * 7} days ({weeks} full week{'s' if weeks > 1 else ''})** so every weekday is equally "
                "represented, and read the result once, at the end.")

        # Smaller effects need many more users: show the trade-off.
        grid = np.linspace(max(0.005, mde_rel / 2.5), mde_rel * 3, 60)
        ns = [plan_numbers(kind, alpha, power, share, baseline, g, sd)[0] for g in grid]
        fig = go.Figure()
        fig.add_scatter(x=grid * 100, y=ns, mode="lines", line=dict(color="#4C78A8", width=3),
                        fill="tozeroy", fillcolor="rgba(76,120,168,0.12)",
                        hovertemplate="Change %{x:.1f}% → %{y:,.0f} users per group<extra></extra>")
        fig.add_scatter(x=[mde_rel * 100], y=[n_c], mode="markers+text", marker=dict(size=13, color="#D24B3E"),
                        text=[f"  {mde_rel * 100:g}%: {n_c:,} per group"], textposition="middle right",
                        hoverinfo="skip")
        fig.update_layout(title="Smaller changes need many more users", height=330, showlegend=False,
                          xaxis_title="Smallest change worth detecting (%)", yaxis_title="Users per group",
                          margin=dict(l=10, r=10, t=50, b=40))
        st.plotly_chart(fig, width="stretch")
    formula_expander(kind, alpha, power, share, baseline, mde_abs, sd, n_c)

    st.divider()
    st.subheader("Write the hypothesis")
    st.caption("Decide this before the test starts. Picking the metric after seeing the data is how false wins happen.")
    h = st.columns([3, 1.6, 1.2, 3])
    change = h[0].text_input("If we...", placeholder="show a one-page checkout").strip()
    metric = h[1].text_input("then...", placeholder="conversion").strip()
    direction = h[2].selectbox("will", ["increase", "decrease"])
    reason = h[3].text_input("because...", placeholder="there are fewer steps where users drop off").strip()
    hypothesis = (f"If we {change or '...'}, {metric or 'the metric'} will {direction} by at least {mde_rel:.0%} "
                  f"because {reason or '...'}.")
    st.markdown(f"> {hypothesis}")
    split_txt = f"{share} / {100 - share}" if n_arms == 1 else f"Equal across {n_arms + 1} groups"
    pdf = build_plan_pdf({
        "hypothesis": hypothesis, "metric_kind": "Rate" if kind == "rate" else "Average",
        "baseline_txt": target.split(" → ")[0], "target_txt": target, "mde_rel": round(mde_rel * 100, 2),
        "alpha": alpha, "power": power, "n_arms": n_arms, "split_txt": split_txt, "daily": daily,
        "n_per_group": f"{n_c:,}" if n_arms > 1 or share == 50 else f"{n_c:,} / {n_t:,}", "n_c": n_c,
        "total": total, "days": days, "weeks": weeks,
        "curve_x": [round(g * 100, 3) for g in grid], "curve_y": ns, "author": AUTHOR})
    st.download_button("Download the plan (PDF)", pdf, "ab_test_plan.pdf", "application/pdf")

    st.divider()
    st.subheader("Why not check the result every day?")
    st.caption("It is tempting to stop as soon as the result looks significant. This simulates 2,000 tests where "
               "both groups are identical (A/A tests), so every 'winner' is a false alarm.")
    peek_base = baseline if kind == "rate" else 0.10
    curve = peeking_curve(round(peek_base, 4), int(n_c), alpha)
    p = st.columns([1.2, 1, 1])
    looks = p[0].slider("Times you check the result", 1, 30, min(30, weeks * 7))
    p[1].metric("False winners, checking once at the end", f"{curve[0]:.1%}")
    p[2].metric(f"False winners, checking {looks} time{'s' if looks > 1 else ''}", f"{curve[looks - 1]:.1%}",
                f"{curve[looks - 1] / max(curve[0], 1e-9):.1f}x" if looks > 1 else None, delta_color="inverse")
    fig = go.Figure()
    fig.add_scatter(x=list(range(1, 31)), y=[v * 100 for v in curve], mode="lines", line=dict(color="#D24B3E", width=3),
                    hovertemplate="%{x} checks → %{y:.1f}% false winners<extra></extra>")
    fig.add_scatter(x=[looks], y=[curve[looks - 1] * 100], mode="markers", marker=dict(size=12, color="#D24B3E"),
                    hoverinfo="skip")
    fig.add_hline(y=alpha * 100, line_dash="dash", line_color="#888",
                  annotation_text=f"promised {alpha:.0%}", annotation_position="bottom right")
    fig.update_layout(height=280, showlegend=False, margin=dict(l=10, r=10, t=20, b=40),
                      xaxis_title="Times you check the result and stop if it looks significant",
                      yaxis_title="False winners (%)", yaxis_rangemode="tozero")
    st.plotly_chart(fig, width="stretch")
    st.caption("Fix: decide the duration up front and read the result once, or use a method built for repeated "
               "looks (sequential testing).")


# ---------------------------------------------------------------------------
# Page 2: E-mail case study
# ---------------------------------------------------------------------------
def email_config(control, treatments, metrics, primary, guardrails=(), audience=""):
    return asdict(A.Config("segment", control, list(treatments), list(metrics), primary, list(guardrails),
                           audience=audience))


def page_case_study():
    st.header("E-mail campaign case study")
    df = load_hillstrom()
    st.session_state.setdefault("cs_mode", "The original test")
    mode = st.segmented_control("View", ["The original test", "Design your own test"], key="cs_mode",
                                label_visibility="collapsed")
    st.caption(f"Real data: 64,000 customers of an online retailer · Source: {A.HILLSTROM_SOURCE}")
    if mode == "Design your own test":
        design_your_own(df)
    else:
        original_test(df)


def original_test(df: pd.DataFrame):
    st.markdown("#### The question")
    st.markdown("Customers who bought in the last 12 months were split at random into three groups: one got an "
                "e-mail featuring **men's** merchandise, one got an e-mail featuring **women's** merchandise, and "
                "one got **no e-mail**. Over the next two weeks the retailer tracked who **visited** the site, who "
                "**bought** something and how much they **spent**.  \n**Does an e-mail bring customers back, and "
                "which one works better?**")

    metrics = ["visit", "conversion", "spend"]
    an = run_analysis(df, email_config("No E-Mail", ["Mens E-Mail", "Womens E-Mail"], metrics, "visit"))

    st.markdown("#### 1. Did the test run correctly?")
    health_check(an, "No E-Mail")

    st.markdown("#### 2. Results")
    st.caption("Primary metric: visit (decides the result). Secondary: conversion and spend.")
    show_results(an, "No E-Mail", metrics, "visit", [], [], 0.05, "orig")

    st.markdown("#### 3. What it means")
    m, w = an.result("Mens E-Mail", "visit"), an.result("Womens E-Mail", "visit")
    sm, sw = an.result("Mens E-Mail", "spend"), an.result("Womens E-Mail", "spend")
    extra = sm.abs_diff * an.counts["Mens E-Mail"]
    st.markdown(
        f"- **Both e-mails work.** Visits went from {m.control_value:.1%} with no e-mail to {m.treatment_value:.1%} "
        f"with the men's e-mail ({m.rel_diff:+.0%}) and {w.treatment_value:.1%} with the women's e-mail "
        f"({w.rel_diff:+.0%}).\n"
        f"- **The men's e-mail is the stronger one**, on visits and on spend: ${sm.treatment_value:.2f} per customer "
        f"vs ${sw.treatment_value:.2f} for the women's e-mail and ${sm.control_value:.2f} with no e-mail.\n"
        f"- **In money:** across the {an.counts['Mens E-Mail']:,} customers who got the men's e-mail, that is about "
        f"**${extra:,.0f}** of extra spend in two weeks compared with sending nothing.")
    st.markdown("#### What I would test next")
    st.markdown("- **Men's vs women's e-mail head to head**, with the men's e-mail as the new control, to confirm "
                "the gap between them.\n"
                "- **Who to send it to:** whether the effect holds for new and existing customers and across "
                "channels. Try it in *Design your own test* above, keeping in mind that every extra audience you "
                "slice raises the chance of a false win.")
    st.button("Design your own test →", type="primary",
              on_click=lambda: st.session_state.update(cs_mode="Design your own test"))


def design_your_own(df: pd.DataFrame):
    st.caption("Pick who gets the e-mail, what to compare and what to measure. You will see whether the audience "
               "is big enough, and then what the real data says for your design.")

    st.markdown("#### 1. Audience: who gets the e-mail?")
    cols = A.AUDIENCE_COLUMNS["hillstrom"]
    f = st.columns(len(cols))
    filters = {}
    for i, (col, label) in enumerate(cols.items()):
        nice = VALUE_LABELS.get(col, {})
        picked = f[i].multiselect(label, sorted(df[col].astype(str).unique()), placeholder="Everyone",
                                  format_func=lambda v, nice=nice: nice.get(v, v))
        if picked:
            filters[col] = picked
    aud = A.apply_filter(df, filters)
    st.caption(f"**{len(aud):,}** of {len(df):,} customers match ({len(aud) / len(df):.0%}).")
    if len(aud) < 300:
        st.warning("This audience is very small. Widen it to get a usable test.")
        return

    st.markdown("#### 2. What do you compare?")
    c = st.columns([1, 2])
    control = c[0].selectbox("Control (what customers get today)", EMAILS,
                             help="Pick an e-mail here if it is already being sent and you want to beat it.")
    others = [e for e in EMAILS if e != control]
    treatments = c[1].multiselect("Variant(s) to test", others, default=others[:1])
    if not treatments:
        st.info("Pick at least one variant.")
        return

    st.markdown("#### 3. What do you measure?")
    m = st.columns(3)
    primary = m[0].selectbox("Primary metric", list(OUTCOMES), help=HELP["primary"],
                             format_func=lambda k: f"{k}: {OUTCOMES[k]}")
    secondary = m[1].multiselect("Secondary metrics", [k for k in OUTCOMES if k != primary],
                                 help="Reported to understand the result, but they do not decide it.")
    guardrails = m[2].multiselect("Guardrail metrics", [k for k in OUTCOMES if k != primary and k not in secondary],
                                  help=HELP["guardrail"])
    is_rate = primary != "spend"

    st.markdown("#### 4. Is the audience big enough?")
    ctrl_vals = pd.to_numeric(aud[aud.segment == control][primary], errors="coerce")
    p = st.columns(3)
    mde_rel = p[0].number_input("Smallest change worth detecting (%)", 0.5, 300.0, 10.0, 1.0, format="%g",
                                help=HELP["mde"]) / 100
    alpha = p[1].select_slider("Significance level (alpha)", [0.01, 0.05, 0.10], value=0.05, help=HELP["alpha"])
    power = p[2].select_slider("Power", [0.7, 0.8, 0.9, 0.95], value=0.8, help=HELP["power"])
    baseline = float(ctrl_vals.mean())
    sd = None if is_rate else float(max(ctrl_vals.std(), 0.01))
    if baseline <= 0:
        st.warning(f"Nobody in the control group of this audience has any {primary}, so there is no baseline.")
        return
    n_c, _, _ = plan_numbers("rate" if is_rate else "average", alpha, power, 50, baseline, mde_rel, sd)
    groups = [control] + treatments
    available = int(aud[aud.segment.isin(groups)].segment.value_counts().reindex(groups).fillna(0).min())
    detectable = ((s.mde_binary(baseline, available, available, alpha, power) if is_rate
                   else s.mde_continuous(sd, available, available, alpha, power)) / baseline) if available else np.inf
    k = st.columns(4)
    k[0].metric("Today's value", f"{baseline:.2%}" if is_rate else f"${baseline:.2f}",
                help="The primary metric in the control group of this audience.")
    k[1].metric("Needed per group", f"{n_c:,}")
    k[2].metric("Available per group", f"{available:,}", help="Customers in this audience who got each e-mail.")
    k[3].metric("Smallest detectable change", f"{detectable:.0%}")
    if available >= n_c:
        st.success(f"Enough customers to detect a {mde_rel:.0%} change in {primary}.")
    else:
        st.warning(f"Not enough customers for a {mde_rel:.0%} change: you need {n_c:,} per group and have "
                   f"{available:,}. Only changes of about {detectable:.0%} or more are likely to show up.")

    st.markdown("#### 5. What the data says")
    metrics = [primary] + secondary + guardrails
    an = run_analysis(df, email_config(control, treatments, metrics, primary, guardrails, A.format_filter(filters)))
    show_results(an, control, metrics, primary, guardrails, [], alpha, "design")
    st.caption("Slicing the same test into many audiences and keeping the best one is a classic way to find a "
               "false win. Treat a winning segment as a hypothesis for the next test.")


# ---------------------------------------------------------------------------
# Page 3: Analyze your own data
# ---------------------------------------------------------------------------
def page_own_data():
    st.header("Analyze your own A/B test")
    st.caption("Upload a CSV with one row per user: a column with the group each user was in, and one or more "
               "outcome columns (yes/no like converted, or numbers like revenue).")
    c = st.columns([3, 1])
    up = c[0].file_uploader("CSV file", type="csv", label_visibility="collapsed")
    with open(A.HILLSTROM, "rb") as fh:
        c[1].download_button("No file? Get a sample CSV", fh.read(), "sample_email_test.csv", "text/csv")
    if up is None:
        return
    df = load_csv(up.getvalue())
    with st.expander("Preview data"):
        st.dataframe(df.head(20), width="stretch")

    st.markdown("#### Setup")
    cols = list(df.columns)
    g_col, g_ctrl, _ = A.guess_groups(df)
    g = st.columns(3)
    group_col = g[0].selectbox("Group column", cols, index=cols.index(g_col) if g_col else 0)
    labels = sorted(df[group_col].dropna().astype(str).unique())
    if len(labels) < 2 or len(labels) > 10:
        st.error("The group column should have between 2 and 10 different values.")
        return
    ctrl_default = g_ctrl if g_ctrl in labels else labels[0]
    control = g[1].selectbox("Control", labels, index=labels.index(ctrl_default))
    others = [l for l in labels if l != control]
    treatments = g[2].multiselect("Variant(s)", others, default=others)
    if not treatments:
        return
    candidates = A.metric_candidates(df, {group_col})
    if not candidates:
        st.error("No outcome columns found (they need to be yes/no or numeric).")
        return
    m = st.columns(3)
    metrics = m[0].multiselect("Metrics", candidates, default=candidates[:1])
    if not metrics:
        return
    primary = m[1].selectbox("Primary metric", metrics, help=HELP["primary"])
    guardrails = m[2].multiselect("Guardrail metrics", [x for x in metrics if x != primary], help=HELP["guardrail"])

    st.markdown("#### Data quality")
    q = st.columns(4)
    id_guess = next((x for x in cols if x.lower() in {"userid", "user_id", "id", "customer_id"}), None)
    id_col = q[0].selectbox("User id column", ["(none)"] + cols, help=HELP["id_col"],
                            index=cols.index(id_guess) + 1 if id_guess else 0)
    drop_dupes = q[1].checkbox("Remove duplicate users", True, help=HELP["dupes"])
    opts = [x for x in cols if x != group_col]
    exp_guess = next((x for x in opts if x.lower() in {"landing_page", "exposure", "page"}), None)
    exposure = q[2].selectbox("What the user saw (optional)", ["(none)"] + opts, help=HELP["exposure"],
                              index=opts.index(exp_guess) + 1 if exp_guess else 0)
    drop_mis = q[3].checkbox("Remove mismatched rows", True, help=HELP["mismatch"])
    with st.expander("Advanced settings"):
        a = st.columns(2)
        alpha = a[0].select_slider("Significance level (alpha)", [0.01, 0.05, 0.10], value=0.05, help=HELP["alpha"])
        winsor = a[1].select_slider("Cap extreme values at percentile", [None, 0.95, 0.99, 0.999], value=0.99,
                                    format_func=lambda v: "No cap" if v is None else f"{v:.1%}", help=HELP["winsor"])
        lower_better = st.multiselect("Metrics where lower is better", metrics, help=HELP["lower_better"])

    cfg = A.Config(group_col, control, treatments, metrics, primary, guardrails, alpha, 2000, winsor, lower_better,
                   None, None if id_col == "(none)" else id_col, drop_dupes,
                   None if exposure == "(none)" else exposure, drop_mis)
    an = run_analysis(df, asdict(cfg))

    st.markdown("#### 1. Did the test run correctly?")
    health_check(an, control)
    notes = []
    if cfg.id_col and an.n_duplicates:
        notes.append(f"{an.n_duplicates:,} duplicate users" + (" removed" if drop_dupes else " found"))
    if cfg.exposure_col and an.n_mismatched:
        notes.append(f"{an.n_mismatched:,} rows where the user saw another group's version"
                     + (" removed" if drop_mis else " found"))
    if notes:
        st.warning("; ".join(notes) + ".")
    st.markdown("#### 2. Results")
    show_results(an, control, metrics, primary, guardrails, lower_better, alpha, "own")


{"Plan a test": page_plan, "E-mail case study": page_case_study, "Analyze your own data": page_own_data}[page]()
