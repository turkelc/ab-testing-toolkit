"""Build the data files used by the Tableau workbook.

hillstrom_long.csv : one row per customer and metric (visit, conversion, spend).
                     Spend is left as it is; the workbook caps it (99th percentile of non-zero spend
                     in the selected audience), the same way the Streamlit app does.
plan_scaffold.csv  : the numbers 1 to 60, used to draw the sample-size curve on the planner dashboard.

Run from the repository root:  python tableau/make_tableau_data.py
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent

df = pd.read_csv(ROOT / "sample_data" / "hillstrom_email.csv")
df.insert(0, "customer_id", range(1, len(df) + 1))

long = df.melt(id_vars=["customer_id", "segment", "zip_code", "channel", "newbie", "history_segment"],
               value_vars=["visit", "conversion", "spend"], var_name="metric", value_name="value")
long["newbie"] = long["newbie"].map({1: "New customer", 0: "Existing customer"})
long.to_csv(OUT / "hillstrom_long.csv", index=False, float_format="%.2f")
pd.DataFrame({"step": range(1, 61)}).to_csv(OUT / "plan_scaffold.csv", index=False)
print(f"hillstrom_long.csv rows: {len(long):,}")
