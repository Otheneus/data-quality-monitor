# Data-Quality & Reconciliation Monitor — Python, Great Expectations, SQL, Power BI

A daily check of the star schema built in
[supply-chain-kpi-dashboard](https://github.com/Otheneus/supply-chain-kpi-dashboard) (Olist e-commerce
data in PostgreSQL). It runs **99 Great Expectations checks across 9 tables**, compares the warehouse
with the raw source files, writes every result to SQL, and feeds a **Data Health** page in the Power BI
report.

To prove the checks work, `seed-test` copies the warehouse, injects **12 known defects** (orphan keys,
duplicates, nulls, out-of-range values, lost rows, a changed price), and runs the suite on the copy.
**All 12 are caught.** On the clean warehouse every check passes, so there are no false alarms.

| Clean warehouse (`dw`) | Seeded copy (`dw_seeded`) |
|---|---|
| ![Data Health, clean](docs/screenshots/data-health-dw.jpg) | ![Data Health, seeded](docs/screenshots/data-health-seeded.jpg) |

Screenshots of the Data Health page in Power BI Desktop, refreshed from the `dq` results tables.

## What is checked

| Category | Checks | Examples |
|---|---:|---|
| completeness | 26 | primary keys and required foreign keys are never null; all 27 states present |
| uniqueness | 18 | every primary key; natural keys such as `(order_id, line_number)`, `customer_unique_id` |
| referential | 17 | every fact foreign key exists in its dimension (orphan keys), `dim_product → dim_category` |
| validity | 15 | price R$ 0.01–10,000, lead time 0–365 days, review score 1–5, flags in {0, 1}, state centroids inside Brazil |
| volume | 9 | each table's row count within ±20% of the previous run of the same target |
| reconciliation | 8 | warehouse vs raw Olist CSVs: order lines, orders, delivered orders, customers, products, sellers, sum of prices, sum of freight |
| consistency | 6 | delivery not before the order, `is_on_time` set only when delivered, `goods_value` = sum of the order's lines, every order line has a shipment |
| **total** | **99** | on 9 tables, `python -m dqmon catalog` lists them all |

Column rules use GX's built-in expectations (`ExpectColumnValuesToNotBeNull`,
`ExpectCompoundColumnsToBeUnique`, `ExpectColumnValuesToBeBetween`, `ExpectTableRowCountToEqual`,
`ExpectColumnSumToBeBetween`, …). Rules that need a second table, such as orphan keys and cross-table
consistency, use `UnexpectedRowsExpectation` with a SQL query, for example:

```sql
-- fact_orders.product_key.fk_dim_product
SELECT f.* FROM {batch} f
LEFT JOIN dw.dim_product d ON d.product_key = f.product_key
WHERE f.product_key IS NOT NULL AND d.product_key IS NULL
```

**Reconciliation** recomputes the expected numbers from the raw source files with pandas
([`dqmon/source.py`](dqmon/source.py)), without going through the warehouse load. A dropped row,
a duplicated load or a changed value then shows up as a count or sum mismatch, even when every
row-level rule still passes.

## Seeded-defect test

`python -m dqmon seed-test` rebuilds `dw_seeded` from `dw` with `CREATE TABLE AS`, so the copy has no
keys or constraints, as in many real warehouses. It then injects:

| ID | Defect | Rows | Must be caught by |
|---|---|---:|---|
| S01 | order lines pointing at products that don't exist | 5 | orphan-key check |
| S02 | shipments for customers missing from `dim_customer` | 3 | orphan-key check |
| S03 | order lines loaded twice under new surrogate keys | 4 | natural-key uniqueness + row-count reconciliation |
| S04 | `region_key` set to NULL | 6 | not-null check |
| S05 | negative unit prices | 2 | range check |
| S06 | review score 7 on a 1–5 scale | 3 | range check |
| S07 | deliveries dated before the order | 2 | consistency check |
| S08 | 25 shipments lost in the load | 25 | row-count reconciliation + "every line has a shipment" |
| S09 | a customer loaded twice | 1 | natural-key uniqueness + customer reconciliation |
| S10 | on-time flag on undelivered orders | 2 | consistency check |
| S11 | one price changed, counts unchanged | 1 | price-sum reconciliation + `goods_value` consistency |
| S12 | a referenced seller deleted from `dim_seller` | 1 | two orphan-key checks + seller reconciliation |

An issue counts as caught only if **every** check listed for it fails. Result:

```
12/12 seeded issues caught in run 3; 21 checks failed (3 as knock-on effects:
fact_orders.est_unit_cost.lte_price, fact_orders.freight.sum_recon, fact_shipments.delivered.recon)
```

The 18 expected failures map one-to-one to the table above. The 3 knock-on failures are also real:
a negative price falls below the estimated cost, and the duplicated or lost rows shift the freight sum
and the delivered count. `tests/test_monitor.py` asserts both sides: 0 failures on `dw`, 12/12 caught on
`dw_seeded`.

## Results in SQL

`python -m dqmon init` creates schema `dq` ([`sql/dq_schema.sql`](sql/dq_schema.sql)):

| Table / view | Grain |
|---|---|
| `dq.run` | one run of the suite against one target schema: start/end, totals, status, trigger |
| `dq.check_result` | one check in one run: status, offending rows (or the absolute difference for count and sum checks), observed vs expected, a sample of bad rows as JSON, duration |
| `dq.table_profile` | row count per table per run, used as the baseline for the volume checks |
| `dq.seeded_issue` | each injected defect, which checks caught it, caught yes/no |
| `dq.run_report`, `dq.seeded_issue_report`, `dq.latest_result` | views for reporting |

## Power BI Data Health page

The page lives in the dashboard's PBIP project
([`datahealth` page](https://github.com/Otheneus/supply-chain-kpi-dashboard/tree/main/powerbi/SupplyChainKPI.Report/definition/pages/datahealth)).
It loads the `dq` views through the same PostgreSQL connection as the rest of the model, plus 12 DAX
measures that always look at the latest run of the selected target (`Latest Run ID` uses
`ALLSELECTED` on the run table):

* cards: last run, checks run, failed checks (and how many are critical), pass rate, errors, seeded defects caught;
* failed checks by category (latest run), and failed checks per run (history);
* every check with its latest status and flagged-row count, worst first;
* the seeded-defect table with Caught / Missed.

## Run it daily

```powershell
.\scripts\register_daily_task.ps1 -At 06:30      # Windows Task Scheduler, current user
```

The task runs [`scripts/run_daily.ps1`](scripts/run_daily.ps1), which calls
`python -m dqmon run --target dw --triggered-by schedule` and appends to `logs/dqmon.log`. The exit
code is 0 when all checks pass, 1 when one fails and 2 when one errors, so any scheduler or CI job can act
on it. On Linux, a cron line does the same thing:
`30 6 * * * cd /opt/dq && .venv/bin/python -m dqmon run --triggered-by schedule`.

### Alerts

When a run has failures, `dqmon/alert.py` sends them on any channel that is configured. Nothing is
sent until you configure one:

* **Power Automate email.** Create a flow with the trigger *When an HTTP request is received*, add
  *Send an email (V2)* that uses the body's `checks_failed` and `failures` fields, and put the
  trigger URL in `DQ_WEBHOOK_URL`. The monitor POSTs a JSON summary of the failed checks.
* **SMTP.** Set `DQ_SMTP_HOST`, `DQ_SMTP_PORT`, `DQ_SMTP_USER`, `DQ_SMTP_PASSWORD` and `DQ_ALERT_TO`.

## Setup

Needs the warehouse from supply-chain-kpi-dashboard (PostgreSQL database `supplychain`, schema `dw`)
and its raw Olist CSVs.

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:DQ_DB_URL = "postgresql+psycopg://postgres@localhost:5432/supplychain"   # these two are the defaults
$env:DQ_SOURCE_DIR = "..\supply-chain-kpi-dashboard\data\raw"
python -m dqmon init
python -m dqmon run              # 99 checks on dw, about 10 s
python -m dqmon seed-test        # 12 defects into dw_seeded, verify all are caught
python -m pytest tests           # 5 unit tests + 2 live tests (skipped without the warehouse)
```

Windows note: on machines with Smart App Control, freshly downloaded compiled wheels can be blocked.
This project ran with SQLAlchemy built without its C extensions
(`DISABLE_SQLALCHEMY_CEXT=1 pip install --no-binary sqlalchemy "sqlalchemy<2.1"`) and psycopg's pure-Python
driver (`PSYCOPG_IMPL=python`, with PostgreSQL's `bin` folder on `PATH` for libpq). `scripts/run_daily.ps1`
sets both.

## Layout

| Path | What |
|---|---|
| `dqmon/suite.py` | the 99 checks: category, severity, GX expectation |
| `dqmon/runner.py` | runs the suite with GX against one schema, stores results |
| `dqmon/source.py` | source-side profile from the raw CSVs (pandas) |
| `dqmon/seed.py` | builds `dw_seeded`, injects the 12 defects, verifies they were caught |
| `dqmon/alert.py` | webhook (Power Automate) and SMTP alerts |
| `sql/dq_schema.sql` | results schema and reporting views |
| `scripts/` | daily runner and Task Scheduler registration |
| `tests/` | catalog unit tests, live clean-vs-seeded test |
