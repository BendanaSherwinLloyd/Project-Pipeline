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
- **Schedule:** Every Sunday at 12:00 AM (midnight) using APScheduler's cron trigger (`day_of_week="sun"`, `hour=0`, `minute=0`).
- **Timezone:** `Asia/Manila`, explicitly configured when the `BackgroundScheduler` is initialized.
- **Execution requirement:** The Python process must remain running for scheduled executions to occur.

### 1.4 Load scope and order

Targets are processed in the order defined in `LOAD_TARGETS`:

1. `weekly_net_profit_summary`
2. `weekly_attendant_rankings`
3. `weekly_consumption_share`
4. `weekly_profit_margins`
5. `weekly_peak_hours`
6. `weekly_demand_heatmap`

Each table is processed independently. A failure for one table is logged, and processing continues to the next table. The code does not specify an expected row count per CSV or a maximum batch completion time. These values are therefore not defined in the current implementation. The six files are processed in the order listed above; no parent-child table dependencies are defined because the targets are independent aggregate tables.

### 1.5 Limitations and assumptions

- The loader does not receive or record a transformation run ID, batch ID, or formal batch-window metadata. It derives a reporting-date range from `summary_date` when that column is available.
- The code does not define expected records per file or a maximum load-completion time.

- All six CSV files are expected in `analytics_output/`.
- The operating-system account running the script must have permission to write to the database and log directory.
- No database username or password is configured because the target is a local SQLite database.
- The script does not check available disk space.
- No database backup or snapshot is created before loading.
- The input CSV columns are assumed to be compatible with the target table definitions.

---

## 2. Target Tables and Column Specification

All six tables are aggregate tables. Their definitions below reflect the SQL statements in `load.py`. They are included to store the six analytical outputs produced by the Transformation Stage for reporting and dashboard use. The script defines primary keys but does not define foreign keys, secondary indexes, `NOT NULL`, `CHECK`, or explicit default constraints. No table relationships or SCD Type 2 history columns are defined in this load target. The `loaded_at` field records load time; it is not an SCD history mechanism. The script also does not define table partitions.

### 2.1 `weekly_net_profit_summary`

**Purpose:** Stores overall revenue, expenses, net profit, net margin, and transaction count for a reporting date.

**Type:** Aggregate table.  
**Reason for inclusion:** Overall financial performance summaries for reports and dashboard metrics.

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

### 2.2 `weekly_attendant_rankings`

**Purpose:** Stores attendant sales performance and ranking for a reporting date.

**Type:** Aggregate table.  
**Reason for inclusion:** Attendant-level sales performance summaries for operational comparison and reporting.

| Column | SQLite type | Key / purpose |
|---|---|---|
| `summary_date` | TEXT | Part of composite primary key |
| `attendant_name` | TEXT | Part of composite primary key |
| `fuel_revenue` | REAL | Fuel sales revenue |
| `fuel_transactions` | INTEGER | Fuel transaction count |
| `liters_sold` | REAL | Fuel volume sold |
| `oil_revenue` | REAL | Oil sales revenue |
| `oil_transactions` | INTEGER | Oil transaction count |
| `oil_quantity` | INTEGER | Oil quantity sold |
| `total_revenue` | REAL | Combined fuel and oil revenue |
| `total_transactions` | INTEGER | Combined transaction count |
| `rank` | INTEGER | Attendant ranking |
| `loaded_at` | TEXT | UTC load timestamp |

**Primary key:** (`summary_date`, `attendant_name`)

### 2.3 `weekly_consumption_share`

**Purpose:** Stores fuel consumption and revenue shares by fuel type.

**Type:** Aggregate table.  
**Reason for inclusion:** Fuel-type volume and revenue contribution for consumption analysis.

| Column | SQLite type | Key / purpose |
|---|---|---|
| `summary_date` | TEXT | Part of composite primary key |
| `fuel_id` | INTEGER | Part of composite primary key |
| `fuel_name` | TEXT | Fuel type name |
| `liters_sold` | REAL | Total liters sold |
| `revenue` | REAL | Fuel revenue |
| `volume_share_percent` | REAL | Share of total fuel volume |
| `revenue_share_percent` | REAL | Share of total fuel revenue |
| `loaded_at` | TEXT | UTC load timestamp |

**Primary key:** (`summary_date`, `fuel_id`)

### 2.4 `weekly_profit_margins`

**Purpose:** Stores revenue, COGS, gross profit, and margin by product and category.

**Type:** Aggregate table.  
**Reason for inclusion:** Product- and category-level profitability summaries for margin analysis.

| Column | SQLite type | Key / purpose |
|---|---|---|
| `summary_date` | TEXT | Part of composite primary key |
| `category` | TEXT | Part of composite primary key |
| `product_name` | TEXT | Part of composite primary key |
| `revenue` | REAL | Product revenue |
| `cogs` | REAL | Cost of goods sold |
| `gross_profit` | REAL | Revenue less COGS |
| `margin_percent` | REAL | Gross margin percentage |
| `loaded_at` | TEXT | UTC load timestamp |

**Primary key:** (`summary_date`, `category`, `product_name`)

### 2.5 `weekly_peak_hours`

**Purpose:** Stores hourly transaction activity, revenue, and fuel volume.

**Type:** Aggregate table.  
**Reason for inclusion:** Hourly activity summaries for identifying periods of higher transaction activity.

| Column | SQLite type | Key / purpose |
|---|---|---|
| `summary_date` | TEXT | Part of composite primary key |
| `hour_of_day` | INTEGER | Part of composite primary key; hour 0–23 |
| `transaction_count` | INTEGER | Fuel and oil transaction count |
| `total_revenue` | REAL | Combined fuel and oil revenue |
| `liters_sold` | REAL | Fuel liters sold |
| `loaded_at` | TEXT | UTC load timestamp |

**Primary key:** (`summary_date`, `hour_of_day`)

### 2.6 `weekly_demand_heatmap`

**Purpose:** Stores transaction activity and revenue grouped by weekday and hour.

**Type:** Aggregate table.  
**Reason for inclusion:** Weekday-and-hour activity summaries for demand-pattern visualization.

| Column | SQLite type | Key / purpose |
|---|---|---|
| `summary_date` | TEXT | Part of composite primary key |
| `day_of_week` | INTEGER | Part of composite primary key; weekday number |
| `day_name` | TEXT | Weekday name |
| `hour_of_day` | INTEGER | Part of composite primary key; hour 0–23 |
| `transaction_count` | INTEGER | Transactions in the weekday-hour group |
| `total_revenue` | REAL | Revenue in the weekday-hour group |
| `loaded_at` | TEXT | UTC load timestamp |

**Primary key:** (`summary_date`, `day_of_week`, `hour_of_day`)

---

## 3. Load Strategy and Rules

### 3.1 Load type

The loader uses a **date-based replacement load** for non-empty CSV files. For each file, it:

1. Reads the complete CSV into a DataFrame.
2. Collects the distinct values in `summary_date`.
3. Deletes existing rows in the target table for those date values.
4. Appends the incoming DataFrame to the target table.

This is not a conventional row-by-row upsert. It refreshes the target data for the reporting date or dates present in the incoming file while leaving other dates unchanged. It is best described as a date-based replacement load rather than a full-table load or a conventional incremental insert/update. The code does not use a batch ID or timestamp watermark to identify new records.

### 3.2 Write logic and match key

| Target table | Write behavior | Replacement key |
|---|---|---|
| `weekly_net_profit_summary` | Delete matching date, then append | `summary_date` |
| `weekly_attendant_rankings` | Delete matching date, then append | `summary_date` |
| `weekly_consumption_share` | Delete matching date, then append | `summary_date` |
| `weekly_profit_margins` | Delete matching date, then append | `summary_date` |
| `weekly_peak_hours` | Delete matching date, then append | `summary_date` |
| `weekly_demand_heatmap` | Delete matching date, then append | `summary_date` |

The defined primary keys additionally enforce uniqueness of the table's key combinations.

### 3.3 Changing data, reruns, and transactions

If a non-empty CSV is loaded again for a date already present in the target table, the existing rows for that date are deleted and replaced with the incoming rows. This avoids intentionally appending another copy of the same reporting-date summary.

The delete and append operations for each table run inside `sqlite_engine.begin()`. If a database exception occurs during that table's operation, the transaction is rolled back.

**Important:** Each table has its own transaction. The six-table load is not one all-or-nothing transaction. Some tables can succeed while another fails. Matching dates are overwritten by the newly supplied aggregate rows; historical versions are not retained (SCD Type 2 is not implemented). Deleted or inactive source records are not handled separately because the loader receives aggregate CSV outputs rather than individual operational records. Late-arriving or corrected data can be reflected only if the Transformation Stage regenerates the affected date's CSV and the loader runs again. A schema mismatch is not handled through an explicit compatibility or migration process; it may cause the affected table load to fail.

### 3.4 Empty input behavior

If a CSV exists but has zero rows, the loader:
- Prints that the file is empty.
- Records `SUCCESS`, `PASS (EMPTY_SOURCE)`, and `0_RECORDS`.
- Skips both deletion and insertion.

Existing target rows are therefore retained when the corresponding input CSV is empty. An empty input does not clear the target table.

### 3.5 Failure handling

A missing file or exception marks the corresponding table as `FAILED` with validation result `FAIL` and records the error message. The loader then continues to the next target. There is no automatic retry, notification, or overall batch status in the supplied code.

---

## 4. Pre-Load Validation Checks

The Lab 5 guideline asks for checks covering the target connection and permissions, schema compatibility, handover status, record counts, storage, and duplicate batches. The supplied code implements only a subset of these checks. The table below distinguishes implemented checks from checks that are not present.

| Check | Target | Purpose | Actual validation criteria / behavior | Severity / effect |
|---|---|---|---|---|
| Input file availability | Each expected CSV | Ensure the transformed output is available | `os.path.exists()` must return true; otherwise a `FileNotFoundError` is raised and that table is marked failed. | Critical for that table |
| CSV readability | Each input CSV | Ensure the file can be read | `pandas.read_csv()` must complete without an exception. | Critical for that table |
| Empty source | Each input CSV | Identify files with no rows | `DataFrame.empty` is checked. An empty file is recorded as `SUCCESS` with `PASS (EMPTY_SOURCE)` and skipped. | Informational; does not stop other tables |
| Target table initialization | Six SQLite tables | Ensure target tables are created when absent | `initialize_sqlite_tables()` executes `CREATE TABLE IF NOT EXISTS` statements before the file loop. | Required initialization; not a schema comparison |
| Database write | Each target table | Confirm delete-and-append can be performed | The delete and `to_sql()` append are attempted inside `sqlite_engine.begin()`; exceptions are caught for that table. | Critical for that table |

### Checks required by the guideline but not implemented

The script does not explicitly:
- Test the SQLite connection and write permissions as a separate pre-load check. A connection/write problem may instead appear during table initialization or the write operation.
- Compare incoming CSV columns and data types against the target schema before loading.
- Verify that the Transformation Stage handover status is `APPROVED` or read a transformation run ID.
- Compare input record counts with handover metadata; no such metadata is read.
- Check whether a batch ID has already been loaded. The loader uses `summary_date` replacement, not a batch-ID duplicate check.
- Check available disk space.
- Validate required fields, null values, or duplicate key combinations before writing.

SQLite primary-key constraints can reject conflicting key combinations during insertion, but no separate pre-load uniqueness check is performed. `CREATE TABLE IF NOT EXISTS` also does not update an existing table's schema.

---

## 5. Post-Load Validation and Reconciliation

The Lab 5 guideline calls for record reconciliation, target row-count checks, key uniqueness, required-value checks, aggregate comparisons, and load-error checks. The supplied code does not execute separate post-load queries to verify the stored data. Its current behavior is summarized below.

| Check | Target | Purpose | Actual validation criteria / behavior | Status / severity |
|---|---|---|---|---|
| Input record count | Each CSV | Record how many rows were received | `len(df)` is stored as `records_read`. | Implemented as metadata only |
| Loaded record count | Each target table | Record the number of rows reported as loaded | After a successful `to_sql()` operation, `records_loaded` is set equal to `records_read`; the target is not queried to verify this count. | Reported, not independently verified |
| Record reconciliation | Each table/date | Confirm received rows equal loaded plus rejected rows | No independent reconciliation is performed. `records_rejected` remains zero. | Not implemented; critical check recommended by Lab 5 |
| Target row-count verification | Each table and incoming date | Confirm stored row count matches the input | No post-load `SELECT COUNT(*)` comparison is performed. | Not implemented; critical check recommended by Lab 5 |
| Primary-key uniqueness | Each target table | Prevent duplicate key combinations | Primary keys are defined in the table schema and may reject conflicting inserts, but no post-load duplicate query is run. | Constraint exists; independent check not implemented |
| Referential integrity | Target tables | Check relationships between tables | No foreign keys or inter-table relationships are defined for these aggregate tables. | Not applicable to current schema |
| Required-column / null check | Each target table | Check data completeness | No explicit null or required-field validation is performed. | Not implemented |
| Aggregate reconciliation | Analytical values in CSV and SQLite | Confirm totals were preserved | No comparison of revenue, expense, volume, profit, or other aggregate values is performed after loading. | Not implemented; critical check recommended by Lab 5 |
| Load error check | Each target table | Identify failed writes | Exceptions are caught, the table is marked `FAILED`, and the error message is logged. | Implemented |

**Meaning of `PASS`:** In the current script, `PASS` means the database operation completed without an exception. It does not certify that independent row-count, null, uniqueness, referential-integrity, or aggregate-reconciliation checks passed.

For an empty CSV, `PASS (EMPTY_SOURCE)` means that no rows were loaded and the existing target rows were left unchanged. This is a successful skip, not confirmation that the target matches an empty source.

---

## 6. Load Metadata and Log Specification

### 6.1 Log location

Audit entries are appended to `logs/load.log`. The script creates the `logs/` directory when needed. Each target table produces a separate log entry, and all entries from one execution share a run ID.

### 6.2 Run ID

At the start of `load_analytics_to_sqlite()`, the script generates a run ID in the format `LOAD-XXXXXXXX`, where the eight-character suffix is generated from a UUID and converted to uppercase hexadecimal characters.

### 6.3 Logged fields

| Field | Purpose | Example / format |
|---|---|---|
| `run_id` | Identifies the load execution | `LOAD-A1B2C3D4` |
| `target_table` | Destination table | `weekly_peak_hours` |
| `start_time` | UTC time table processing begins | ISO 8601 timestamp |
| `end_time` | UTC time table processing ends | ISO 8601 timestamp |
| `status` | Table load result | `SUCCESS` or `FAILED` |
| `records_read` | Rows read from the CSV | Integer |
| `records_loaded` | Rows reported as loaded after successful write | Integer |
| `records_rejected` | Rejected rows | Integer; currently remains `0` |
| `load_window` | Minimum and maximum `summary_date`, when present | `2026-11-22 to 2026-11-22` |
| `validation_results` | Basic recorded result | `PASS`, `PASS (EMPTY_SOURCE)`, or `FAIL` |
| `error_message` | Error details | `None` or exception message |
| `duration_seconds` | Table processing duration | Decimal seconds |

The `loaded_at` column in each target table stores the UTC timestamp generated at the beginning of the load run.

### 6.4 Lab 5 metadata fields not captured by the current code

The Lab 5 guideline also asks for linked transformation run ID, batch ID, load type, separate inserted and updated counts, pre-load and post-load results, and load-code version. The current script does not record these fields. The closest available fields and limitations are:

| Guideline field | Current implementation |
|---|---|
| Pipeline run ID | Implemented as `run_id` (`LOAD-XXXXXXXX`). |
| Transformation run ID | Not captured or linked. |
| Batch ID | Not captured. |
| Batch window | `load_window` records the minimum and maximum `summary_date` found in the CSV; this is not a separate batch ID/window supplied by the Transformation Stage. |
| Target table | Implemented as `target_table`. |
| Load type | Not logged as a field; behavior is date-based replacement for non-empty files. |
| Load start/end and duration | Implemented per table in UTC. |
| Records received | Implemented as `records_read`. |
| Records inserted / updated | Not tracked separately. `records_loaded` is set to the number of input rows after a successful append. |
| Records rejected | Field exists in the report but remains zero; rejected rows are not identified individually. |
| Pre-load / post-load results | A single basic `validation_results` value is recorded; separate pre-load and post-load results are not generated. |
| Error message | Implemented as `error_message`. |
| Load-code version | Not captured. |

### 6.5 Use and limitations of the logs

The log supports monitoring and troubleshooting by identifying the run, target table, status, row counts, date range, error message, and duration.

The current log does not contain a linked transformation or extraction run ID, separate batch ID, load type, separate inserted/updated counts, code version, independent pre-load and post-load results, rejection reasons, or one overall status for all six tables.

---

## 7. Log Retention, Rejected Data, and Access

### 7.1 Current implementation

- **Log location:** Local `logs/load.log`.
- **Retention behavior:** Entries are appended. The script does not automatically delete or archive old entries; no retention period is configured in the code.
- **Rejected records:** No rejected-row file or quarantine table is created. `records_rejected` is initialized to zero and is never incremented.
- **Access control:** The script relies on operating-system permissions for the user running it and for the local files/directories.
- **Backup:** No backup of `analytics.db` is created by the script.

### 7.2 Recommended operational policy (not implemented)

The code does not define a retention period, deletion rule, archive schedule, or responsible person for log disposal. These policies should be established by the project team before operational deployment. Access is currently governed by operating-system file permissions; the script does not define separate reader, writer, or deletion roles. The project team should restrict access to authorized maintainers and periodically back up `analytics.db`. If rejected-row handling is added, rejected rows and their reasons should be stored separately for investigation.

These are recommendations only. The current script does not implement log rotation, archival, rejected-row storage, role-based access management, or database backups.

---

## 8. Load Acceptance, Rollback, and Completion Rules

### 8.1 Current table-level outcomes

| Condition | Recorded result | Pipeline action |
|---|---|---|
| CSV exists, contains rows, and database operation completes | `SUCCESS` / `PASS` | Writes rows to the target |
| CSV exists but contains no rows | `SUCCESS` / `PASS (EMPTY_SOURCE)` | Skips database write; existing target rows remain |
| CSV is missing or cannot be read | `FAILED` / `FAIL` | Logs error and continues to next target |
| Delete or insert raises a database exception | `FAILED` / `FAIL` | Current table transaction is rolled back; continues to next target |

### 8.2 Transaction and rollback

The date-based deletion and append for each table occur inside a `sqlite_engine.begin()` transaction. If the database operation raises an exception, that table's transaction is rolled back.

This transaction is table-level, not run-level. Tables already loaded successfully are not rolled back if a later table fails.

### 8.3 Overall completion and decision responsibility

The script does not calculate or store an overall batch status after processing all six targets. It does not implement an automatic `APPROVED`, `MANUAL REVIEW`, or `REJECTED` decision for the complete six-table run. It also does not send notifications or automatically retry failed targets. The only automatic decision is table-level: a table is marked `SUCCESS` when its file is empty and skipped, or when its database operation completes without an exception; otherwise it is marked `FAILED`.

| Decision aspect requested by Lab 5 | Current implementation |
|---|---|
| Automatic approval of the complete batch | Not implemented; no overall batch status is calculated. |
| Manual review | Not implemented; no review state or approval interface is provided. |
| Rejection / failure | Implemented per table through `FAILED`; the loop continues to the next table. |
| Rollback | Implemented for the current table's transaction if its database operation raises an exception. Previously successful tables are not rolled back. |
| Retry count and wait time | Not implemented. |
| Failure notification | Not implemented. |
| Responsible reviewer / approver | Not specified in the code. |
| Completion handover / downstream notification | Not implemented by this script. |

For operational use, a designated project or database maintainer would need to review all log entries sharing the same `run_id`. The code itself does not assign this responsibility to a named role.

### 8.4 Recommended acceptance rules (not implemented)

A stronger completion process should:
1. Confirm all six expected files were processed.
2. Confirm each table load succeeded.
3. Query each target table and compare its row count for the loaded `summary_date` values with the corresponding CSV row count.
4. Check primary-key uniqueness and required values.
5. Compare selected aggregate totals between the CSV and target table.
6. Mark the overall run approved only when all required checks pass.

These checks are recommendations and are not performed by the supplied script.

---

## 9. Common Load Problems and Mitigation

| Problem | Possible cause | Impact | Mitigation |
|---|---|---|---|
| Transformed CSV is missing | Transformation did not generate it or it is in another directory | Corresponding target fails to load | Verify the Transformation Stage and confirm the file is in `analytics_output/` |
| CSV schema differs from target | Transformation output changed or target table was created using an older schema | Insert may fail and the table transaction rolls back | Keep the output contract and table definitions aligned; add schema validation |
| Duplicate primary-key values | Incoming CSV contains duplicate key combinations | SQLite may reject the insert and roll back that table's transaction | Validate key uniqueness in the transformed output |
| Old rows remain after an empty input | Empty input causes the loader to skip deletion and insertion | Previously loaded data remains available | Decide whether empty means “no update” or “clear this reporting date,” then implement that behavior explicitly |
| Only some tables load | Tables are processed in separate transactions and failures do not stop the loop | Database may contain a mix of refreshed and older results | Review all log entries for the run ID and rerun failed targets after fixing the cause |
| Scheduled load does not execute | Python process is closed, host is off, or scheduler is not running | Scheduled load is missed | Keep the process running or configure a reliable operating-system service/task |
| Database appears in an unexpected location | Relative SQLite path depends on current working directory | Application may read a different database file | Use a consistent launch directory or configure an explicit absolute path |
| Target schema is outdated | `CREATE TABLE IF NOT EXISTS` does not alter an existing table | New or changed CSV columns may not load | Use controlled schema migrations or recreate the database when appropriate |
| Log file grows over time | Entries are appended without automatic rotation | Log becomes larger and harder to review | Define a retention/archive policy and implement log rotation |

---

## Summary

The GAStoKITA Data Load Stage reads six analytical CSV files from `analytics_output/` and stores them in six corresponding aggregate tables in the local SQLite database `analytics.db`. The process is implemented in Python and scheduled to run every Sunday at 12:00 AM (midnight) using APScheduler, with the scheduler configured for the `Asia/Manila` timezone.

For non-empty inputs, the loader replaces rows for the incoming `summary_date` values and appends the new records within a transaction for each target table. It records table-level load information in `logs/load.log`, including a shared run ID, timestamps, status, record counts, reporting window, validation result, error message, and duration.

The current implementation provides basic file checks, target-table initialization, transactional table-level writes, and audit logging. Compared with the Lab 5 guideline, it does not yet provide transformation-run or batch-ID lineage, expected batch counts, comprehensive pre-load validation, independent post-load reconciliation, rejected-row handling, a defined log-retention period, an overall batch approval status, automatic retries, notifications, or database backups. These are documented as limitations or recommendations rather than implemented features.
