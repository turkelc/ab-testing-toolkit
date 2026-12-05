# Tableau version: build guide

This builds two Tableau Public dashboards that mirror the first two pages of the Streamlit app:

1. **Plan a test**: sample size, test duration and the sample-size curve.
2. **E-mail case study**: the Hillstrom test with audience filters, a choice of control, primary and guardrail
   metrics, confidence-interval bars, the detectable change and a ship / don't-ship recommendation.

Every formula below was checked against the Streamlit app with `verify_tableau_formulas.py`. On the original
test and on two filtered audiences, all % changes, confidence intervals, detectable changes, recommendations
and SRM p-values match to 4 decimal places; the planner matches on 7 input sets and on all 60 curve points.

Works in Tableau Public Desktop and in Tableau Public's web editor. About 1.5–2 hours the first time.

## Files

| File | What it is |
|---|---|
| `hillstrom_long.csv` | 64,000 customers × 3 metrics = 192,000 rows: `customer_id, segment, zip_code, channel, newbie, history_segment, metric, value` |
| `plan_scaffold.csv` | The numbers 1–60 (`step`), only used to draw the planner curve |
| `make_tableau_data.py` | Rebuilds both CSVs from `sample_data/hillstrom_email.csv` |
| `verify_tableau_formulas.py` | Re-runs every formula in Python and compares it with the app |

The data is in "long" form (one row per customer and metric) so one set of formulas covers visit,
conversion and spend.

## Conventions

- Copy formulas exactly. Field and parameter names must match, including capitals and spaces.
- `[Metric]`, `[Segment]`, `[Value]` etc. are CSV columns; everything else is created below.
- Percent fields: right-click → Default Properties → Number Format → Percentage. Use the custom format
  `+0%;-0%;0%` for changes so they always show a sign.

---

# Part A: E-mail case study

## A1. Connect

Connect to `hillstrom_long.csv`. Check that `Value` is a **decimal** number (Number (decimal), not whole: a whole-number type silently drops every spend value with cents) and `Newbie` is text. Tableau marks
`Zip Code` as a map field: right-click it → Geographic Role → None.

## A2. Parameters

Create these (right-click in the Data pane → Create Parameter). For lists, enter the value on the left and the
display name on the right.

| Name | Type | Values (display name) | Default |
|---|---|---|---|
| `Control group` | String, list | No E-Mail, Mens E-Mail, Womens E-Mail | No E-Mail |
| `Metric shown` | String, list | visit (Visited the site), conversion (Bought), spend (Spend per customer) | visit |
| `Primary metric` | String, list | visit, conversion, spend (same display names) | visit |
| `Guardrail metric` | String, list | none (No guardrail), visit, conversion, spend | none |
| `Significance level` | Float, list | 0.01 (1%), 0.05 (5%), 0.1 (10%) | 0.05 |
| `Smallest change worth detecting` | Float, range 1–100, step 1 | (enter as %) | 10 |

## A3. Calculated fields

Create them in this order (later ones use earlier ones).

**Basics**

```
// z alpha
IF [Significance level] < 0.02 THEN 2.5758293
ELSEIF [Significance level] < 0.07 THEN 1.959964
ELSE 1.6448536 END
```
```
// Spend cap   (99th percentile of non-zero spend in the selected audience, same as the app)
{FIXED : PERCENTILE(IIF([Metric] = "spend" AND [Value] > 0, [Value], NULL), 0.99)}
```
```
// Value capped   (spend capped, visit and conversion unchanged)
IIF([Metric] = "spend", MIN([Value], [Spend cap]), [Value])
```
```
// Is control
[Segment] = [Control group]
```

**Per group** (one value per segment and metric)

```
// Group n
{FIXED [Segment], [Metric] : COUNT([Value capped])}
```
```
// Group mean
{FIXED [Segment], [Metric] : AVG([Value capped])}
```
```
// Group var   (population variance for 0/1 metrics, sample variance for spend, as in the app)
{FIXED [Segment], [Metric] : IIF(MIN([Metric]) = "spend", VAR([Value capped]), VARP([Value capped]))}
```

**Control** (one value per metric)

```
// Control n
{FIXED [Metric] : COUNT(IIF([Segment] = [Control group], [Value capped], NULL))}
```
```
// Control mean
{FIXED [Metric] : AVG(IIF([Segment] = [Control group], [Value capped], NULL))}
```
```
// Control var
{FIXED [Metric] : IIF(MIN([Metric]) = "spend",
    VAR(IIF([Segment] = [Control group], [Value capped], NULL)),
    VARP(IIF([Segment] = [Control group], [Value capped], NULL)))}
```

**Comparison with control**

```
// Diff %
[Group mean] / [Control mean] - 1
```
```
// SE log ratio
SQRT([Control var] / ([Control n] * [Control mean]^2) + [Group var] / ([Group n] * [Group mean]^2))
```
```
// CI low %
IF NOT [Is control] AND [Group mean] > 0 AND [Control mean] > 0
THEN EXP(LN([Group mean] / [Control mean]) - [z alpha] * [SE log ratio]) - 1 END
```
```
// CI high %
IF NOT [Is control] AND [Group mean] > 0 AND [Control mean] > 0
THEN EXP(LN([Group mean] / [Control mean]) + [z alpha] * [SE log ratio]) - 1 END
```
```
// Detectable change %   (smallest change the test could reliably detect, 80% power; depends on the metric)
IF NOT [Is control] THEN
  ([z alpha] + 0.8416212)
  * IIF([Metric] = "spend", SQRT(([Control var] + [Group var]) / 2), SQRT([Control var]))
  * SQRT(1 / [Control n] + 1 / [Group n]) / [Control mean]
END
```
```
// Result
IF [Is control] THEN "Control"
ELSEIF [CI low %] > 0 THEN IIF([CI high %] - [CI low %] > ABS([Diff %]), "Better, size uncertain", "Better")
ELSEIF [CI high %] < 0 THEN IIF([CI high %] - [CI low %] > ABS([Diff %]), "Worse, size uncertain", "Worse")
ELSE "No clear difference" END
```
```
// Big enough?
IF NOT [Is control] THEN
  IIF([Detectable change %] <= [Smallest change worth detecting] / 100, "Yes",
      "No: only changes above " + STR(ROUND([Detectable change %] * 100, 0)) + "% are detectable")
END
```

**Display helpers** (aggregates, used only on the Results sheet)

```
// Rate or average
IF MIN([Metric]) = "spend" THEN "$" + STR(ROUND(MIN([Group mean]), 2))
ELSE STR(ROUND(MIN([Group mean]) * 100, 2)) + "%" END
```
```
// CI width
MIN([CI high %]) - MIN([CI low %])
```
```
// CI label
IF NOT ISNULL(MIN([CI low %])) THEN
  STR(ROUND(MIN([CI low %]) * 100, 0)) + "% to " + STR(ROUND(MIN([CI high %]) * 100, 0)) + "%" END
```
```
// Axis edge   (keeps zero in the middle of the bar chart)
WINDOW_MAX(MAX(MAX(ABS([CI low %]), ABS([CI high %])))) * 1.1
```
```
// Axis edge negative
-[Axis edge]
```

**Recommendation** (same rules as the app)

```
// Primary low
{FIXED [Segment] : MAX(IIF([Metric] = [Primary metric], [CI low %], NULL))}
```
```
// Primary high
{FIXED [Segment] : MAX(IIF([Metric] = [Primary metric], [CI high %], NULL))}
```
```
// Primary diff %
{FIXED [Segment] : MAX(IIF([Metric] = [Primary metric], [Diff %], NULL))}
```
```
// Guardrail hurt
{FIXED [Segment] : MAX(IIF([Metric] = [Guardrail metric] AND [CI high %] < 0, 1, 0))}
```
```
// Variant verdict
IF [Is control] THEN NULL
ELSEIF [Primary low] > 0 AND [Guardrail hurt] = 0 THEN "Ship"
ELSEIF [Primary high] < 0 THEN "Do not ship"
ELSEIF [Primary low] > 0 THEN "Trade-off: decide"
ELSEIF [Guardrail hurt] = 1 THEN "Do not ship"
ELSE "Inconclusive" END
```
```
// Best lift
{FIXED : MAX(IIF([Variant verdict] = "Ship", [Primary diff %], NULL))}
```
```
// Best variant
{FIXED : MAX(IIF([Variant verdict] = "Ship" AND [Primary diff %] = [Best lift], [Segment], NULL))}
```
```
// Recommendation
IF NOT ISNULL([Best variant]) THEN "Ship " + [Best variant]
ELSEIF {FIXED : MAX(IIF([Variant verdict] = "Trade-off: decide", 1, 0))} = 1 THEN "Trade-off: decide"
ELSEIF {FIXED : MAX(IIF([Variant verdict] = "Do not ship", 1, 0))} = 1 THEN "Keep control"
ELSE "Inconclusive" END
```
```
// Recommendation reason
IF NOT ISNULL([Best variant]) THEN
  [Best variant] + " has the largest significant improvement in " + [Primary metric] + " ("
  + STR(ROUND([Best lift] * 100, 0)) + "%)"
  + IIF([Guardrail metric] = "none", ".", " and " + [Guardrail metric] + " did not get worse.")
ELSEIF [Recommendation] = "Keep control" THEN "No variant beat control, and at least one was significantly worse."
ELSEIF [Recommendation] = "Trade-off: decide" THEN "A variant improved " + [Primary metric] + " but hurt " + [Guardrail metric] + "."
ELSE "No variant showed a significant change in " + [Primary metric] + ". A smaller real effect may still exist."
END
```

**Health check** (sample ratio mismatch: planned split is 1/3 per group; with 3 groups the chi-square p-value
is exactly `EXP(-chi2 / 2)`)

```
// N customers
{FIXED : SUM(IIF([Metric] = "visit", 1, 0))}
```
```
// SRM p
EXP(-(({FIXED : SUM(IIF([Metric] = "visit", [Group n], 0))} * 3 / [N customers]) - [N customers]) / 2)
```
```
// Health check
IIF([SRM p] < 0.001,
    "Warning: the groups are not split as planned (SRM p = " + STR(ROUND([SRM p], 4)) + "). Do not trust the results.",
    "The groups are split as planned (SRM p = " + STR(ROUND([SRM p], 2)) + "), so they are comparable.")
```

## A4. Filters (do this before building sheets)

On the first sheet, drag `zip_code`, `channel`, `newbie` and `history_segment` to Filters (All selected), then
right-click each one → **Add to Context**. Then right-click each → **Apply to Worksheets → All Using This Data
Source**. Context matters: the FIXED formulas only see the filtered audience when the filters are in context.

Create one more field and use it as a filter (keep only **True**) on the Results and Power note sheets.
Do **not** put it in context.

```
// Show metric
[Metric] = [Metric shown]
```

## A5. Sheets

**Results** (one sheet: a table with the confidence-interval bars on the right, so the rows always line up)
- Rows, in this order: `segment`, `MIN(Group n)`, `Rate or average`, `MIN(Diff %)`,
  `MIN(Detectable change %)`, `Result`, `Big enough?`. Right-click each `MIN(...)` pill → **Discrete**, so it
  shows as a table column. Rename the headers: Users, Rate / average, Change, Detectable, Result, Big enough?
- Number formats: Users `#,##0`; Change `+0%;-0%;0%`; Detectable custom `±0%`.
- Columns: `MIN(CI low %)`. Mark type: **Gantt Bar**. Size: `CI width`. Label: `CI label`.
- Colour: `Result` (Better = green, Better, size uncertain = light green, Worse = red, No clear difference = grey).
- Reference lines on the axis: one at constant 0 (solid, dark), one at `Axis edge` and one at
  `Axis edge negative` (both with no line and no label; they only keep zero in the centre). If the dialog does
  not list `Axis edge`, drag it to Detail first.
- Filter: `Show metric` = True. Sort `segment` manually so the control comes first.
- Axis title: "Change vs control (confidence interval)". The control row has no bar.

**Recommendation banner**
- Text sheet. Put `Recommendation` and `Recommendation reason` on Text (as ATTR). Colour by `Recommendation`
  (Ship… = green, Keep control = red, Trade-off = orange, Inconclusive = grey).

**Health check**
- Text sheet with `Health check` on Text.

**Power note** (below the results)
```
// Power note
"Was the test big enough for " + [Metric shown] + "? With these group sizes it could reliably detect a change of about "
+ STR(ROUND({FIXED [Metric] : MAX([Detectable change %])} * 100, 0)) + "% or more. "
+ "'No clear difference' is not the same as 'no difference'; 'size uncertain' means the estimate is likely overstated."
```
Text sheet with `ATTR(Power note)` on Text and `Show metric` = True as a filter.

## A6. Dashboard

Size: Automatic or 1300 × 900.
1. Title: "E-mail campaign case study" and a line: "Real data: 64,000 customers of an online retailer.
   One third got a men's e-mail, one third a women's e-mail, one third nothing."
2. Recommendation banner across the top, health check under it.
3. Left column: the four filters, then the parameter controls (Control group, Metric shown, Primary metric,
   Guardrail metric, Significance level, Smallest change worth detecting).
4. Main area: the Results sheet, power note below.
5. Caption under the bars: "Confidence interval: the range the true % change is likely in. If the bar crosses
   zero, the change could be positive or negative, so it is not significant."

---

# Part B: Plan a test

## B1. Connect

Add a second data source: `plan_scaffold.csv` (one column, `step`, 1–60).

## B2. Parameters

| Name | Type | Values | Default |
|---|---|---|---|
| `Plan metric type` | String, list | A rate, An average | A rate |
| `Today's rate (%)` | Float, range 0.1–99.9 | | 10 |
| `Today's average` | Float, range 0.01–1,000,000 | | 20 |
| `Standard deviation` | Float, range 0.01–1,000,000 | | 40 |
| `Smallest change (% of today)` | Float, range 0.5–200 | | 5 |
| `Plan alpha` | Float, list | 0.01, 0.05, 0.1 | 0.05 |
| `Plan power` | Float, list | 0.7, 0.8, 0.9, 0.95 | 0.8 |
| `Number of variants` | Integer, range 1–4 | | 1 |
| `Control share (%)` | Integer, range 10–90, step 5 | | 50 |
| `Users per day` | Integer, range 1–100,000,000 | | 5000 |
| `If we` | String | | change the subject line to include the customer's name |
| `Then` | String | | the open rate |
| `Will` | String | | increase by 5% |
| `Because` | String | | personal subject lines stand out in a full inbox |

Set the number format of the percentage parameters to whole numbers (no decimals), as in the app.

## B3. Calculated fields (on `plan_scaffold`)

```
// P z alpha
IF [Plan alpha] < 0.02 THEN 2.5758293 ELSEIF [Plan alpha] < 0.07 THEN 1.959964 ELSE 1.6448536 END
```
```
// P z power
IF [Plan power] < 0.75 THEN 0.5244005 ELSEIF [Plan power] < 0.85 THEN 0.8416212
ELSEIF [Plan power] < 0.92 THEN 1.2815516 ELSE 1.6448536 END
```
```
// P ratio   (variant users per control user; equal split when there are several variants)
IIF([Number of variants] = 1, (100 - [Control share (%)]) / [Control share (%)], 1)
```
```
// P baseline
IIF([Plan metric type] = "A rate", [Today's rate (%)] / 100, [Today's average])
```
```
// P effect
[P baseline] * [Smallest change (% of today)] / 100
```
```
// P n raw
IF [Plan metric type] = "A rate" THEN
  ([P z alpha] + [P z power])^2
  * ([P baseline] * (1 - [P baseline]) + ([P baseline] + [P effect]) * (1 - [P baseline] - [P effect]) / [P ratio])
  / [P effect]^2
ELSE
  ([P z alpha] + [P z power])^2 * [Standard deviation]^2 * (1 + 1 / [P ratio]) / [P effect]^2
END
```
```
// P users control
CEILING([P n raw])
```
```
// P users variant
CEILING([P n raw] * [P ratio])
```
```
// P users total
[P users control] + [P users variant] * [Number of variants]
```
```
// P days
CEILING([P users total] / [Users per day])
```
```
// P weeks
CEILING([P days] / 7)
```
```
// P check
IIF([Plan metric type] = "A rate" AND [P baseline] + [P effect] >= 1,
    "Today's rate plus the change must stay below 100%.", "")
```
```
// P summary
"To detect a move from "
+ IIF([Plan metric type] = "A rate",
      STR(ROUND([P baseline] * 100, 2)) + "% to " + STR(ROUND(([P baseline] + [P effect]) * 100, 2)) + "%",
      STR(ROUND([P baseline], 2)) + " to " + STR(ROUND([P baseline] + [P effect], 2)))
+ ", you need " + STR([P days]) + " days of traffic. Run it for " + STR([P weeks] * 7) + " days ("
+ STR([P weeks]) + " full week" + IIF([P weeks] > 1, "s", "") + ") so every weekday is equally represented, "
+ "and read the result once, at the end."
```
```
// P hypothesis
"If we " + [If we] + ", then " + [Then] + " will " + [Will] + ", because " + [Because] + "."
```

**Curve** (same range as the app: from change ÷ 2.5 to change × 3, 60 points)

```
// P curve change %
MAX(0.5, [Smallest change (% of today)] / 2.5)
+ ([step] - 1) * ([Smallest change (% of today)] * 3 - MAX(0.5, [Smallest change (% of today)] / 2.5)) / 59
```
```
// P curve users per group
CEILING(
IF [Plan metric type] = "A rate" THEN
  ([P z alpha] + [P z power])^2
  * ([P baseline] * (1 - [P baseline])
     + ([P baseline] * (1 + [P curve change %] / 100)) * (1 - [P baseline] * (1 + [P curve change %] / 100)) / [P ratio])
  / ([P baseline] * [P curve change %] / 100)^2
ELSE
  ([P z alpha] + [P z power])^2 * [Standard deviation]^2 * (1 + 1 / [P ratio]) / ([P baseline] * [P curve change %] / 100)^2
END)
```

## B4. Sheets

- **KPI tiles** (four small text sheets): `MIN(P users control)` "Users per group" (when the split is not
  50/50, show `MIN(P users control)` and `MIN(P users variant)`), `MIN(P users total)` "Users in total",
  `MIN(P days)` "Traffic needed (days)", `MIN(P weeks)` "Run the test for (weeks)". Large font, number format
  with thousands separator.
- **Summary**: text sheet with `ATTR(P summary)` and `ATTR(P check)` (red).
- **Hypothesis**: text sheet with `ATTR(P hypothesis)`, grey background.
- **Curve**: `step` on Detail, `MIN(P curve change %)` on Columns, `MIN(P curve users per group)` on Rows,
  mark type Line, Path: `step`. Reference line on the x-axis at the parameter
  `Smallest change (% of today)` labelled "Your plan". Axis titles: "Smallest change worth detecting (%)" and
  "Users per group". Tooltip: "Detect a <change>% change with <users> users per group".

## B5. Dashboard

1. Title "Plan an A/B test" and the line "How many users does the test need, and how long should it run?"
2. Left: parameter controls in the same order as the app. Show `Today's rate (%)` or `Today's average` +
   `Standard deviation` depending on the metric type (put them in containers and use
   Dashboard → Show/Hide, or just label them clearly).
3. Right: the four KPI tiles in a 2 × 2 grid, the summary, the curve, the hypothesis box.
4. A text box at the bottom: "Want to see why checking the result every day is a problem? Try the
   peeking simulation in the interactive app: https://ab-testing-toolkit-cem.streamlit.app/"

Add navigation buttons (Dashboard → Navigation) between the two dashboards, with "Plan a test" first.

---

# Part C: Check your numbers

With the default settings you should see:

| Where | Expected |
|---|---|
| Plan a test (rate 10%, change 5%, alpha 5%, power 80%, 1 variant, 50/50, 5,000/day) | 57,760 per group · 115,520 total · 24 days · 4 weeks |
| Same, metric type "An average" (20, SD 40) | 25,117 per group · 50,234 total · 11 days · 2 weeks |
| Case study, recommendation | Ship Mens E-Mail · SRM p = 0.9 |
| Visit, Mens / Womens | +72% (CI +64% to +81%) / +43% (CI +36% to +50%) · detectable ±8% |
| Conversion, Mens / Womens | +119% (CI +77% to +171%) / +54% (CI +23% to +94%) · detectable ±36% |
| Spend, Mens / Womens | +118% (CI +63% to +192%) / +65% (CI +22% to +124%) · detectable ±62% / ±56% |
| Filter channel = Web, zip = Urban; control = Mens E-Mail; primary = conversion; guardrail = spend | Keep control |

If something is off, the most common causes are: an audience filter not in context, `Show metric` in context, or a
typo in a parameter name.

# Part D: Publish

File → Save to Tableau Public. Then add the link to the repository README and to the About box on GitHub.

# What is different from the Streamlit app

- **Significance** is read from the confidence interval (does it exclude zero?). The app also applies a Holm
  correction across all metrics and variants. On the checked cases this changes nothing, but on a borderline
  result the app can be stricter.
- **No p-values and no bootstrap.** Spend uses the same normal-approximation interval the app shows in its table.
- **Not included:** uploading your own data and the peeking simulation (Tableau cannot run simulations).
  The dashboard links to the Streamlit app for both.
