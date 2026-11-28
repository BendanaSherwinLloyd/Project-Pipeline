# GAStoKITA – Stage 3: Data Load Documentation

## Objective

The Data Load Stage transfers the six analytical CSV outputs produced by the Transformation Stage into a separate SQLite analytics database. These tables support reporting, dashboard visualizations, and business analysis.

The stage reads prepared files from `analytics_output/`; it does not re-extract operational data or repeat transformation calculations. This document describes the supplied `load.py`. Controls not present in the code are identified as limitations or recommendations.

---

## 1. Load Source and Target Specification

### 1.1 Load input

The loader expects these six files in `analytics_output/`:

| Input CSV | Purpose | Target table |
|---|---|---|
| `weekly_net_profit_summary.csv` | Revenue, expenses, net profit, margin, and transaction summary | `weekly_net_profit_summary` |
| `weekly_attendant_rankings.csv` | Attendant fuel/oil sales, transaction counts, and rankings | `weekly_attendant_rankings` |
| `weekly_consumption_share.csv` | Fuel volume and revenue shares by fuel type | `weekly_consumption_share` |
| `weekly_profit_margins.csv` | Product revenue, COGS, gross profit, and margin | `weekly_profit_margins` |
| `weekly_peak_hours.csv` | Hourly transaction activity, revenue, and liters sold | `weekly_peak_hours` |
| `weekly_demand_heatmap.csv` | Transaction activity and revenue by weekday and hour | `weekly_demand_heatmap` |

The script reads these files with `pandas.read_csv()`. It does not query the operational database. It does not read or verify a Transformation Stage run ID, extraction run ID, batch ID, or transformation handover status. When available, `summary_date` is used to determine the reporting date range.

### 1.2 Target system

| Item | Specification |
|---|---|
| Database | `analytics.db` |
| DBMS | SQLite |
| SQLAlchemy connection | `sqlite:///analytics.db` |
| Purpose | Store analytical summaries for reporting and dashboards |
| Tables | Six weekly aggregate tables |
| Initialization | `CREATE TABLE IF NOT EXISTS` statements in `initialize_sqlite_tables()` |

The database path is relative to the process's current working directory. Its actual location therefore depends on where `load.py` is launched.

### 1.3 Load tool and schedule

- **Technology:** Python, pandas, SQLModel/SQLAlchemy, and APScheduler.
- **Script:** `load.py`.
- **Write method:** `DataFrame.to_sql(..., if_exists="append", index=False)`.
- **Replacement behavior:** Before appending a non-empty CSV, the loader deletes target rows whose `summary_date` matches the incoming date value or values. The delete and append for that table occur in one database transaction.
- **Schedule:** Every Sunday at 12:00 AM using an APScheduler cron job.
- **Execution requirement:** The Python process must remain running. No timezone is explicitly configured, so the scheduler uses the host environment's timezone.

### 1.4 Load scope and order

Targets are processed in the order defined in `LOAD_TARGETS`:

1. `weekly_net_profit_summary`
2. `weekly_attendant_rankings`
3. `weekly_consumption_share`
4. `weekly_profit_margins`
5. `weekly_peak_hours`
6. `weekly_demand_heatmap`

Each table is processed independently. A failure for one table is logged, and processing continues to the next table. The code does not specify an expected row count or maximum batch completion time.

### 1.5 Limitations and assumptions

- All six CSV files are expected in `analytics_output/`.
- The operating-system account running the script must have permission to write to the database and log directory.
- No database username or password is configured because the target is a local SQLite database.
- The script does not check available disk space.
- No database backup or snapshot is created before loading.
- The input CSV columns are assumed to be compatible with the target table definitions.

---

## 2. Target Tables and Column Specification

All six tables are aggregate tables. Their definitions below reflect the SQL statements in `load.py`. The script defines primary keys but does not define foreign keys, secondary indexes, `NOT NULL`, `CHECK`, or explicit default constraints.

### 2.1 `weekly_net_profit_summary`

**Purpose:** Stores overall revenue, expenses, net profit, net margin, and transaction count for a reporting date.

| Column | SQLite type | Key / purpose |
|---|---|---|
| `summary_date` | TEXT | Primary key; reporting date |
| `fuel_revenue` | REAL | Fuel sales revenue |
| `oil_revenue` | REAL | Oil sales revenue |
| `total_revenue` | REAL | Combined fuel and oil revenue |
| `total_expenses` | REAL | Recorded expenses |
| `net_profit` | REAL | Revenue less expenses, as calculated during transformation |
| `net_margin_percent` | REAL | Net margin percentage from transformation |
| `total_transactions` | INTEGER | Transaction count |
| `loaded_at` | TEXT | UTC timestamp when the load run began |

