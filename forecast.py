"""
forecast.py - Page 4 forecasts for the Winnipeg substance use / naloxone project.

Outputs (CSV files, plus Postgres tables that Power BI can read):
  fc_monthly        actual and forecast monthly series, with an 80% interval band
  fc_substance      which substances are forecast to grow or shrink
  fc_neighbourhood  expected drug incidents and naloxone doses per neighbourhood
  fc_accuracy       backtest: how the model did on the last 12 known months

Method (deliberately simple):
  1. Aggregate to monthly counts; drop the last month if the data stops mid-month.
  2. Forecast each citywide series as a 50/50 blend of (a) exponential smoothing (ETS with
     damped trend and monthly seasonality) and (b) the average of the last 12 months.
     The blend was the most reliable option when tested over three holdout years, because
     the series contain step-changes (2020, 2023) that no trend model can predict.
  3. Split the citywide forecast across neighbourhoods using each neighbourhood's share
     of the last 24 months (top-down). Single neighbourhoods are too sparse to model alone.
  4. Backtest over the last three years against a seasonal-naive baseline
     ("same month last year") and report the error and interval coverage.

Requires: pip install pandas numpy statsmodels sqlalchemy psycopg2-binary
Run:      python forecast.py
"""

import warnings

import numpy as np
import pandas as pd
from sqlalchemy import create_engine
from statsmodels.tsa.exponential_smoothing.ets import ETSModel

# ----------------------------- settings -----------------------------
DB_URL = DB_URL = "postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/substance_abuse_winnipeg"
WRITE_TO_DB = True          # also write the result tables back to Postgres

HORIZON = 24                # months to forecast
FOLDS = 3                   # backtest: number of 12-month holdout years
BLEND = 0.5                 # weight on ETS (rest goes to the 12-month average)
WIDEN = 1.5                 # widens the 80% band; calibrated so ~80% of backtest months fall inside
TRAIN_YEARS = 8             # fit on the most recent N years only
SHARE_MONTHS = 24           # window used to split forecasts across neighbourhoods
INTERVAL = 0.20             # 0.20 gives an 80% prediction interval
NON_DRUG = ["Alcohol", "Unknown"]   # left out of the "drug hotspot" series
MIN_BASE = 30               # minimum earlier-year count before a growth % is shown
GROW_PCT = 5.0              # +/- % that counts as growing or declining
SUBSTANCES = ["Alcohol", "Opioids", "Crystal Meth", "Cocaine", "Marijuana"]


# ----------------------------- loading ------------------------------
def load_from_postgres(engine):
    """Monthly counts by substance and neighbourhood, plus the last timestamp in each table."""
    sub = pd.read_sql("""
        SELECT DATE_TRUNC('month', dispatch_ts)::date AS month, substance,
               neighbourhood_id, neighbourhood, COUNT(*) AS n
        FROM substance_use_clean GROUP BY 1, 2, 3, 4""", engine)
    nal = pd.read_sql("""
        SELECT DATE_TRUNC('month', dispatch_ts)::date AS month,
               neighbourhood_id, neighbourhood, SUM(naloxone_admin) AS n
        FROM naloxone_clean GROUP BY 1, 2, 3""", engine)
    sub_last = pd.read_sql("SELECT MAX(dispatch_ts) AS t FROM substance_use_clean", engine)["t"][0]
    nal_last = pd.read_sql("SELECT MAX(dispatch_ts) AS t FROM naloxone_clean", engine)["t"][0]
    for df in (sub, nal):
        df["n"] = df["n"].astype(float)
        df["month"] = pd.to_datetime(df["month"])
    return sub, nal, pd.Timestamp(sub_last), pd.Timestamp(nal_last)


# ------------------------- series preparation -----------------------
def last_full_month(last_ts):
    """First day of the last month that the data covers completely."""
    month = last_ts.to_period("M")
    complete = last_ts.normalize() >= month.end_time.normalize()
    return (month if complete else month - 1).to_timestamp()


def monthly_series(df, end, mask=None):
    """Continuous monthly series ending at `end`, limited to the last TRAIN_YEARS years."""
    d = df if mask is None else df[mask]
    s = d.groupby("month")["n"].sum()
    s = s.reindex(pd.date_range(s.index.min(), end, freq="MS"), fill_value=0.0)
    start = end - pd.DateOffset(years=TRAIN_YEARS) + pd.DateOffset(months=1)
    return s[s.index >= start].astype(float)


# ----------------------------- forecasting --------------------------
def forecast(y, h):
    """Blend of ETS (damped trend + seasonality) and the 12-month average, with an interval."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            res = ETSModel(y, error="add", trend="add", damped_trend=True,
                           seasonal="add", seasonal_periods=12).fit(disp=False)
        except Exception:   # fall back to a flat level if the seasonal model cannot be fitted
            res = ETSModel(y, error="add").fit(disp=False)
        fr = res.get_prediction(start=len(y), end=len(y) + h - 1).summary_frame(alpha=INTERVAL)

    ets = fr["mean"].values
    blend = BLEND * ets + (1 - BLEND) * y.iloc[-12:].mean()
    out = pd.DataFrame({"value": blend,
                        "lower": blend - WIDEN * (ets - fr["pi_lower"].values),
                        "upper": blend + WIDEN * (fr["pi_upper"].values - ets)},
                       index=pd.date_range(y.index[-1] + pd.DateOffset(months=1),
                                           periods=h, freq="MS")).clip(lower=0)
    return out, "Blend: ETS + 12-month average"


def backtest(y):
    """Roll back FOLDS years: forecast each 12-month block from the data before it."""
    rows = []
    for k in range(1, FOLDS + 1):
        train, test = y.iloc[:len(y) - 12 * k], y.iloc[len(y) - 12 * k:len(y) - 12 * (k - 1)]
        fc, _ = forecast(train, 12)
        rows.append({
            "mae": np.mean(np.abs(test.values - fc["value"].values)),
            "mae_naive": np.mean(np.abs(test.values - train.iloc[-12:].values)),
            "annual_err": abs(fc["value"].sum() - test.sum()) / max(test.sum(), 1e-9),
            "covered": np.mean((test.values >= fc["lower"].values) & (test.values <= fc["upper"].values)),
        })
    r = pd.DataFrame(rows)
    avg = max(y.iloc[-12 * FOLDS:].mean(), 1e-9)
    return {"model": "Blend: ETS + 12-month average",
            "monthly_error_pct": round(100 * r["mae"].mean() / avg, 1),
            "seasonal_naive_error_pct": round(100 * r["mae_naive"].mean() / avg, 1),
            "annual_total_error_pct": round(100 * r["annual_err"].mean(), 1),
            "interval_coverage_pct": round(100 * r["covered"].mean(), 1),
            "beats_baseline": bool(r["mae"].mean() < r["mae_naive"].mean())}


# ------------------------ neighbourhood allocation ------------------
def by_area(df, end, fc, tag):
    """Split a citywide forecast across neighbourhoods by their recent share."""
    d = df[df["month"] <= end]
    off = pd.DateOffset
    recent = d[d["month"] > end - off(months=SHARE_MONTHS)].groupby("neighbourhood_id")["n"].sum()
    last12 = d[d["month"] > end - off(months=12)].groupby("neighbourhood_id")["n"].sum()
    prior12 = d[(d["month"] <= end - off(months=12)) &
                (d["month"] > end - off(months=24))].groupby("neighbourhood_id")["n"].sum()

    out = pd.DataFrame({"share": recent / recent.sum()})
    out["last12"] = last12
    out["prior12"] = prior12
    out = out.fillna(0.0)
    out["year1"] = out["share"] * fc["value"].iloc[:12].sum()
    out["year2"] = out["share"] * fc["value"].iloc[12:24].sum()
    out["year1_high"] = out["share"] * fc["upper"].iloc[:12].sum()
    out["momentum_pct"] = np.where(out["prior12"] >= MIN_BASE,
                                   100 * (out["last12"] - out["prior12"]) / out["prior12"].replace(0, np.nan),
                                   np.nan)
    out["share"] = 100 * out["share"]
    return out.drop(columns="prior12").add_prefix(f"{tag}_")


# --------------------------------- main -----------------------------
def run(sub, nal, sub_last, nal_last):
    """Build every output table from the monthly frames. Returns a dict of DataFrames."""
    sub_end, nal_end = last_full_month(sub_last), last_full_month(nal_last)
    is_drug = ~sub["substance"].isin(NON_DRUG)

    series = {"Naloxone doses": monthly_series(nal, nal_end),
              "All drugs (excl. alcohol)": monthly_series(sub, sub_end, is_drug)}
    for s in SUBSTANCES:
        series[s] = monthly_series(sub, sub_end, sub["substance"] == s)

    monthly, accuracy, fc = [], [], {}
    for name, y in series.items():
        f, _ = forecast(y, HORIZON)
        fc[name] = f
        monthly.append(pd.DataFrame({"series": name, "month": y.index, "kind": "actual",
                                     "value": y.values, "lower": np.nan, "upper": np.nan}))
        monthly.append(f.reset_index(names="month").assign(series=name, kind="forecast"))
        accuracy.append({"series": name, **backtest(y)})

    rows = []
    for s in SUBSTANCES:
        last12 = series[s].iloc[-12:].sum()
        nxt = fc[s].iloc[:12]
        pct = 100 * (nxt["value"].sum() - last12) / last12 if last12 else np.nan
        rows.append({"substance": s, "last_12m": last12, "next_12m": nxt["value"].sum(),
                     "next_12m_low": nxt["lower"].sum(), "next_12m_high": nxt["upper"].sum(),
                     "pct_change": pct,
                     "outlook": "Growing" if pct >= GROW_PCT
                                else "Declining" if pct <= -GROW_PCT else "Stable"})

    drugs = by_area(sub[is_drug], sub_end, fc["All drugs (excl. alcohol)"], "drug")
    naloxone = by_area(nal, nal_end, fc["Naloxone doses"], "naloxone")
    names = (pd.concat([sub, nal])[["neighbourhood_id", "neighbourhood"]]
             .drop_duplicates("neighbourhood_id").set_index("neighbourhood_id"))
    area = names.join(drugs, how="right").join(naloxone, how="outer").reset_index()
    area["neighbourhood"] = area["neighbourhood"].fillna(
        area["neighbourhood_id"].map(names["neighbourhood"]))
    area = area.fillna({c: 0.0 for c in area.columns if c.startswith(("drug_", "naloxone_"))
                        and not c.endswith("momentum_pct")})
    mapped = area["neighbourhood"] != "Unmapped"
    area["drug_hotspot_rank"] = area.loc[mapped, "drug_year1"].rank(ascending=False, method="first")

    outputs = {
        "fc_monthly": pd.concat(monthly, ignore_index=True),
        "fc_substance": pd.DataFrame(rows),
        "fc_neighbourhood": area.sort_values("drug_hotspot_rank"),
        "fc_accuracy": pd.DataFrame(accuracy),
    }
    for df in outputs.values():
        num = df.select_dtypes("number").columns
        df[num] = df[num].round(1)
    return outputs


def main():
    engine = create_engine(DB_URL)
    outputs = run(*load_from_postgres(engine))
    for name, df in outputs.items():
        df.to_csv(f"{name}.csv", index=False)
        if WRITE_TO_DB:
            df.to_sql(name, engine, if_exists="replace", index=False)
        print(f"saved {name}: {len(df)} rows")

    pd.set_option("display.width", 160, "display.max_columns", 20)
    print("\nBacktest (average over the last 3 years):\n", outputs["fc_accuracy"].to_string(index=False))
    print("\nSubstance outlook (next 12 months vs last 12):\n",
          outputs["fc_substance"].to_string(index=False))
    top = outputs["fc_neighbourhood"].dropna(subset=["drug_hotspot_rank"]).head(10)
    print("\nTop 10 drug hotspots:\n",
          top[["neighbourhood", "drug_last12", "drug_year1", "drug_momentum_pct",
               "naloxone_year1"]].to_string(index=False))


if __name__ == "__main__":
    main()
