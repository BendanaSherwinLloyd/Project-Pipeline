import os
import json
import time
import uuid
import sqlite3
from datetime import datetime, timezone
import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler

SOURCE_DB_PATH = "gastokita.db"
STAGING_DIR = "handover"
MANIFEST_PATH = os.path.join(STAGING_DIR, "extraction_manifest.json")
LOGS_DIR = "logs"
LOG_FILE_PATH = os.path.join(LOGS_DIR, "extraction.log")

MAX_ERROR_RATE = 0.05

SOURCE_TABLES = [
    "sale",
    "oil_sale",
    "fuel",
    "oil_product",
    "fuel_sale_batch",
    "fuel_batch",
    "expense",
    "restockLog",
    "oil_restock_log"
]

REQUIRED_COLUMNS = {
    "sale": ["id", "fuel_id", "sold_at", "liters_sold", "total_amount"],
    "oil_sale": ["id", "oil_product_id", "sold_at", "quantity", "total_amount"],
    "fuel": ["id", "name", "price"],
    "oil_product": ["id", "brand", "name", "cost", "price"],
    "fuel_sale_batch": ["id", "sale_id", "batch_id", "liters_consumed"],
    "fuel_batch": ["id", "fuel_id", "liters_initial", "liters_remaining", "cost_per_liter"],
    "expense": ["id", "amount", "category", "expense_date"],
    "restockLog": ["id", "fuel_id", "liters_added", "cost"],
    "oil_restock_log": ["id", "oil_product_id", "quantity_added", "total_cost"]
}

NUMERIC_COLUMNS = {
    "sale": ["id", "fuel_id", "liters_sold", "total_amount"],
    "oil_sale": ["id", "oil_product_id", "quantity", "total_amount"],
    "fuel": ["id", "price"],
    "oil_product": ["id", "cost", "price"],
    "fuel_sale_batch": ["id", "sale_id", "batch_id", "liters_consumed"],
    "fuel_batch": ["id", "fuel_id", "liters_initial", "liters_remaining", "cost_per_liter"],
    "expense": ["id", "amount"],
    "restockLog": ["id", "fuel_id", "liters_added", "cost"],
    "oil_restock_log": ["id", "oil_product_id", "quantity_added", "total_cost"]
}

PRIMARY_KEYS = {t: "id" for t in SOURCE_TABLES}
ESSENTIAL_TABLES = {"sale", "fuel"}

TIMESTAMP_COLUMNS = {
    "sale": "sold_at",
    "oil_sale": "sold_at",
    "expense": "expense_date"
}

VALIDATION_CHECKS = [
    {
        "name": "CHK_01_SOURCE_CONNECTIVITY",
        "target": f"SQLite Database ('{SOURCE_DB_PATH}')",
        "purpose": "Verify SQLite database file exists, is readable, and accepts connections prior to extraction",
        "measurable_criteria": f"File '{SOURCE_DB_PATH}' exists and opens a valid SQLite connection"
    },
    {
        "name": "CHK_02_REQUIRED_TABLES",
        "target": "SOURCE_TABLES (9 SQLite tables)",
        "purpose": "Confirm all expected operational tables exist in the SQLite database",
        "measurable_criteria": "All 9 expected tables exist in sqlite_master (missing_tables == 0)"
    },
    {
        "name": "CHK_03_REQUIRED_COLUMNS",
        "target": "REQUIRED_COLUMNS per table",
        "purpose": "Verify all mandatory schema attributes exist before staging to handover/",
        "measurable_criteria": "Missing column count == 0 for every extracted table"
    },
    {
        "name": "CHK_04_PK_UNIQUENESS_AND_QUARANTINE_DETECTION",
        "target": "Primary key ('id') and numeric/date fields per table",
        "purpose": "Detect and count records requiring quarantine without altering rows",
        "measurable_criteria": "Flagged rows counted and recorded in extraction_manifest.json for transformation"
    },
    {
        "name": "CHK_05_RECORD_COUNTS",
        "target": "Source SQLite row count vs. Staged rows",
        "purpose": "Ensure full record count reconciliation and non-empty essential tables",
        "measurable_criteria": "records_extracted == records_read AND essential tables have >= 1 valid row"
    },
    {
        "name": "CHK_06_ERROR_RATE_THRESHOLD",
        "target": f"Per-table error ratio (Max {MAX_ERROR_RATE:.0%})",
        "purpose": f"Block extraction of any single table whose error rate reaches >= {MAX_ERROR_RATE:.0%} without halting healthy tables",
        "measurable_criteria": f"error_rate = (flagged_rows / records_read) < {MAX_ERROR_RATE:.2f} per table"
    }
]


def log_audit_report(report_data: dict):
    os.makedirs(LOGS_DIR, exist_ok=True)
    log_entry = (
        f"--------------------------------------------------\n"
        f"Pipeline Run ID   : {report_data['run_id']}\n"
        f"Table Name        : {report_data['table_name']}\n"
        f"Start Timestamp   : {report_data['start_time']}\n"
        f"End Timestamp     : {report_data['end_time']}\n"
        f"Status            : {report_data['status']}\n"
        f"Records Read      : {report_data['records_read']}\n"
        f"Records Extracted : {report_data['records_extracted']}\n"
        f"Records Rejected  : {report_data['records_rejected']}\n"
        f"Extraction Window : {report_data['extraction_window']}\n"
        f"Validation Results: {report_data['validation_results']}\n"
        f"Error Message     : {report_data['error_message']}\n"
        f"Duration (sec)    : {report_data['duration_seconds']:.2f}\n"
        f"--------------------------------------------------\n\n"
    )
    with open(LOG_FILE_PATH, "a", encoding="utf-8") as f:
        f.write(log_entry)


def check_source_connectivity() -> tuple[bool, str]:
    if not os.path.isfile(SOURCE_DB_PATH) or not os.access(SOURCE_DB_PATH, os.R_OK):
        return False, f"FAIL (SQLite database '{SOURCE_DB_PATH}' not found or unreadable)"
    try:
        with sqlite3.connect(f"file:{SOURCE_DB_PATH}?mode=ro", uri=True) as conn:
            conn.execute("SELECT 1;")
        return True, f"PASS (SQLite database '{SOURCE_DB_PATH}' accessible)"
    except sqlite3.Error as db_err:
        return False, f"FAIL (SQLite connection error on '{SOURCE_DB_PATH}': {db_err})"


def get_existing_sqlite_tables(conn: sqlite3.Connection) -> set[str]:
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table';")
    return {row[0] for row in cursor.fetchall()}


def extract_to_csv():
    """
    Extracts tables from a local SQLite database, validates schema and row quality per table,
    enforces the per-table error threshold, stages clean CSVs to handover/, and writes
    handover/extraction_manifest.json for transformation.py.
    """
    os.makedirs(STAGING_DIR, exist_ok=True)
    run_id = f"RUN-{uuid.uuid4().hex[:8].upper()}"
    run_start = datetime.now(timezone.utc)

    print(f"\n==================================================")
    print(f"[{run_start.isoformat()}] STARTING SQLITE EXTRACTION RUN: {run_id}")
    print(f"==================================================")

    print("Active Extraction Validation Checks:")
    for chk in VALIDATION_CHECKS:
        print(f"  - [{chk['name']}] Target: {chk['target']} | Criteria: {chk['measurable_criteria']}")

    conn_ok, conn_msg = check_source_connectivity()
    if not conn_ok:
        end_dt = datetime.now(timezone.utc)
        print(f"  [!] Source Connectivity Check Failed: {conn_msg}")
        log_audit_report({
            "run_id": run_id,
            "table_name": "SQLITE_DATABASE",
            "start_time": run_start.isoformat(),
            "end_time": end_dt.isoformat(),
            "status": "FAILED",
            "records_read": 0,
            "records_extracted": 0,
            "records_rejected": 0,
            "extraction_window": "N/A",
            "validation_results": f"CHK_01_SOURCE_CONNECTIVITY: {conn_msg}",
            "error_message": conn_msg,
            "duration_seconds": (end_dt - run_start).total_seconds()
        })
        return False

    essential_failed = False
    blocked_tables = []
    tables_needing_quarantine = {}
    manifest_tables = {}

    with sqlite3.connect(f"file:{SOURCE_DB_PATH}?mode=ro", uri=True) as conn:
        existing_tables = get_existing_sqlite_tables(conn)

        for table_name in SOURCE_TABLES:
            start_dt = datetime.now(timezone.utc)
            staged_csv_path = os.path.join(STAGING_DIR, f"{table_name}.csv")

            report = {
                "run_id": run_id,
                "table_name": table_name,
                "start_time": start_dt.isoformat(),
                "end_time": "",
                "status": "FAILED",
                "records_read": 0,
                "records_extracted": 0,
                "records_rejected": 0,
                "extraction_window": "N/A",
                "validation_results": "PENDING",
                "error_message": "None",
                "duration_seconds": 0.0
            }

            try:
                print(f"\nExtracting & inspecting SQLite table: '{table_name}'...")

                if table_name not in existing_tables:
                    raise ValueError(f"CHK_02_REQUIRED_TABLES FAIL: Missing table '{table_name}' in '{SOURCE_DB_PATH}'")

                try:
                    df = pd.read_sql_query(f'SELECT * FROM "{table_name}"', conn)
                except Exception as read_err:
                    raise ValueError(f"CHK_02_REQUIRED_TABLES FAIL: Failed reading SQLite table '{table_name}' ({read_err})")

                records_read = len(df)
                report["records_read"] = records_read

                req_cols = REQUIRED_COLUMNS.get(table_name, [])
                missing_cols = [c for c in req_cols if c not in df.columns]
                if missing_cols:
                    raise ValueError(f"CHK_03_REQUIRED_COLUMNS FAIL: Missing columns {missing_cols}")

                bad_mask = pd.Series(False, index=df.index)
                pk = PRIMARY_KEYS[table_name]
                null_pk_mask = df[pk].isna()
                dup_pk_mask = ~null_pk_mask & df[pk].duplicated(keep="first")
                bad_mask = bad_mask | null_pk_mask | dup_pk_mask

                for num_col in NUMERIC_COLUMNS.get(table_name, []):
                    coerced = pd.to_numeric(df[num_col], errors="coerce")
                    bad_num_mask = df[num_col].notna() & coerced.isna()
                    bad_mask = bad_mask | bad_num_mask

                ts_col = TIMESTAMP_COLUMNS.get(table_name)
                if ts_col and ts_col in df.columns:
                    parsed_dt = pd.to_datetime(df[ts_col], utc=True, errors="coerce")
                    bad_dt_mask = parsed_dt.isna()
                    bad_mask = bad_mask | bad_dt_mask

                quarantine_needed_count = int(bad_mask.sum())
                valid_candidate_count = records_read - quarantine_needed_count

                error_rate = (quarantine_needed_count / records_read) if records_read > 0 else 1.0
                if error_rate >= MAX_ERROR_RATE:
                    report["records_rejected"] = records_read
                    if os.path.exists(staged_csv_path):
                        os.remove(staged_csv_path)
                    raise ValueError(
                        f"CHK_06_ERROR_RATE_THRESHOLD FAIL: Table '{table_name}' reached {error_rate:.1%} errors "
                        f"({quarantine_needed_count}/{records_read} rows >= {MAX_ERROR_RATE:.0%} limit). Table extraction aborted."
                    )

                if table_name in ESSENTIAL_TABLES and valid_candidate_count == 0:
                    report["records_rejected"] = records_read
                    if os.path.exists(staged_csv_path):
                        os.remove(staged_csv_path)
                    raise ValueError(
                        f"CHK_05_RECORD_COUNTS FAIL: Essential table '{table_name}' has 0 valid rows."
                    )

                df.to_csv(staged_csv_path, index=False)
                report["records_extracted"] = records_read
                report["records_rejected"] = 0

                needs_quarantine = quarantine_needed_count > 0
                if needs_quarantine:
                    tables_needing_quarantine[table_name] = quarantine_needed_count

                manifest_tables[table_name] = {
                    "status": "EXTRACTED",
                    "needs_quarantine": needs_quarantine,
                    "flagged_rows_count": quarantine_needed_count,
                    "records_read": records_read,
                    "error_rate": round(error_rate, 4)
                }

                if ts_col and ts_col in df.columns and not df.empty:
                    valid_dates = pd.to_datetime(df[ts_col], errors="coerce").dropna()
                    report["extraction_window"] = f"{valid_dates.min()} to {valid_dates.max()}" if not valid_dates.empty else "NO_VALID_TIMESTAMPS"
                else:
                    report["extraction_window"] = "FULL_TABLE_DUMP"

                report["status"] = "SUCCESS"
                if needs_quarantine:
                    report["validation_results"] = (
                        f"PASS_NEEDS_QUARANTINE ({quarantine_needed_count}/{records_read} rows flagged [{error_rate:.1%} < {MAX_ERROR_RATE:.0%}] -> forwarded to transformation)"
                    )
                    print(
                        f"  --> Staged {records_read} rows to '{staged_csv_path}' "
                        f"[Flagged {quarantine_needed_count} rows needing quarantine ({error_rate:.1%})]"
                    )
                else:
                    report["validation_results"] = (
                        f"PASS (CHK_01..06 OK | 0 rows needing quarantine | {records_read}/{records_read} rows)"
                    )
                    print(f"  --> Staged {records_read}/{records_read} clean rows to '{staged_csv_path}'")

            except Exception as e:
                blocked_tables.append(table_name)
                if table_name in ESSENTIAL_TABLES:
                    essential_failed = True
                if os.path.exists(staged_csv_path):
                    os.remove(staged_csv_path)
                manifest_tables[table_name] = {
                    "status": "BLOCKED",
                    "needs_quarantine": False,
                    "flagged_rows_count": 0,
                    "records_read": report["records_read"],
                    "error_rate": 1.0,
                    "reason": str(e)
                }
                report["status"] = "FAILED"
                report["validation_results"] = "FAIL"
                report["error_message"] = str(e)
                print(f"  [!] Blocked/Failed '{table_name}': {e}")

            finally:
                end_dt = datetime.now(timezone.utc)
                report["end_time"] = end_dt.isoformat()
                report["duration_seconds"] = (end_dt - start_dt).total_seconds()
                log_audit_report(report)

    manifest = {
        "extraction_run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_database": SOURCE_DB_PATH,
        "max_error_rate": MAX_ERROR_RATE,
        "blocked_tables": blocked_tables,
        "tables_needing_quarantine": list(tables_needing_quarantine.keys()),
        "tables": manifest_tables
    }
    with open(MANIFEST_PATH, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, indent=2)

    print(
        f"\n[SUMMARY] Extraction Run {run_id} Complete | "
        f"Manifest saved to '{MANIFEST_PATH}' | "
        f"Needs Quarantine (<{MAX_ERROR_RATE:.0%}): {tables_needing_quarantine if tables_needing_quarantine else 'None'} | "
        f"Blocked (>={MAX_ERROR_RATE:.0%}): {blocked_tables if blocked_tables else 'None'}"
    )
    return not essential_failed


if __name__ == "__main__":
    extract_to_csv()

    scheduler = BackgroundScheduler()
    scheduler.add_job(extract_to_csv, trigger="interval", seconds=10)
    scheduler.start()
    print("SQLite Extraction Validation Service started. Press Ctrl+C to exit.")

    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        print("Extraction Service stopped.")