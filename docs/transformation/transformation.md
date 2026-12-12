# GAStoKITA – Stage 2: Data Transformation Documentation

## Objective

The Transformation Stage prepares the CSV files produced by the Extraction Stage for analytics and the subsequent Loading Stage. The current `transformation.py` validates input-file availability and required columns, selects required fields, removes rows with null configured key values, converts date fields to UTC-aware datetimes, filters records to a rolling seven-day window, and generates six analytical CSV outputs. It does not load data into a database.

## 1. Input Sources and Required Schema

The script reads seven files from `raw_data/` using Pandas `read_csv()`.

| Input file | Required columns | Purpose |
|---|---|---|
| `sale.csv` | `id`, `fuel_id`, `sold_at`, `liters_sold`, `total_amount`, `attendant_name` | Fuel sales and transaction details |
| `oil_sale.csv` | `id`, `oil_product_id`, `sold_at`, `quantity`, `total_amount`, `attendant_name` | Oil-product sales and transaction details |
| `fuel.csv` | `id`, `name` | Fuel reference names |
| `oil_product.csv` | `id`, `brand`, `name`, `cost` | Oil-product names and unit cost |
| `fuel_sale_batch.csv` | `sale_id`, `batch_id`, `liters_consumed` | Fuel sale-to-batch allocation and consumed volume |
| `fuel_batch.csv` | `id`, `fuel_id`, `cost_per_liter` | Fuel batch cost information |
| `expense.csv` | `id`, `amount`, `category`, `expense_date` | Recorded expenses |

The configured null-check keys are `id` for `sale`, `oil_sale`, `fuel`, `oil_product`, `fuel_batch`, and `expense`; `sale_id` is used for `fuel_sale_batch`. The code only removes rows where these configured fields are null. It does not verify key uniqueness. In particular, `sale_id` in the batch-allocation file is not checked for uniqueness, which is important because a sale may be allocated across multiple batches.

If any expected file is missing or any required column is absent, preparation prints an error and returns `False`, causing the analytics run to abort.

## 2. Data Profiling and Potential Issues

The current code performs structural checks but does not create a separate profiling report or calculate issue counts and percentages. The following are potential issues to profile in the source files:

| Potential issue | Current handling |
|---|---|
| Missing input file | Stops preparation |
| Missing required column | Stops preparation and displays missing column names |
| Null configured key | Drops the affected row |
| Invalid date/time value | UTC datetime conversion may raise an exception |
| Duplicate identifiers | Not checked |
| Missing non-key values | Generally retained; no comprehensive null handling |
| Negative or out-of-range amounts, costs, liters, or quantities | Not checked |
| Unmatched foreign-key/reference IDs | Joins are performed, but unmatched relationships are not comprehensively reported |
| Missing or inconsistent attendant names | Not normalized or validated |

For a complete profiling report, measure row counts, null counts, duplicate counts, invalid dates, invalid numeric values, and unmatched references directly from the seven input CSVs. The current script does not calculate these measurements, so actual counts must not be inferred from its output.

## 3. Implemented Cleaning Rules

| Rule | Target | Condition | Action |
|---|---|---|---|
| C-01: File availability | All seven raw files | Expected file does not exist | Print an error and stop preparation |
| C-02: Schema check | Each raw file | Required column is missing | Print missing columns and stop preparation |
| C-03: Column selection | Each raw file | Column is not listed in `REQUIRED_SCHEMA` | Exclude it from the prepared file |
| C-04: Null-key removal | Configured key field for each file | Key value is null | Drop the row |

Prepared files are written to `transformed/` using the same base filenames. The script does not currently implement deduplication, general null handling, text normalization, numeric range validation, foreign-key validation, or rejected-record quarantine. The audit field `rejected_records` remains `0`; it is not updated to reflect rows removed by C-04.

## 4. Date and Numeric Standardization

The script converts `sale.sold_at`, `oil_sale.sold_at`, and `expense.expense_date` with `pd.to_datetime(..., utc=True)`. These UTC-aware values are used to filter the reporting window. Peak-hour and demand-heatmap calculations convert sales timestamps to `Asia/Manila` before extracting local hour and weekday.

Calculations use Pandas aggregation and arithmetic. Many monetary and percentage outputs are rounded to two decimal places. The script does not explicitly enforce numeric types or validate numeric ranges for every input column before calculation.

## 5. Reporting Window

At the beginning of `compute_analytics()`, `now` is the current UTC timestamp and `week_start` is seven days before `now`. The script selects fuel sales with `sold_at >= week_start`, oil sales with `sold_at >= week_start`, and expenses with `expense_date >= week_start`.

This is a rolling seven-day period, not a fixed Monday-to-Sunday calendar week. No explicit upper-bound filter is applied. `summary_date` is the UTC calendar date on which the computation runs. For hourly and weekday analytics, timestamps are converted to Philippine time (`Asia/Manila`).

## 6. Analytical Transformations and Outputs

The helper `_save_and_log()` executes each metric calculation, writes its DataFrame to a CSV file, and appends an individual audit entry. Each metric is handled separately; an exception in one metric is logged and does not automatically prevent later metric functions from being attempted.

### 6.1 Weekly Net Profit Summary

**Output:** `analytics_output/weekly_net_profit_summary.csv`

One summary row is generated with these fields:

| Field | Calculation |
|---|---|
| `summary_date` | UTC date of the run |
| `fuel_revenue` | Sum of recent fuel-sale `total_amount` |
| `oil_revenue` | Sum of recent oil-sale `total_amount` |
| `total_revenue` | Fuel revenue + oil revenue |
| `total_expenses` | Sum of recent expense `amount` |
| `net_profit` | Total revenue − recorded expenses |
| `net_margin_percent` | Net profit / total revenue × 100; zero if revenue is not positive |
| `total_transactions` | Count of recent fuel and oil sales combined |

Monetary and percentage values are rounded to two decimals. **Interpretation limitation:** this `net_profit` calculation subtracts recorded expenses but does not subtract the COGS calculated in the separate product-margin output. It should be described as revenue less recorded expenses, not necessarily complete accounting net profit.

### 6.2 Weekly Attendant Rankings

**Output:** `analytics_output/weekly_attendant_rankings.csv`

Fuel sales are grouped by `attendant_name` to calculate `fuel_revenue`, `fuel_transactions`, and `liters_sold`. Oil sales are grouped by attendant to calculate `oil_revenue`, `oil_transactions`, and `oil_quantity`. The grouped results are outer-joined by attendant name, and missing values are filled with zero.

The script calculates `total_revenue` (fuel plus oil revenue), `total_transactions` (fuel plus oil transaction counts), assigns sequential `rank` values after sorting by `total_revenue` descending, and adds `summary_date`.

Output columns: `attendant_name`, `fuel_revenue`, `fuel_transactions`, `liters_sold`, `oil_revenue`, `oil_transactions`, `oil_quantity`, `total_revenue`, `total_transactions`, `rank`, `summary_date`.

If there are no recent fuel or oil sales, an empty CSV with these headers is written and logged as `PASS (EMPTY_WINDOW)`.

### 6.3 Weekly Fuel Consumption Share

**Output:** `analytics_output/weekly_consumption_share.csv`

Recent fuel sales are grouped by `fuel_id`, summing `liters_sold` and `total_amount`. The grouped data is left-joined with `fuel.csv` to obtain the fuel name; unmatched names are labeled `Unknown Fuel`.

Output fields: `summary_date`, `fuel_id`, `fuel_name`, `liters_sold`, `revenue`, `volume_share_percent`, `revenue_share_percent`.

`volume_share_percent` is a fuel type's liters sold divided by total fuel liters sold, multiplied by 100. `revenue_share_percent` is its revenue divided by total fuel revenue, multiplied by 100. Percentages are rounded to two decimals. If there are no recent fuel sales, an empty CSV with the expected columns is written.

### 6.4 Weekly Profit Margins

**Output:** `analytics_output/weekly_profit_margins.csv`

This output calculates revenue, cost of goods sold (COGS), gross profit, and margin for fuel and oil products.

**Fuel COGS:** `fuel_sale_batch.csv` is inner-joined with `fuel_batch.csv` using `batch_id` and the batch table's `id`. Each allocation's COGS is `liters_consumed * cost_per_liter`. Allocation COGS is summed by `sale_id`, joined to recent fuel sales, and missing sale-level COGS is filled with zero. Fuel sales are then grouped by `fuel_id` for revenue and COGS and joined with `fuel.csv` for the fuel name.

**Oil COGS:** Recent oil sales are left-joined with `oil_product.csv` using `oil_product_id` and product `id`. Line COGS is `quantity * cost`, with missing cost filled with zero. The product label combines `brand` and `name`; missing names use the fallback `Unknown Oil` as coded. Data is grouped by product to calculate revenue and COGS.

For both categories, `gross_profit = revenue - cogs` and `margin_percent = gross_profit / revenue * 100`, or zero when revenue is not positive.

Output fields: `summary_date`, `category`, `product_name`, `revenue`, `cogs`, `gross_profit`, `margin_percent`.

Monetary and percentage values are rounded to two decimals. Important limitations: the inner join excludes fuel allocation rows without a matching batch record; a fuel sale with no resulting COGS match receives zero COGS. Oil COGS uses the `cost` value in the extracted oil-product reference file, not a historical cost snapshot captured at the time of sale. These cases may overstate gross profit and margin if costs are missing or unmatched.

### 6.5 Weekly Peak Hours

**Output:** `analytics_output/weekly_peak_hours.csv`

Fuel sales contribute their timestamp, amount, and liters sold. Oil sales contribute their timestamp and amount, with `liters_sold` set to zero because oil quantity is not fuel volume. Both sets of timestamps are converted to Philippine time and combined, then grouped by local hour.

Output fields: `summary_date`, `hour_of_day`, `transaction_count`, `total_revenue`, `liters_sold`.

`hour_of_day` ranges from 0 to 23. Transaction count includes both fuel and oil sales; total revenue combines both; liters sold reflects fuel volume only. Revenue and liters are rounded to two decimals, and rows are sorted by hour.

### 6.6 Weekly Demand Heatmap

**Output:** `analytics_output/weekly_demand_heatmap.csv`

The same combined fuel and oil sales records and Philippine-time timestamps are used. Each transaction is assigned `day_of_week` (Monday = 0 through Sunday = 6), `day_name`, and `hour_of_day`. The data is grouped by weekday and hour.

Output fields: `summary_date`, `day_of_week`, `day_name`, `hour_of_day`, `transaction_count`, `total_revenue`.

Transaction count includes fuel and oil sales; total revenue combines both. Revenue is rounded to two decimals, and rows are sorted by weekday and hour.

### 6.7 Analytics Output Inventory

| No. | Output | File |
|---:|---|---|
| 1 | Weekly net profit summary | `weekly_net_profit_summary.csv` |
| 2 | Weekly attendant rankings | `weekly_attendant_rankings.csv` |
| 3 | Weekly fuel consumption share | `weekly_consumption_share.csv` |
| 4 | Weekly product profit margins | `weekly_profit_margins.csv` |
| 5 | Weekly peak hours | `weekly_peak_hours.csv` |
| 6 | Weekly demand heatmap | `weekly_demand_heatmap.csv` |

All six files are written under `analytics_output/`.

## 7. Prepared Files and Loading-Stage Handover

The seven prepared files written to `transformed/` are `sale.csv`, `oil_sale.csv`, `fuel.csv`, `oil_product.csv`, `fuel_sale_batch.csv`, `fuel_batch.csv`, and `expense.csv`. The six analytics files listed in Section 6.7 are written to `analytics_output/`.

The script uses fixed filenames, so a successful later run overwrites the corresponding file from an earlier run. The Loading Stage should treat these CSVs as transformation outputs and verify their existence and audit status before loading. The transformation script itself does not connect to SQLite, Supabase, or another target database, and it does not create a handover manifest or include a parent extraction run ID.

For empty reporting windows, the calculation functions return DataFrames with defined columns and `_save_and_log()` writes the empty CSV. The helper records `PASS (EMPTY_WINDOW)` rather than treating an empty result as an error.

## 8. Validation and Acceptance Meaning

| Check | Current behavior |
|---|---|
| Input-file availability | Stops preparation if a required file is missing |
| Required columns | Stops preparation if a required column is missing |
| Null configured keys | Removes affected rows, but does not count them in the audit |
| Date conversion | Converts three date fields to UTC; conversion errors can stop execution |
| Metric calculation | Each metric is attempted separately; exceptions are logged as `FAILED` |
| CSV writing | Successful write sets `SUCCESS` and `PASS` |
| Empty result | Empty CSV is written and logged as `PASS (EMPTY_WINDOW)` |

`PASS` means the calculation and CSV write completed without an exception. `PASS (EMPTY_WINDOW)` means the calculation completed and produced no rows for that reporting window. Neither status proves that all data-quality checks passed or that every reference join found a match.

The code does not implement duplicate checks, numeric range validation, full foreign-key checks, source-to-output reconciliation, input/retained/rejected count reconciliation, rejection-rate thresholds, or quarantine handling. The current implementation also does not enforce an all-or-nothing batch approval across all six analytics outputs.

## 9. Audit Logging and Metadata

Each execution of `compute_analytics()` creates a run ID in the format `ANLYT-` plus eight uppercase hexadecimal characters. `_save_and_log()` creates a separate audit record for each metric, using the same run ID. A normal run therefore attempts six metric-level audit entries.

Audit entries are appended to `logs/transformation.log`. The `logs/` directory is created when an entry is written.

The 12 audit fields are:

| Field | Meaning |
|---|---|
| `run_id` | Identifies the analytics execution |
| `metric_target` | Name of the metric being processed |
| `start_time` | UTC metric start timestamp |
| `end_time` | UTC metric end timestamp |
| `status` | `SUCCESS` or `FAILED` |
| `records_processed` | Number of rows supplied to that metric |
| `summaries_generated` | Number of rows written to its output |
| `rejected_records` | Initialized to zero; not updated by current cleaning logic |
| `target_dest` | Output CSV path |
| `validation_results` | `PASS`, `PASS (EMPTY_WINDOW)`, or `FAIL` |
| `error_message` | `None` or the exception text |
| `duration_seconds` | Elapsed time for that metric |

`records_processed` is metric-specific: net-profit summary counts recent fuel sales + oil sales + expenses; attendant rankings and profit margins count recent fuel + oil sales; consumption share counts recent fuel sales; peak hours and heatmap count combined recent fuel and oil sales. These are not total raw-file row counts.

The log does not include a parent extraction run ID, batch ID, explicit reporting-window boundaries, per-file row counts, rule-version metadata, rejected-row reasons, or one overall status for the complete six-output run. If preparation fails, the function returns before metric-level audit records are created. Date conversion also occurs before the metric wrappers, so a conversion exception may prevent metric-level audit entries.

## 10. Storage, Retention, and Rejected Data

| Item | Current location and behavior |
|---|---|
| Audit log | `logs/transformation.log`; entries are appended |
| Prepared files | `transformed/`; fixed filenames are overwritten on later runs |
| Analytics files | `analytics_output/`; fixed filenames are overwritten on later runs |
| Rejected records | No quarantine file; null-key rows are dropped and not preserved |

The code does not define retention, archival, deletion, or access-control policies. A suggested operational policy is to retain logs for at least 30 days, keep prepared and analytics outputs until the corresponding Loading Stage batch is verified, archive historical outputs if trend history is required, and restrict write access to authorized maintainers and the pipeline process. These are recommendations, not automated script behavior.

## 11. Scheduling and Execution

The script uses APScheduler's `BackgroundScheduler` with the `Asia/Manila` timezone and schedules `compute_analytics()` using a cron trigger for Sunday at 00:00 (12:00 AM). The transformation does not run immediately when the script starts; it waits for the next scheduled Sunday midnight execution.

The main program remains active in a loop using `time.sleep(1)` so the scheduler can run at the scheduled time. The Python process and host machine must remain running for the scheduled job to execute. Ctrl+C or a system exit triggers scheduler shutdown. Reporting-window calculations use UTC, while peak-hour and demand-heatmap grouping uses Philippine time.

## 12. Handover Decision Rules

The following are recommended operational decisions; they are not implemented as a single automated approval mechanism.

| Condition | Recommended action |
|---|---|
| All seven inputs pass structural checks, date conversion succeeds, and all six outputs are generated and reviewed | Approve handover to Loading |
| An input file or required column is missing | Stop; correct or rerun Extraction |
| A date conversion or metric calculation fails | Review the error and affected data, correct, then rerun |
| An output is `PASS (EMPTY_WINDOW)` | Confirm that no records were expected in that metric's reporting window |
| Null-key rows were removed but their count is unknown | Manually profile the input before approval |
| Duplicate IDs, invalid numeric values, or unmatched references are suspected | Perform additional profiling and resolve issues before loading |
| One or more metrics fail while others succeed | Do not approve the complete batch until failed outputs are regenerated and all six audit entries are reviewed |

The script does not calculate a rejection rate because it does not count removed records. Therefore, no numeric rejection-rate threshold is currently implemented.

## 13. Common Problems and Mitigation

| Problem | Potential impact | Recommended mitigation |
|---|---|---|
| Missing raw file or required column | Preparation aborts | Verify extraction completion, filenames, and schema |
| Null configured key | Row is removed without a rejection count | Count removed rows and preserve rejected records with reasons |
| Invalid timestamp | May stop the run before metric audit entries | Validate dates before conversion and quarantine invalid rows |
| Duplicate transaction | Revenue and transaction counts may be overstated | Add duplicate profiling and a defined deduplication rule |
| Unmatched fuel or batch reference | Fuel name may be `Unknown Fuel`; fuel COGS may be understated | Validate relationships and report unmatched IDs |
| Missing fuel allocation or batch cost | Fuel COGS may become zero, overstating gross profit/margin | Reconcile sales with batch allocation and batch-cost data |
| Missing oil product cost | Oil COGS may become zero | Validate product references and costs |
| Current oil cost used for historical sales | Historical margin may not reflect sale-time cost | Store and use a sale-time cost snapshot if required |
| Metric fails but an older CSV remains | Stale output may be mistaken for the latest result | Check audit entries and file timestamps; use run-specific filenames or clear outputs before a run |
| Fixed filenames reused | Earlier outputs are overwritten | Archive by run ID or reporting date if history is needed |
| Scheduler host is stopped | Scheduled analytics are skipped | Keep the process active and monitor execution |
| Partial metric success | Output directory may contain a mixture of current and old files | Require review of all six metric audit entries before loading |

## Summary

The GAStoKITA Transformation Stage reads seven extracted CSV files, validates their presence and required columns, selects required fields, removes rows with null configured keys, and saves prepared files in `transformed/`. It converts relevant date fields to UTC-aware datetimes and filters sales and expenses using a rolling seven-day window.

The script generates six analytical outputs: weekly net profit summary, weekly attendant rankings, weekly fuel consumption share, weekly product profit margins, weekly peak hours, and weekly demand heatmap. The time-based outputs use Philippine local time for hour and weekday grouping. Each metric is exported to a CSV file in `analytics_output/` and receives an individual audit entry in `logs/transformation.log`.

The process is scheduled for Sunday at 12:00 AM using APScheduler and requires the Python process to remain active. The resulting prepared and analytical CSV files are intended for the separate Loading Stage; this script does not load data into a database.
The implementation provides basic structural checks, null-key removal, date conversion, metric calculations, CSV export, and per-metric audit logging. It does not yet provide comprehensive profiling, duplicate and numeric validation, complete relationship checks, rejected-record counting, quarantine storage, parent extraction lineage, or batch-level approval. These limitations should be considered when reviewing the outputs before Loading.
