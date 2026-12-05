# A/B Testing Toolkit

**Live app:** https://ab-testing-toolkit-cem.streamlit.app/

A Streamlit app for the whole life of an A/B test: how many users it needs, whether it ran correctly,
what the result is, and whether to ship. Built by Cem Turkel.

## Pages

**Plan a test** (no data needed)
Sample size and test duration for a rate or an average, any number of variants and any traffic split.
An interactive chart shows how the required sample grows as the effect you want to detect shrinks, the
formula is shown step by step, and the plan (with hypothesis) downloads as a one-page PDF. A short simulation shows
why checking results every day and stopping early produces false winners.

**E-mail campaign case study** (real data, 64,000 customers)
Customers were randomly sent a men's merchandise e-mail, a women's merchandise e-mail, or no e-mail.
- *The original test*: the question, data checks (sample ratio mismatch, test power), results for visits,
  purchases and spend, the recommendation and its business impact, and what to test next.
- *Design your own test*: pick the audience (area, channel, new vs existing customers, past spend), what to
  compare and what to measure; see whether the audience is big enough, then what the data says.

**Analyze your own data**
Upload a CSV with one row per user: group column plus outcome columns. The app checks the split, removes
duplicate users and users who saw the wrong version, tests every metric (z-test for rates, Welch's t-test
with bootstrap confidence intervals for averages, Holm correction across metrics and variants) and gives a
ship / do-not-ship recommendation based on a primary metric and guardrails. For every metric it also says
whether the test was big enough, and how to read the result if it was not.

## Run it on your computer

You need Python 3.10 or newer.

```bash
# 1. Download the project
git clone https://github.com/turkelc/ab-testing-toolkit.git
cd ab-testing-toolkit

# 2. (Optional) create a separate environment so the packages do not clash with other projects
python3 -m venv .venv
source .venv/bin/activate          # on Windows: .venv\Scripts\activate

# 3. Install the packages
pip install -r requirements.txt

# 4. Start the app
streamlit run app.py
```

The app opens in your browser at `http://localhost:8501`. Stop it with `Ctrl + C` in the terminal.

## Tableau version

The planner and the e-mail case study are also being rebuilt as Tableau Public dashboards. The `tableau/`
folder has the data files, a step-by-step build guide with every calculated field, and a script that checks
the Tableau formulas against this app (they match to 4 decimal places).

## Data

`sample_data/hillstrom_email.csv`: Kevin Hillstrom, *MineThatData E-Mail Analytics and Data Mining Challenge* (2008).

## Files

- `app.py`: Streamlit interface
- `analysis.py`: experiment analysis and data-quality rules
- `abstats.py`: statistics (tests, confidence intervals, power, SRM, peeking simulation, recommendation)
- `ui_common.py`: help texts and the results table
- `plan_pdf.py`: the downloadable PDF test plan
- `tableau/`: data, build guide and formula check for the Tableau dashboards
