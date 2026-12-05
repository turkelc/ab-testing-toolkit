"""Check that the Tableau calculated fields give the same numbers as the Streamlit app.

Each function below copies one Tableau formula from BUILD_GUIDE.md line by line (FIXED LODs become
groupby/transform). The results are compared with analysis.run() and plan_numbers() from the app.

Run from the repository root:  python tableau/verify_tableau_formulas.py
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import analysis as A  # noqa: E402
import abstats as S  # noqa: E402

Z_ALPHA = {0.01: 2.5758293, 0.05: 1.959964, 0.10: 1.6448536}
Z_POWER = {0.7: 0.5244005, 0.8: 0.8416212, 0.9: 1.2815516, 0.95: 1.6448536}
LONG = pd.read_csv(ROOT / "tableau" / "hillstrom_long.csv")


# ---------------------------------------------------------------- case study (hillstrom_long)
def tableau_case_study(filters: dict, control: str, primary: str, guardrail: str, alpha: float):
    d = LONG.copy()
    for col, vals in filters.items():          # context filters
        d = d[d[col].isin(vals)]
    za = Z_ALPHA[alpha]
    raw = d.loc[(d.metric == "spend") & (d.value > 0), "value"]
    cap = raw.quantile(0.99)                    # [Spend cap]
    d["value"] = np.where(d.metric == "spend", np.minimum(d.value, cap), d.value)   # [Value]
    g = d.groupby(["segment", "metric"])["value"]
    d["group_n"] = g.transform("count")
    d["group_mean"] = g.transform("mean")
    d["group_var"] = np.where(d.metric == "spend", g.transform(lambda v: v.var(ddof=1)),
                              g.transform(lambda v: v.var(ddof=0)))
    c = d[d.segment == control].groupby("metric")["value"]
    d["control_n"] = d.metric.map(c.count())
    d["control_mean"] = d.metric.map(c.mean())
    cvar = pd.Series({m: (v.var(ddof=1) if m == "spend" else v.var(ddof=0)) for m, v in c})
    d["control_var"] = d.metric.map(cvar)
    d["is_control"] = d.segment == control
    d["diff_pct"] = d.group_mean / d.control_mean - 1
    se = np.sqrt(d.control_var / (d.control_n * d.control_mean ** 2) + d.group_var / (d.group_n * d.group_mean ** 2))
    ok = ~d.is_control & (d.group_mean > 0) & (d.control_mean > 0)
    ratio = np.log(d.group_mean / d.control_mean)
    d["ci_low"] = np.where(ok, np.exp(ratio - za * se) - 1, np.nan)
    d["ci_high"] = np.where(ok, np.exp(ratio + za * se) - 1, np.nan)
    sd = np.where(d.metric == "spend", np.sqrt((d.control_var + d.group_var) / 2), np.sqrt(d.control_var))
    d["detectable"] = np.where(~d.is_control, (za + 0.8416212) * sd * np.sqrt(1 / d.control_n + 1 / d.group_n)
                               / d.control_mean, np.nan)

    per = d.groupby(["segment", "metric"]).first().reset_index()
    by_seg = {}
    for seg, rows in per.groupby("segment"):
        if seg == control:
            continue
        r = rows.set_index("metric")
        p_low, p_high, p_diff = r.loc[primary, "ci_low"], r.loc[primary, "ci_high"], r.loc[primary, "diff_pct"]
        hurt = 1 if guardrail in r.index and r.loc[guardrail, "ci_high"] < 0 else 0
        if p_low > 0 and hurt == 0:
            v = "Ship"
        elif p_high < 0:
            v = "Do not ship"
        elif p_low > 0:
            v = "Trade-off: decide"
        elif hurt == 1:
            v = "Do not ship"
        else:
            v = "Inconclusive"
        by_seg[seg] = (v, p_diff)
    ships = {s: p for s, (v, p) in by_seg.items() if v == "Ship"}
    if ships:
        rec = "Ship " + max(ships, key=ships.get)
    elif any(v == "Trade-off: decide" for v, _ in by_seg.values()):
        rec = "Trade-off: decide"
    elif any(v == "Do not ship" for v, _ in by_seg.values()):
        rec = "Keep control"
    else:
        rec = "Inconclusive"

    visit = d[d.metric == "visit"]
    n_all = len(visit)
    chi2 = visit.group_n.sum() * 3 / n_all - n_all       # sum of n_g^2 * 3 / N - N
    return per, rec, math.exp(-chi2 / 2)


def streamlit_case_study(filters: dict, control: str, primary: str, guardrail: str, alpha: float):
    df = pd.read_csv(A.HILLSTROM)
    df["newbie"] = df["newbie"].map({1: "New customer", 0: "Existing customer"})
    for col, vals in filters.items():
        df = df[df[col].isin(vals)]
    treatments = [s for s in ["No E-Mail", "Mens E-Mail", "Womens E-Mail"] if s != control]
    cfg = A.Config("segment", control, treatments, ["visit", "conversion", "spend"], primary,
                   [guardrail] if guardrail != "none" else [], alpha=alpha, n_boot=200)
    return A.run(df, cfg)


def compare_case(name, filters, control, primary, guardrail, alpha=0.05):
    per, rec, srm_p = tableau_case_study(filters, control, primary, guardrail, alpha)
    an = streamlit_case_study(filters, control, primary, guardrail, alpha)
    worst = 0.0
    print(f"\n=== {name} ===")
    print(f"{'variant':15}{'metric':12}{'diff% T/S':>18}{'CI low T/S':>18}{'CI high T/S':>18}{'detect T/S':>16}")
    for t, results in an.results.items():
        for r in results:
            row = per[(per.segment == t) & (per.metric == r.metric)].iloc[0]
            pairs = [(row.diff_pct, r.rel_diff), (row.ci_low, r.rel_ci_low), (row.ci_high, r.rel_ci_high),
                     (row.detectable, r.mde_abs / abs(r.control_value))]
            worst = max(worst, *(abs(a - b) for a, b in pairs))
            print(f"{t:15}{r.metric:12}" + "".join(f"{a:+9.2%}/{b:+8.2%}" for a, b in pairs))
            sig_t = row.ci_low > 0 or row.ci_high < 0
            if sig_t != r.significant:
                print(f"   note: significance differs (Tableau CI test {sig_t}, app Holm-adjusted {r.significant})")
    print(f"recommendation  Tableau: {rec!r}   app: {an.decision['verdict']!r}")
    print(f"SRM p           Tableau: {srm_p:.4f}   app: {an.srm.p_value:.4f}")
    print(f"largest difference in any % figure: {worst * 100:.4f} percentage points")
    return worst, rec == an.decision["verdict"], abs(srm_p - an.srm.p_value)


# ---------------------------------------------------------------- planner (plan_scaffold)
def tableau_plan(kind, rate_pct, avg, sd, change_pct, alpha, power, variants, share, daily, step=None):
    za, zb = Z_ALPHA[alpha], Z_POWER[power]
    r = (100 - share) / share if variants == 1 else 1
    base = rate_pct / 100 if kind == "A rate" else avg
    if step is not None:                                         # curve point
        lo, hi = max(0.5, change_pct / 2.5), change_pct * 3
        change_pct = lo + (step - 1) * (hi - lo) / 59
    eff = base * change_pct / 100
    if kind == "A rate":
        p2 = base + eff
        raw = (za + zb) ** 2 * (base * (1 - base) + p2 * (1 - p2) / r) / eff ** 2
    else:
        raw = (za + zb) ** 2 * sd ** 2 * (1 + 1 / r) / eff ** 2
    n_c, n_t = math.ceil(raw), math.ceil(raw * r)
    total = n_c + n_t * variants
    days = math.ceil(total / daily)
    return n_c, n_t, total, days, math.ceil(days / 7)


def streamlit_plan(kind, rate_pct, avg, sd, change_pct, alpha, power, variants, share, daily):
    k = "rate" if kind == "A rate" else "average"
    base = rate_pct / 100 if k == "rate" else avg
    share = share if variants == 1 else 50
    ratio = (100 - share) / share
    mde = base * change_pct / 100
    if k == "rate":
        n_c, n_t = S.sample_size_binary(base, mde, alpha, power, ratio)
    else:
        n_c, n_t = S.sample_size_continuous(sd, mde, alpha, power, ratio)
    total = n_c + n_t * variants
    days = math.ceil(total / daily)
    return n_c, n_t, total, days, math.ceil(days / 7)


PLAN_CASES = [
    ("A rate", 10, 20, 40, 5, 0.05, 0.8, 1, 50, 5000),       # app defaults
    ("A rate", 10, 20, 40, 5, 0.10, 0.95, 1, 50, 5000),
    ("A rate", 2.5, 20, 40, 10, 0.01, 0.9, 1, 30, 1200),
    ("A rate", 40, 20, 40, 3, 0.05, 0.7, 3, 50, 20000),
    ("An average", 10, 20, 40, 5, 0.05, 0.8, 1, 50, 5000),
    ("An average", 10, 85, 300, 8, 0.10, 0.9, 2, 50, 800),
    ("An average", 10, 3.2, 11, 15, 0.05, 0.8, 1, 70, 2500),
]

if __name__ == "__main__":
    case_results = [
        compare_case("Original test (everyone, control = No E-Mail, primary = visit)", {}, "No E-Mail", "visit", "none"),
        compare_case("Web, urban customers, control = Mens E-Mail, primary = conversion, guardrail = spend",
                     {"channel": ["Web"], "zip_code": ["Urban"]}, "Mens E-Mail", "conversion", "spend"),
        compare_case("New customers, history $0-$100, alpha 0.10, primary = spend, guardrail = visit",
                     {"newbie": ["New customer"], "history_segment": ["1) $0 - $100"]}, "No E-Mail", "spend", "visit",
                     alpha=0.10),
    ]
    print("\n=== Planner ===")
    plan_ok = True
    for case in PLAN_CASES:
        t, s = tableau_plan(*case), streamlit_plan(*case)
        plan_ok &= t == s
        print(f"{case[0]:11} {case[1:]}  Tableau {t}  app {s}  {'OK' if t == s else 'DIFFERENT'}")
    grid_t = [tableau_plan(*PLAN_CASES[0], step=i)[0] for i in range(1, 61)]
    base, rel = 0.10, 0.05
    grid_s = [S.sample_size_binary(base, base * g, 0.05, 0.8)[0]
              for g in np.linspace(max(0.005, rel / 2.5), rel * 3, 60)]
    curve_ok = grid_t == grid_s
    print(f"curve (60 points, app defaults): {'identical' if curve_ok else 'DIFFERENT'}")
    print("\nSUMMARY: case-study max gap {:.4f} pp; recommendations match: {}; planner match: {}; curve match: {}"
          .format(max(c[0] for c in case_results) * 100, all(c[1] for c in case_results), plan_ok, curve_ok))
