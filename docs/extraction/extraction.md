# GAStoKITA Data Extraction Documentation

# 1. Data Source and Extraction Specification

## 1.1 Source System

**Source system:** GAStoKITA Point-of-Sale and Business Intelligence System for U-Fuel

**Purpose:** The extraction stage retrieves operational records from the local GAStoKITA SQLite database and exports them as CSV files for the subsequent transformation stage.

## 1.2 Source Database

- **Database management system:** SQLite
- **Database file:** `gastokita.db`
- **Connection mode:** Read-only (`mode=ro`)
- **Staging directory:** `handover/`
- **Manifest file:** `handover/extraction_manifest.json`
- **Audit log:** `logs/extraction.log`

The script expects `gastokita.db` to be accessible from its working directory. It does not connect to Supabase or PostgreSQL.

## 1.3 Extraction Method

The script performs a full-table extraction for each configured source table using a query equivalent to:

```sql
SELECT * FROM "table_name";
```

The query result is loaded into a Pandas DataFrame and exported to a table-specific CSV file. No date filter, incremental watermark, or selected-column projection is applied.

Technologies used by the implementation:

- Python
- SQLite (`sqlite3`, included with Python)
- Pandas for reading query results and writing CSV files
- APScheduler for scheduled execution

## 1.4 Extraction Schedule

The extraction service is configured to run **every Sunday at 12:00 AM (midnight), Asia/Manila time**.

The scheduler runs inside the Python process. The computer and Python process must remain active at the scheduled time. When the script starts, it also performs one extraction immediately before starting the scheduler.

## 1.5 Extraction Scope

The configured `SOURCE_TABLES` list contains nine tables:

| Source table | General purpose |
|---|---|
| `sale` | Fuel sales transaction records |
| `oil_sale` | Oil and non-fuel product sales records |
| `fuel` | Fuel product reference information |
| `oil_product` | Oil product reference information |
| `fuel_sale_batch` | Links fuel sales to the inventory batches consumed |
| `fuel_batch` | Fuel inventory batch information and cost data |
| `expense` | Expense records |
| `restockLog` | Fuel restocking records |
| `oil_restock_log` | Oil product restocking records |

All columns and rows returned by each `SELECT *` query are written to the corresponding CSV. The extraction code does not rename columns or transform their values.

## 1.6 Source Assumptions and Limitations

1. The `gastokita.db` file exists in the script's working directory and is readable.
2. All nine configured source tables are expected to exist.
3. The extraction uses `SELECT *`; source schema changes can therefore change the CSV structure.
4. The extraction is a full-table dump, not an incremental extraction.
5. The Python process must remain active for the scheduled extraction to occur.
6. CSV files use fixed names and are overwritten on subsequent runs.
7. The extraction does not implement automatic retries or incremental checkpoints.
8. Rows flagged by quality checks are identified in the manifest for downstream handling; this script does not create a separate quarantine CSV.

---

# 2. Source Tables and Column Specification

The script retrieves all columns from each source table. The following required columns are explicitly checked by the code before a table is staged. Other columns present in the SQLite table are also included in the CSV because the query uses `SELECT *`.

| Source table | Required columns checked by the script |
|---|---|
| `sale` | `id`, `fuel_id`, `sold_at`, `liters_sold`, `total_amount` |
| `oil_sale` | `id`, `oil_product_id`, `sold_at`, `quantity`, `total_amount` |
| `fuel` | `id`, `name`, `price` |
| `oil_product` | `id`, `brand`, `name`, `cost`, `price` |
| `fuel_sale_batch` | `id`, `sale_id`, `batch_id`, `liters_consumed` |
| `fuel_batch` | `id`, `fuel_id`, `liters_initial`, `liters_remaining`, `cost_per_liter` |
| `expense` | `id`, `amount`, `category`, `expense_date` |
| `restockLog` | `id`, `fuel_id`, `liters_added`, `cost` |
| `oil_restock_log` | `id`, `oil_product_id`, `quantity_added`, `total_cost` |

The code treats `id` as the primary key for every configured table. It checks the following fields for numeric values:

- `sale`: `id`, `fuel_id`, `liters_sold`, `total_amount`
- `oil_sale`: `id`, `oil_product_id`, `quantity`, `total_amount`
- `fuel`: `id`, `price`
- `oil_product`: `id`, `cost`, `price`
- `fuel_sale_batch`: `id`, `sale_id`, `batch_id`, `liters_consumed`
- `fuel_batch`: `id`, `fuel_id`, `liters_initial`, `liters_remaining`, `cost_per_liter`
- `expense`: `id`, `amount`
- `restockLog`: `id`, `fuel_id`, `liters_added`, `cost`
- `oil_restock_log`: `id`, `oil_product_id`, `quantity_added`, `total_cost`

Timestamp validation and extraction-window reporting are configured for:

| Source table | Timestamp column |
|---|---|
| `sale` | `sold_at` |
| `oil_sale` | `sold_at` |
| `expense` | `expense_date` |

The extraction code checks for the presence of the required columns. It does not explicitly validate foreign-key relationships between tables.

---

# 3. Extraction Strategy and Rules

## 3.1 Full-Table Extraction

For each configured table, the script reads all rows using `SELECT *` and writes the resulting DataFrame to `handover/<table_name>.csv`.

The extraction does not filter by date or use a last-extracted timestamp. Each run therefore replaces the corresponding staged CSV with the current full-table result.

## 3.2 Row Quality Checks

For each table, the script builds a row-level flag mask. A row is flagged when one or more of the following conditions occur:

- Its `id` value is null.
- Its `id` value is duplicated after the first occurrence.
- A non-null value in a configured numeric column cannot be converted to a numeric value.
- A configured timestamp value cannot be parsed as a datetime.

The timestamp checks use `pandas.to_datetime(..., utc=True, errors="coerce")`. A missing or invalid timestamp is flagged for tables with a configured timestamp column.

These checks identify rows that need downstream quarantine handling. When the table remains below the error-rate threshold, the complete DataFrame is written to CSV, including flagged rows. The manifest records the number of flagged rows and marks the table as needing quarantine. The extraction script does not remove those rows from the CSV or write them to a separate quarantine file.

## 3.3 Error-Rate Threshold

The configured maximum error rate is **5%** per table.

The script calculates:

```text
error_rate = flagged_rows / records_read
```

For a non-empty table, extraction is blocked when the error rate is **5% or higher**. If the table is blocked, its staged CSV is removed if it exists, and the table is recorded as `BLOCKED` in the manifest.

For an empty table, the code sets the error rate to `1.0`. Consequently, an empty table reaches the threshold and is blocked.

## 3.4 Essential Tables

The script identifies `sale` and `fuel` as essential tables.

An essential table is blocked if it has no valid candidate rows after the row-quality checks. A failure in either essential table causes `extract_to_csv()` to return `False`. A failure in a non-essential table is recorded, while extraction continues for the remaining configured tables.

## 3.5 Repeated Runs and Output Replacement

The output CSV filenames are fixed. A later successful extraction overwrites the previous CSV for that table. The manifest is also written to the same path and replaced on each run. The audit log, in contrast, is appended to.

---

# 4. Pre-Extraction Validation Checks

The script performs the following checks before or during extraction:

| Check | Target | Actual behavior |
|---|---|---|
| Source connectivity | `gastokita.db` | Checks that the file exists, is readable, and accepts a read-only SQLite connection. |
| Required tables | Nine configured source tables | Checks each table against the names returned by `sqlite_master`. A missing table is blocked. |
| Required columns | `REQUIRED_COLUMNS` | Checks that every configured required column exists in the DataFrame. Missing columns block that table. |
| Primary key and row quality | `id`, numeric columns, mapped timestamp columns | Flags null or duplicate IDs, invalid non-null numeric values, and invalid timestamps. |
| Record counts | Rows returned by the query | Records `records_read`; records the full row count as extracted when staging succeeds. |
| Error-rate threshold | Each table | Blocks a table when its flagged-row ratio is at least 5%. |
| Essential-table content | `sale` and `fuel` | Blocks an essential table if it has zero valid candidate rows. |

If the database connectivity check fails, the script writes a database-level failure audit entry and returns `False` without proceeding to the table loop.

A table-level failure does not automatically stop attempts to extract the remaining tables.

---

# 5. Post-Extraction Validation and Reconciliation

The script records extraction counts and validation results for each table.

- `records_read` is the number of rows returned by the SQLite query.
- `records_extracted` is set to the full DataFrame row count when the CSV is successfully written.
- `records_rejected` is set to zero on successful staging. When the error-rate threshold or essential-table check blocks a table, it is set to the number of rows read.

The script does not independently reopen each CSV and compare its row count with the source. Therefore, the recorded counts are operational tracking values, not a separate source-to-file reconciliation test.

The manifest records, for each table:

- Extraction status (`EXTRACTED` or `BLOCKED`)
- Whether downstream quarantine is needed
- Number of flagged rows
- Number of rows read
- Calculated error rate
- Failure reason when blocked

The extraction stage does not perform business-level reconciliation, financial calculations, or foreign-key relationship checks. Those activities are outside the checks implemented in this script.

---

# 6. Extraction Metadata and Log Specification

## 6.1 Audit Log

The script appends one audit entry for each configured table to:

```text
logs/extraction.log
```

The log directory is created automatically when needed. A database connectivity failure also produces a database-level audit entry.

Each audit entry contains:

| Field | Purpose |
|---|---|
| `run_id` | Identifies the extraction run |
| `table_name` | Identifies the table or database-level operation |
| `start_time` | Start timestamp in UTC ISO 8601 format |
| `end_time` | End timestamp in UTC ISO 8601 format |
| `status` | `SUCCESS` or `FAILED` |
| `records_read` | Number of rows returned by the query |
| `records_extracted` | Number of rows staged to CSV |
| `records_rejected` | Rejection count recorded by the current logic |
| `extraction_window` | Observed timestamp range or `FULL_TABLE_DUMP` |
| `validation_results` | Validation outcome or failure description |
| `error_message` | Error detail, or `None` |
| `duration_seconds` | Time spent on the table operation |

The run ID is generated once per call to `extract_to_csv()`. Timestamps in the audit log and manifest are generated using UTC.

## 6.2 Extraction Manifest

The script writes a JSON manifest to:

```text
handover/extraction_manifest.json
```

The manifest contains the extraction run ID, generation timestamp, source database path, maximum error rate, list of blocked tables, list of tables needing quarantine, and per-table results.

The manifest is overwritten on each extraction run. It is intended to provide run-level and table-level information to the transformation stage.

---

# 7. Log Retention, Rejected Data, and Access

| Requirement | Current implementation |
|---|---|
| Audit log location | Local `logs/extraction.log` |
| Log behavior | Appends new audit entries |
| Automatic retention or deletion | Not implemented |
| Log rotation or archiving | Not implemented |
| Access control | Depends on operating-system permissions for the machine and directory |
| Rejected-row storage | No separate rejected-row or quarantine file is created by this script |
| Flagged-row information | Count and quarantine indicator are recorded in the JSON manifest |

When a table is below the 5% threshold but contains flagged rows, the entire DataFrame is still exported. The manifest indicates that the table needs quarantine handling in the transformation stage. If a table reaches the threshold, its CSV is removed and the table is marked as blocked.

The script does not automatically delete old audit entries or enforce a retention period.

---

# 8. Extraction Acceptance, Rollback, and Completion Rules

| Condition | Current behavior |
|---|---|
| Database file is missing or unreadable | A database-level failure is logged and the extraction function returns `False`. |
| A configured table is missing or cannot be read | That table is marked `BLOCKED`; processing continues with the next table. |
| Required columns are missing | That table is marked `BLOCKED`. |
| Error rate is at least 5% | The table is blocked and its staged CSV is removed if present. |
| An essential table has no valid candidate rows | The table is blocked; the overall function returns `False`. |
| A non-essential table fails | The failure is recorded; other tables are still processed. |
| A table passes its checks and CSV writing succeeds | The table is marked `EXTRACTED` in the manifest and `SUCCESS` in its audit entry. |

The script does not implement a transaction spanning all CSV files, automatic restoration of previously overwritten CSVs, or a separate global approval status. A failed table does not roll back CSV files already written for other tables.

The function returns `False` when source connectivity fails or an essential table fails. Otherwise, it returns `True`, even if one or more non-essential tables were blocked. The blocked-table list in the manifest and the audit log must therefore be reviewed before treating the full extraction package as complete.

---

# 9. Common Extraction Problems and Mitigation

| Problem | Possible cause | Impact | Mitigation |
|---|---|---|---|
| SQLite database not found or unreadable | `gastokita.db` is missing, path is incorrect, or file permissions prevent reading | Extraction stops before table processing | Confirm the database file is in the expected working directory and is readable. |
| Source table is missing | Table name differs from `SOURCE_TABLES` or database schema changed | The affected table is blocked | Verify the table name in the SQLite database and update the configuration if appropriate. |
| Required column is missing | Source schema changed or expected field is unavailable | The affected table is blocked | Compare the table schema with `REQUIRED_COLUMNS` and update the code or source schema as appropriate. |
| Duplicate or null IDs | Source records contain missing or repeated primary-key values | Rows are flagged; a table may be blocked if the threshold is reached | Review the affected source records and resolve the underlying data issue. |
| Invalid numeric value | A configured numeric field contains a non-numeric, non-null value | Rows are flagged for downstream quarantine | Review the source value and correct it or handle it in the transformation stage. |
| Invalid timestamp | A mapped timestamp cannot be parsed | The affected row is flagged | Check the source timestamp value and expected format. |
| Error rate reaches 5% | Too many rows are flagged in one table | The table is blocked and its staged CSV is removed | Review the flagged-row causes and rerun after resolving the data-quality issue. |
| Essential table has no valid rows | `sale` or `fuel` is empty or all its rows are flagged | The extraction function returns `False` | Verify the source data and essential-table availability. |
| CSV output failure | Directory permissions, disk space, or file access issue | The affected table is marked as failed | Check the `handover/` directory, available disk space, and audit log. |
| Scheduled extraction does not occur | The Python process or host is not running at the scheduled time | The scheduled run is missed | Keep the host and extraction process running, or configure an appropriate persistent execution environment. |
| Manifest is unavailable or outdated | The extraction did not reach manifest creation or the manifest path cannot be written | Downstream processing may lack current run metadata | Check the extraction output and filesystem permissions, then rerun after resolving the issue. |

---

## Summary

The GAStoKITA extraction script reads nine configured tables from the local `gastokita.db` SQLite database using read-only connections. It performs required-table and required-column checks, flags rows with null or duplicate IDs, invalid numeric values, or invalid timestamps, and enforces a 5% per-table error-rate threshold. Successful table results are written as CSV files in `handover/`, while run and table details are recorded in `handover/extraction_manifest.json` and `logs/extraction.log`.

The script performs one extraction immediately when launched and then schedules subsequent extractions every Sunday at 12:00 AM using the Asia/Manila timezone. The Python process must remain running for scheduled executions. Flagged rows in tables below the threshold remain in the staged CSV and are identified in the manifest for downstream quarantine handling; tables reaching the threshold are blocked.

The CSV files, manifest, and audit log provide the extracted data and traceability information for the Transformation Stage.
