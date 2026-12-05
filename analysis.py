"""Experiment-level analysis built on abstats. No Streamlit code."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

import abstats as s

DATA_DIR = Path(__file__).parent / "sample_data"

HILLSTROM = DATA_DIR / "hillstrom_email.csv"
HILLSTROM_SOURCE = "Kevin Hillstrom, MineThatData E-Mail Analytics Challenge (2008)"


def guess_groups(df: pd.DataFrame) -> tuple[str | None, str | None, list[str]]:
    """Guess the group column, the control label and the treatment labels."""
    names = {"group", "version", "variant", "arm", "test_group", "promotion", "variant_name", "segment"}
    group_col = next((c for c in df.columns if c.lower() in names), None)
    if group_col is None:
        return None, None, []
    labels = sorted(df[group_col].dropna().astype(str).unique())
    if len(labels) < 2:
        return group_col, None, []
    control = next((l for l in labels if any(k in l.lower() for k in ("control", "old", "baseline"))
                    or l.lower().startswith(("no ", "no-", "none"))), labels[0])
    return group_col, control, [l for l in labels if l != control]


def guess_unit(df: pd.DataFrame) -> str | None:
    """A unit column other than a user id, e.g. a store that appears once per week."""
    for c in df.columns:
        if c.lower() in {"locationid", "location_id", "store_id", "storeid"} and df[c].duplicated().any():
            return c
    return None


def metric_candidates(df: pd.DataFrame, exclude: set) -> list[str]:
    """Columns that can be analyzed as metrics (yes/no or numeric), excluding ids, groups and time columns."""
    out = []
    for c in df.columns:
        low = c.lower()
        if c in exclude or low in {"userid", "user_id", "id", "week"} or low.endswith("id") or low.endswith("_id"):
            continue
        if any(k in low for k in ("timestamp", "date", "time")):
            continue
        if s.is_binary(df[c]) or pd.api.types.is_numeric_dtype(df[c]):
            out.append(c)
    # typical outcome columns first, so dropdowns open on a sensible metric
    outcome_words = ("convert", "conversion", "visit", "retention", "spend", "revenue", "sales", "click", "purchase")
    return sorted(out, key=lambda c: (not any(w in c.lower() for w in outcome_words), out.index(c)))


AUDIENCE_COLUMNS = {
    "hillstrom": {"zip_code": "Area", "channel": "Purchase channel", "newbie": "New customer",
                  "history_segment": "Spend in the past year"},
}


def parse_filter(text: str) -> dict:
    """'zip_code=Rural,Urban; channel=Web' -> {'zip_code': ['Rural', 'Urban'], 'channel': ['Web']}"""
    out = {}
    for part in str(text or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            vals = [x.strip() for x in v.split(",") if x.strip()]
            if k.strip() and vals:
                out[k.strip()] = vals
    return out


def format_filter(filters: dict) -> str:
    return "; ".join(f"{k}={','.join(map(str, v))}" for k, v in filters.items() if v)


def apply_filter(df: pd.DataFrame, filters: dict) -> pd.DataFrame:
    for col, vals in filters.items():
        if col in df.columns:
            df = df[df[col].astype(str).isin([str(v) for v in vals])]
    return df


@dataclass
class Config:
    group_col: str
    control: str
    treatments: list[str]
    metrics: list[str]
    primary: str
    guardrails: list[str] = field(default_factory=list)
    alpha: float = 0.05
    n_boot: int = 2000
    winsor: float | None = 0.99
    lower_better: list[str] = field(default_factory=list)
    control_share: int | None = None     # planned % for control; None = equal split across all groups
    id_col: str | None = None
    drop_duplicates: bool = True
    exposure_col: str | None = None
    drop_mismatched: bool = True
    unit_col: str | None = None          # e.g. LocationID: one row per unit after aggregation
    unit_agg: str = "sum"
    audience: str = ""                   # filter on pre-test attributes, e.g. "channel=Web; zip_code=Rural"


@dataclass
class Analysis:
    data: pd.DataFrame
    counts: dict
    srm: s.SRMResult
    results: dict                        # {treatment: [MetricResult, ...]}
    boots: dict                          # {(treatment, metric): np.ndarray}
    per_variant: dict                    # {treatment: recommend(...)}
    decision: dict                       # overall, with "variant"
    n_duplicates: int = 0
    n_mismatched: int = 0
    exposure_table: pd.DataFrame | None = None
    n_rows_before_unit: int | None = None

    def result(self, treatment: str, metric: str) -> s.MetricResult:
        return next(r for r in self.results[treatment] if r.metric == metric)


def prepare(df: pd.DataFrame, cfg: Config):
    """Keep the tested groups, apply data-quality rules and unit aggregation."""
    groups = [cfg.control] + list(cfg.treatments)
    df = apply_filter(df, parse_filter(cfg.audience))
    sub = df[df[cfg.group_col].astype(str).isin(groups)].copy()
    sub["_grp"] = sub[cfg.group_col].astype(str)

    exposure_table, n_mis = None, 0
    if cfg.exposure_col:
        exposure_table = pd.crosstab(sub["_grp"], sub[cfg.exposure_col].astype(str))
        expected = sub.groupby("_grp")[cfg.exposure_col].agg(lambda x: x.astype(str).mode().iat[0])
        mismatched = sub[cfg.exposure_col].astype(str) != sub["_grp"].map(expected)
        n_mis = int(mismatched.sum())
        if cfg.drop_mismatched:
            sub = sub[~mismatched]

    n_dup = 0
    if cfg.id_col and cfg.id_col in sub.columns and not cfg.unit_col:
        n_dup = int(sub[cfg.id_col].duplicated().sum())
        if cfg.drop_duplicates and n_dup:
            sub = sub[~sub[cfg.id_col].duplicated(keep=False)]

    n_before = None
    if cfg.unit_col:
        n_before = len(sub)
        metric_vals = {m: (s.to_binary(sub[m]) if s.is_binary(sub[m]) else pd.to_numeric(sub[m], errors="coerce"))
                       for m in cfg.metrics}
        tmp = pd.DataFrame({cfg.unit_col: sub[cfg.unit_col], "_grp": sub["_grp"], **metric_vals})
        sub = tmp.groupby([cfg.unit_col, "_grp"], as_index=False)[cfg.metrics].agg(cfg.unit_agg)
        sub[cfg.group_col] = sub["_grp"]
    return sub, n_dup, n_mis, exposure_table, n_before


def planned_shares(cfg: Config) -> dict:
    groups = [cfg.control] + list(cfg.treatments)
    if cfg.control_share is None:
        return {g: 1 / len(groups) for g in groups}
    rest = (100 - cfg.control_share) / len(cfg.treatments)
    return {cfg.control: cfg.control_share, **{t: rest for t in cfg.treatments}}


def spend_cap(values: pd.Series, q: float) -> float:
    """Cap for extreme values: a percentile of the non-zero values (zero-heavy metrics like spend
    would otherwise be capped at 0). Computed once over all groups so every variant uses the same cap."""
    v = pd.to_numeric(values, errors="coerce").dropna()
    nonzero = v[v > 0]
    return float((nonzero if len(nonzero) else v).quantile(q))


def _test(metric: str, a: pd.Series, b: pd.Series, cfg: Config, cap: float | None = None):
    if s.is_binary(a) and s.is_binary(b) and a.dropna().isin([0, 1, True, False]).all():
        a, b = s.to_binary(a).dropna().to_numpy(), s.to_binary(b).dropna().to_numpy()
        r = s.binary_test(metric, int(a.sum()), len(a), int(b.sum()), len(b), alpha=cfg.alpha)
        return r, s.bootstrap_rate_diff(a, b, n_boot=cfg.n_boot)
    a = pd.to_numeric(a, errors="coerce")
    b = pd.to_numeric(b, errors="coerce")
    if cfg.winsor is not None and not cfg.unit_col:
        if cap is None:
            cap = spend_cap(pd.concat([a, b]), cfg.winsor)
        a, b = a.clip(upper=cap), b.clip(upper=cap)
    return s.continuous_test(metric, a.dropna().to_numpy(), b.dropna().to_numpy(), alpha=cfg.alpha, n_boot=cfg.n_boot)


def run(df: pd.DataFrame, cfg: Config) -> Analysis:
    sub, n_dup, n_mis, exp_tab, n_before = prepare(df, cfg)
    groups = [cfg.control] + list(cfg.treatments)
    counts = sub["_grp"].value_counts().reindex(groups).fillna(0).astype(int).to_dict()
    srm = s.srm_test(counts, planned_shares(cfg))

    ctrl = sub[sub["_grp"] == cfg.control]
    caps = {m: spend_cap(sub[m], cfg.winsor) for m in cfg.metrics} if cfg.winsor is not None else {}
    results, boots = {}, {}
    for t in cfg.treatments:
        trt = sub[sub["_grp"] == t]
        results[t] = []
        for m in cfg.metrics:
            r, boots[(t, m)] = _test(m, ctrl[m], trt[m], cfg, caps.get(m))
            results[t].append(r)

    flat = [r for t in cfg.treatments for r in results[t]]
    for r, p_adj in zip(flat, s.holm_adjust([r.p_value for r in flat])):
        r.p_value_adjusted = p_adj
        r.significant = p_adj < cfg.alpha

    hib = {m: m not in cfg.lower_better for m in cfg.metrics}
    no_srm = s.SRMResult({}, {}, 0.0, 1.0, srm.threshold, False)
    per_variant = {t: s.recommend(results[t], cfg.primary, cfg.guardrails, no_srm, hib) for t in cfg.treatments}
    primary = {t: next(r for r in results[t] if r.metric == cfg.primary) for t in cfg.treatments}
    decision = s.combine_decisions(per_variant, primary, srm.mismatch, srm.p_value)
    return Analysis(sub, counts, srm, results, boots, per_variant, decision, n_dup, n_mis, exp_tab, n_before)
