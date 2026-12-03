# Winnipeg Substance Use & Naloxone: Where, When and How Much Is Needed

An end-to-end analysis of substance-use incidents and naloxone administrations in Winnipeg: cleaned in PostgreSQL, explored in SQL, presented in a 7-page Power BI dashboard, and extended with a 12-month statistical forecast in Python.

## The problem

Emergency and harm-reduction planners have to decide **where to put limited naloxone supplies and when to be ready for surges**. This project asks:

1. Which substances drive incidents, and which are growing?
2. Where are incidents and naloxone use concentrated?
3. When do surges happen?
4. How much naloxone is likely to be needed in the next 12 months, and in which neighbourhoods?

**Intended audience:** city health and emergency planners, and harm-reduction organizations.

## Data

Two open datasets from the [City of Winnipeg Open Data Portal](https://data.winnipeg.ca):

- https://data.winnipeg.ca/d/6x82-bz5y
- https://data.winnipeg.ca/d/qd6b-q49i

| Dataset | Content | Scale |
|---|---|---|
| Substance Use | One row per patient incident: date, age, gender, substance, ward, neighbourhood | 109,049 incidents, Jan 2011 to Mar 2026 |
| Naloxone Administrations | One row per naloxone incident with number of doses | about 46K doses in total |

**Data problems found and handled:**
- About **9% of incidents have no neighbourhood** and are labelled "Unmapped".
- `incident_number` is **not unique**, so I used a surrogate key.
- Dates were stored as **text in two different formats** and were standardised.
- Only about half of incident numbers appear in both tables, so the tables are **analysed separately, not joined**.
- Five neighbourhood IDs are spelled differently across the two tables, so all joins and map matching use **`neighbourhood_id`**, not the name.

## Approach

1. **PostgreSQL:** load raw tables (`substance_use_raw`, `naloxone_raw`), clean and standardise, and create analysis views.
2. **SQL analysis:** trends, substance mix, neighbourhood rankings, and a rolling 30-day z-score to find spike days.
3. **Power BI:** a 7-page dashboard on top of the Postgres views and tables.
4. **Python forecast** (`python/forecast.py`): reads the raw tables and writes forecast tables back to Postgres for Power BI.

## Key findings

- **Alcohol is two thirds of incidents** (66%), followed by opioids (15%) and crystal meth (13%). Cocaine and marijuana are 3% each.
- **The drug mix has shifted.** Opioids rose from 13% of non-alcohol drug incidents in 2011 to 63% in 2025, while crystal meth peaked at 62% in 2019 and is now 25%.
- **Incidents are concentrated.** The top 5 neighbourhoods account for 28% of mapped incidents and the top 10 for 42%. Incidents are highest in South Portage, while naloxone use is highest in William Whyte, South Point Douglas and Spence, which suggests the type of incident differs by area.
- **Who:** adults aged 25 to 44 make up about half of incidents, and men about 63% of incidents with a known gender.
- **Spikes are rare and short.** About 2% of days are flagged, typically as one- to three-day surges.
- **Forecast:** opioid incidents are forecast to rise about **12%** over the next 12 months, the only substance forecast to grow. Naloxone use is forecast at about **7,720 doses** (up about 6% from 7,310), with William Whyte, Logan-C.P.R. and South Point Douglas needing the most.

## Dashboard pages

| Page | Title | What it shows |
|---|---|---|
| 1 | Overview | Totals, substance mix, yearly trend, naloxone by year |
| 2 | Who | Age and gender profile |
| 3 | Where | Neighbourhood map and rankings |
| 4 | When | Daily naloxone doses with spike days (drill from year to day) |
| 5 | What's changing | Substance mix over time and naloxone trend |
| 6 | Forecast | 12-month outlook for opioids, naloxone and neighbourhoods |
| 7 | Action table | Neighbourhoods ranked by forecast naloxone need |

A PDF export of the report is in [powerbi/substance_abuse_dashboard.pdf](powerbi/substance_abuse_dashboard.pdf).

## Spike method

For each day, doses are compared with the average of the **previous 30 days**. A day is a spike if it is at least **3 standard deviations above that average** and has **at least 10 doses**. A rolling window keeps busy seasons from triggering the flag.

## Forecast method

This is **statistical time-series forecasting**, not machine learning.

- Each citywide monthly series is forecast as a **50/50 blend** of exponential smoothing (ETS with damped trend and yearly seasonality) and the average of the last 12 months. The blend was the most reliable option in a 3-fold backtest.
- Prediction ranges are widened by 1.5× after the backtest showed the default ranges were too narrow.
- Neighbourhood figures split the citywide forecast by each area's **share of the last 24 months** (top-down), because single neighbourhoods are too sparse to model alone.
- Accuracy is checked against a "same month last year" baseline in the `fc_accuracy` table.

## How to run it

1. Create a PostgreSQL database and import the two datasets into `substance_use_raw` and `naloxone_raw`.
2. Run the SQL script in `sql/` to clean the data and create the views.
3. Install the Python packages and set the connection string in `python/forecast.py`:
   ```
   python -m pip install -r requirements.txt
   ```
   ```python
   DB_URL = "postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/your_database"
   ```
4. Run the forecast. It writes `fc_monthly`, `fc_substance`, `fc_neighbourhood`, `fc_substance_neighbourhood` and `fc_accuracy`, and the same tables as CSV files:
   ```
   python python/forecast.py
   ```
5. Connect Power BI to PostgreSQL and load the views and `fc_*` tables.

Set `WRITE_TO_DB = False` in the script to produce CSV files only.

## Limitations

- **Incidents are records, not people**, and naloxone doses are not the same thing as overdoses.
- **The neighbourhood split lags sudden surges**, because it uses a 24-month share. Treat the upper estimate as the planning figure for fast-rising areas.
- **The forecast holds the recent level flat** after the first year, and the ranges are approximate. If the recent rise in naloxone use continues, the forecast will understate it.
- About 9% of records have no neighbourhood, and the most recent year is incomplete.
- These are associations in public data and do not show causes.

## Next steps

- Test whether extreme temperatures are associated with naloxone use, comparing within each season.
- Refresh the data automatically from the City's open data API.

## Tools

PostgreSQL (Docker), SQL, Power BI, Python (pandas, statsmodels, SQLAlchemy).

## Author

**SAGARIKA KHOSLA**, data analyst based in Winnipeg · [LinkedIn](https://www.linkedin.com/in/sagarikakhosla8)

Data: City of Winnipeg Open Data Portal, used under the City's open data licence.
