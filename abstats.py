"""Statistical core for the A/B test analyzer.

Pure functions (numpy / scipy / pandas only) so they can be unit tested
and reused outside the Streamlit app.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np
import pandas as pd
from scipy import stats

TRUE_STRINGS = {"true", "t", "yes", "y", "1", "1.0"}
FALSE_STRINGS = {"false", "f", "no", "n", "0", "0.0"}


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------
def is_binary(series: pd.Series) -> bool:
    """True if the column only holds two boolean-like values."""
    s = series.dropna()
    if s.empty:
        return False
    if s.dtype == bool:
        return True
    values = {str(v).strip().lower() for v in s.unique()}
    return values <= (TRUE_STRINGS | FALSE_STRINGS) and len(values) <= 2


def to_binary(series: pd.Series) -> pd.Series:
    """Convert a boolean-like column to 0/1 integers (NaN stays NaN)."""
    if series.dtype == bool:
        return series.astype(int)

    def conv(v):
        if pd.isna(v):
            return np.nan
        key = str(v).strip().lower()
        if key in TRUE_STRINGS:
            return 1
        if key in FALSE_STRINGS:
            return 0
        return np.nan

    return series.map(conv)


def winsorize(values: np.ndarray, upper_quantile: float) -> np.ndarray:
    """Cap values above the given quantile (pooled across groups by caller)."""
    cap = np.quantile(values, upper_quantile)
    return np.minimum(values, cap)


# ---------------------------------------------------------------------------
# Sample ratio mismatch
# ---------------------------------------------------------------------------
@dataclass
class SRMResult:
    observed: dict
    expected: dict
    chi2: float
    p_value: float
    threshold: float
    mismatch: bool


def srm_test(counts: dict, expected_share: Optional[dict] = None,
             threshold: float = 0.001) -> SRMResult:
    """Chi-square goodness-of-fit test for sample ratio mismatch.

    A very small p-value means the split is not what was planned, which usually
    signals a bug in assignment or logging. The common threshold is 0.001.
    """
    groups = list(counts)
    observed = np.array([counts[g] for g in groups], dtype=float)
    total = observed.sum()
    if expected_share is None:
        shares = np.full(len(groups), 1 / len(groups))
    else:
        shares = np.array([expected_share[g] for g in groups], dtype=float)
        shares = shares / shares.sum()
    expected = shares * total
    chi2, p = stats.chisquare(observed, expected)
    return SRMResult(
        observed={g: int(o) for g, o in zip(groups, observed)},
        expected={g: float(e) for g, e in zip(groups, expected)},
        chi2=float(chi2), p_value=float(p), threshold=threshold,
        mismatch=bool(p < threshold),
    )


# ---------------------------------------------------------------------------
# Metric tests
# ---------------------------------------------------------------------------
@dataclass
class MetricResult:
    metric: str
    kind: str                 # "binary" or "continuous"
    n_control: int
    n_treatment: int
    control_value: float      # rate or mean
    treatment_value: float
    abs_diff: float
    abs_ci_low: float
    abs_ci_high: float
    rel_diff: float           # treatment / control - 1
    rel_ci_low: float
    rel_ci_high: float
    p_value: float
    test: str
    p_value_secondary: Optional[float] = None
    test_secondary: Optional[str] = None
    p_value_adjusted: Optional[float] = None
    significant: Optional[bool] = None
    mde_abs: Optional[float] = None   # detectable effect at 80% power

    def to_dict(self):
        return asdict(self)


def _relative_ci(c_val, t_val, se_log, z):
    """CI for the ratio t/c using the delta method on the log scale."""
    if c_val <= 0 or t_val <= 0 or not np.isfinite(se_log):
        return np.nan, np.nan
    log_ratio = np.log(t_val / c_val)
    return float(np.exp(log_ratio - z * se_log) - 1), float(np.exp(log_ratio + z * se_log) - 1)


def binary_test(metric: str, x_c: int, n_c: int, x_t: int, n_t: int,
                alpha: float = 0.05) -> MetricResult:
    """Two-proportion z-test (pooled SE for the test, unpooled for the CI)."""
    p_c, p_t = x_c / n_c, x_t / n_t
    p_pool = (x_c + x_t) / (n_c + n_t)
    se_pool = np.sqrt(p_pool * (1 - p_pool) * (1 / n_c + 1 / n_t))
    z_stat = (p_t - p_c) / se_pool if se_pool > 0 else 0.0
    p_value = 2 * stats.norm.sf(abs(z_stat))

    z = stats.norm.ppf(1 - alpha / 2)
    se_diff = np.sqrt(p_c * (1 - p_c) / n_c + p_t * (1 - p_t) / n_t)
    diff = p_t - p_c
    se_log = np.sqrt((1 - p_c) / (n_c * p_c) + (1 - p_t) / (n_t * p_t)) if p_c > 0 and p_t > 0 else np.nan
    rel_low, rel_high = _relative_ci(p_c, p_t, se_log, z)

    return MetricResult(
        metric=metric, kind="binary", n_control=int(n_c), n_treatment=int(n_t),
        control_value=p_c, treatment_value=p_t,
        abs_diff=float(diff), abs_ci_low=float(diff - z * se_diff), abs_ci_high=float(diff + z * se_diff),
        rel_diff=(p_t / p_c - 1) if p_c > 0 else np.nan,
        rel_ci_low=rel_low, rel_ci_high=rel_high,
        p_value=float(p_value), test="Two-proportion z-test",
        mde_abs=mde_binary(p_c, n_c, n_t, alpha=alpha),
    )


def bootstrap_mean_diff(a: np.ndarray, b: np.ndarray, n_boot: int = 2000,
                        seed: int = 42, chunk: int = 200) -> np.ndarray:
    """Bootstrap distribution of mean(b) - mean(a). Chunked to save memory."""
    rng = np.random.default_rng(seed)
    out = np.empty(n_boot)
    done = 0
    while done < n_boot:
        k = min(chunk, n_boot - done)
        ia = rng.integers(0, len(a), size=(k, len(a)))
        ib = rng.integers(0, len(b), size=(k, len(b)))
        out[done:done + k] = b[ib].mean(axis=1) - a[ia].mean(axis=1)
        done += k
    return out


def continuous_test(metric: str, a: np.ndarray, b: np.ndarray, alpha: float = 0.05,
                    n_boot: int = 2000, seed: int = 42) -> tuple[MetricResult, np.ndarray]:
    """Welch t-test + Mann-Whitney U, with a bootstrap CI for the mean difference.

    Returns the result and the bootstrap distribution (useful for plotting).
    """
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    a, b = a[np.isfinite(a)], b[np.isfinite(b)]
    m_a, m_b = a.mean(), b.mean()

    t_p = stats.ttest_ind(b, a, equal_var=False).pvalue
    mw_p = stats.mannwhitneyu(b, a, alternative="two-sided").pvalue

    boot = bootstrap_mean_diff(a, b, n_boot=n_boot, seed=seed)
    lo, hi = np.quantile(boot, [alpha / 2, 1 - alpha / 2])

    z = stats.norm.ppf(1 - alpha / 2)
    se_log = np.sqrt(a.var(ddof=1) / (len(a) * m_a ** 2) + b.var(ddof=1) / (len(b) * m_b ** 2)) \
        if m_a > 0 and m_b > 0 else np.nan
    rel_low, rel_high = _relative_ci(m_a, m_b, se_log, z)

    sd_pooled = np.sqrt((a.var(ddof=1) + b.var(ddof=1)) / 2)
    result = MetricResult(
        metric=metric, kind="continuous", n_control=len(a), n_treatment=len(b),
        control_value=float(m_a), treatment_value=float(m_b),
        abs_diff=float(m_b - m_a), abs_ci_low=float(lo), abs_ci_high=float(hi),
        rel_diff=float(m_b / m_a - 1) if m_a != 0 else np.nan,
        rel_ci_low=rel_low, rel_ci_high=rel_high,
        p_value=float(t_p), test="Welch t-test (bootstrap CI)",
        p_value_secondary=float(mw_p), test_secondary="Mann-Whitney U",
        mde_abs=mde_continuous(sd_pooled, len(a), len(b), alpha=alpha),
    )
    return result, boot


def bootstrap_rate_diff(x_a: np.ndarray, x_b: np.ndarray, n_boot: int = 2000,
                        seed: int = 42) -> np.ndarray:
    """Bootstrap distribution of a rate difference. Uses binomial draws (exact and fast)."""
    rng = np.random.default_rng(seed)
    n_a, n_b = len(x_a), len(x_b)
    p_a, p_b = x_a.mean(), x_b.mean()
    return rng.binomial(n_b, p_b, n_boot) / n_b - rng.binomial(n_a, p_a, n_boot) / n_a


def holm_adjust(p_values: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values (controls family-wise error)."""
    p = np.asarray(p_values, dtype=float)
    m = len(p)
    order = np.argsort(p)
    adjusted = np.empty(m)
    running_max = 0.0
    for rank, idx in enumerate(order):
        val = min(1.0, (m - rank) * p[idx])
        running_max = max(running_max, val)
        adjusted[idx] = running_max
    return adjusted.tolist()


# ---------------------------------------------------------------------------
# Power, sample size and minimum detectable effect
# ---------------------------------------------------------------------------
def sample_size_binary(p_base: float, mde_abs: float, alpha: float = 0.05,
                       power: float = 0.8, ratio: float = 1.0) -> tuple[int, int]:
    """Users needed per group (control, treatment) to detect an absolute lift."""
    p_new = p_base + mde_abs
    if not (0 < p_base < 1 and 0 < p_new < 1) or mde_abs == 0:
        raise ValueError("Baseline and baseline + MDE must be between 0 and 1, MDE non-zero.")
    z_a = stats.norm.ppf(1 - alpha / 2)
    z_b = stats.norm.ppf(power)
    var = p_base * (1 - p_base) + p_new * (1 - p_new) / ratio
    n_c = (z_a + z_b) ** 2 * var / mde_abs ** 2
    return int(np.ceil(n_c)), int(np.ceil(n_c * ratio))


def sample_size_continuous(sd: float, mde_abs: float, alpha: float = 0.05,
                           power: float = 0.8, ratio: float = 1.0) -> tuple[int, int]:
    z_a = stats.norm.ppf(1 - alpha / 2)
    z_b = stats.norm.ppf(power)
    n_c = (z_a + z_b) ** 2 * sd ** 2 * (1 + 1 / ratio) / mde_abs ** 2
    return int(np.ceil(n_c)), int(np.ceil(n_c * ratio))


def mde_binary(p_base: float, n_c: int, n_t: int, alpha: float = 0.05,
               power: float = 0.8) -> float:
    """Smallest absolute lift detectable with the given sample (normal approx)."""
    z_a = stats.norm.ppf(1 - alpha / 2)
    z_b = stats.norm.ppf(power)
    return float((z_a + z_b) * np.sqrt(p_base * (1 - p_base) * (1 / n_c + 1 / n_t)))


def mde_continuous(sd: float, n_c: int, n_t: int, alpha: float = 0.05,
                   power: float = 0.8) -> float:
    z_a = stats.norm.ppf(1 - alpha / 2)
    z_b = stats.norm.ppf(power)
    return float((z_a + z_b) * sd * np.sqrt(1 / n_c + 1 / n_t))


# ---------------------------------------------------------------------------
# Peeking simulation
# ---------------------------------------------------------------------------
def simulate_peeking(p_base: float, n_per_group: int, n_looks: int = 10,
                     n_sims: int = 2000, alpha: float = 0.05, seed: int = 7) -> dict:
    """A/A simulation: how often do we 'find' an effect that does not exist?

    Compares checking once at the end with checking after each of n_looks
    equal batches and stopping at the first significant result.
    """
    rng = np.random.default_rng(seed)
    batch = n_per_group // n_looks
    if batch < 1:
        raise ValueError("n_per_group must be at least n_looks.")
    z_crit = stats.norm.ppf(1 - alpha / 2)
    xa = rng.binomial(batch, p_base, size=(n_sims, n_looks)).cumsum(axis=1)
    xb = rng.binomial(batch, p_base, size=(n_sims, n_looks)).cumsum(axis=1)
    n = batch * np.arange(1, n_looks + 1)
    pa, pb = xa / n, xb / n
    pool = (xa + xb) / (2 * n)
    se = np.sqrt(pool * (1 - pool) * 2 / n)
    with np.errstate(divide="ignore", invalid="ignore"):
        zs = np.where(se > 0, (pb - pa) / se, 0.0)
    sig = np.abs(zs) > z_crit
    fp_final = sig[:, -1].mean()
    fp_peek = sig.any(axis=1).mean()
    first_sig_look = np.where(sig.any(axis=1), sig.argmax(axis=1) + 1, np.nan)
    cumulative_fp = [float(sig[:, :k].any(axis=1).mean()) for k in range(1, n_looks + 1)]
    return {
        "alpha": alpha,
        "fp_rate_single_look": float(fp_final),
        "fp_rate_with_peeking": float(fp_peek),
        "cumulative_fp_by_look": cumulative_fp,
        "first_significant_look": first_sig_look,
        "n_looks": n_looks,
        "n_sims": n_sims,
    }


# ---------------------------------------------------------------------------
# Decision logic
# ---------------------------------------------------------------------------
def fmt_p(p: float) -> str:
    """Readable p-value: very small values are shown as a bound."""
    return "< 0.0001" if p < 0.0001 else f"= {p:.4f}" if p < 0.01 else f"= {p:.3f}"


def recommend(results: list[MetricResult], primary: str, guardrails: list[str],
              srm: SRMResult, higher_is_better: Optional[dict] = None) -> dict:
    """Turn results into a plain-language recommendation.

    Rules (deliberately simple and transparent):
      1. SRM detected -> results are not trustworthy, fix the split first.
      2. Primary significantly better and no guardrail significantly worse -> ship.
      3. Primary significantly worse, or a guardrail significantly worse -> do not ship.
      4. Otherwise -> inconclusive; report what effect size the test could detect.
    """
    higher_is_better = higher_is_better or {}
    by_name = {r.metric: r for r in results}

    def direction(r: MetricResult) -> int:
        if not r.significant:
            return 0
        sign = 1 if r.abs_diff > 0 else -1
        return sign if higher_is_better.get(r.metric, True) else -sign

    if srm.mismatch:
        return {"verdict": "Do not trust", "color": "red",
                "reason": (f"Sample ratio mismatch (p = {srm.p_value:.2g}). The groups are not split as "
                           "planned, so assignment or logging is likely broken. Fix this before reading "
                           "any metric.")}

    p = by_name.get(primary)
    if p is None:
        return {"verdict": "No primary metric", "color": "gray", "reason": "Pick a primary metric."}

    hurt = [g for g in guardrails if g in by_name and direction(by_name[g]) < 0]
    d = direction(p)
    fmt = (lambda r: f"{r.abs_diff * 100:+.2f} pp") if p.kind == "binary" else (lambda r: f"{r.abs_diff:+.3g}")

    if d > 0 and not hurt:
        return {"verdict": "Ship", "color": "green",
                "reason": f"{primary} improved by {fmt(p)} (adjusted p {fmt_p(p.p_value_adjusted)}) "
                          "and no guardrail metric got significantly worse."}
    if d < 0:
        return {"verdict": "Do not ship", "color": "red",
                "reason": f"{primary} got significantly worse ({fmt(p)}, adjusted p {fmt_p(p.p_value_adjusted)})."}
    if hurt and d > 0:
        return {"verdict": "Trade-off: decide", "color": "orange",
                "reason": f"{primary} improved ({fmt(p)}), but these guardrails got significantly worse: "
                          f"{', '.join(hurt)}. Decide whether the trade-off is acceptable."}
    if hurt:
        return {"verdict": "Do not ship", "color": "red",
                "reason": f"No significant change in {primary} ({fmt(p)}), while these guardrails got "
                          f"significantly worse: {', '.join(hurt)}."}
    mde = p.mde_abs
    mde_txt = (f"{mde * 100:.2f} pp" if p.kind == "binary" else f"{mde:.3g}") if mde else "n/a"
    return {"verdict": "Inconclusive", "color": "gray",
            "reason": f"No significant change in {primary} ({fmt(p)}, adjusted p {fmt_p(p.p_value_adjusted)}). "
                      f"With this sample the test could reliably detect only effects of about {mde_txt} "
                      "or larger, so a smaller real effect may still exist."}


def combine_decisions(per_variant: dict, primary_results: dict, srm_mismatch: bool, srm_p: float) -> dict:
    """Overall verdict for a test with one or more treatments.

    per_variant: {variant: recommend(...) output}, primary_results: {variant: MetricResult}.
    """
    if srm_mismatch:
        return {"verdict": "Do not trust", "color": "red", "variant": None,
                "reason": f"Sample ratio mismatch (p = {srm_p:.2g}). The groups are not split as planned, so "
                          "assignment or logging is likely broken. Fix this before reading any metric."}
    if len(per_variant) == 1:
        v, d = next(iter(per_variant.items()))
        return {**d, "variant": v if d["verdict"] == "Ship" else None}
    winners = [v for v, d in per_variant.items() if d["verdict"] == "Ship"]
    if winners:
        best = max(winners, key=lambda v: primary_results[v].rel_diff)
        others = ", ".join(w for w in winners if w != best)
        return {"verdict": f"Ship {best}", "color": "green", "variant": best,
                "reason": f"{best} has the largest significant improvement in the primary metric "
                          f"({primary_results[best].rel_diff:+.2%}) with no guardrail getting worse."
                          + (f" {others} also won, by less." if others else "")}
    summary = "; ".join(f"{v}: {d['verdict'].lower()} ({primary_results[v].rel_diff:+.1%})"
                        for v, d in per_variant.items())
    tradeoffs = [v for v, d in per_variant.items() if d["verdict"].startswith("Trade-off")]
    if tradeoffs:
        return {"verdict": "Trade-off: decide", "color": "orange", "variant": None,
                "reason": "; ".join(f"{v}: {per_variant[v]['reason']}" for v in tradeoffs)}
    if any(d["verdict"].startswith("Do not ship") for d in per_variant.values()):
        return {"verdict": "Keep control", "color": "red", "variant": None,
                "reason": f"No variant beat control, and at least one was significantly worse. {summary}."}
    return {"verdict": "Inconclusive", "color": "gray", "variant": None,
            "reason": f"No variant showed a significant change in the primary metric. {summary}."}
