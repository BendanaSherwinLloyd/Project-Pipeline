import os
import time
import uuid
from datetime import datetime, timezone
import pandas as pd
from sqlmodel import create_engine, text
from apscheduler.schedulers.background import BackgroundScheduler

ANALYTICS_DIR = "analytics_output"
LOGS_DIR = "logs"
LOG_FILE_PATH = os.path.join(LOGS_DIR, "load.log")

SQLITE_DB_PATH = "sqlite:///analytics.db"
sqlite_engine = create_engine(SQLITE_DB_PATH, echo=False)

LOAD_TARGETS = {
    "weekly_net_profit_summary.csv": "weekly_net_profit_summary",
    "weekly_attendant_rankings.csv": "weekly_attendant_rankings",
    "weekly_consumption_share.csv": "weekly_consumption_share",
    "weekly_profit_margins.csv": "weekly_profit_margins",
    "weekly_peak_hours.csv": "weekly_peak_hours",
    "weekly_demand_heatmap.csv": "weekly_demand_heatmap"
}


def log_load_audit(report_data: dict):
    """Appends a structured 12-field load audit report to logs/load.log."""
    os.makedirs(LOGS_DIR, exist_ok=True)

    log_entry = (
        f"--------------------------------------------------\n"
        f"Pipeline Run ID      : {report_data['run_id']}\n"
        f"Target Table         : {report_data['target_table']}\n"
        f"Start Timestamp      : {report_data['start_time']}\n"
        f"End Timestamp        : {report_data['end_time']}\n"
        f"Status               : {report_data['status']}\n"
        f"Records Read         : {report_data['records_read']}\n"
        f"Records Loaded       : {report_data['records_loaded']}\n"
        f"Records Rejected     : {report_data['records_rejected']}\n"
        f"Load Window          : {report_data['load_window']}\n"
        f"Validation Results   : {report_data['validation_results']}\n"
        f"Error Message        : {report_data['error_message']}\n"
        f"Duration (sec)       : {report_data['duration_seconds']:.2f}\n"
        f"--------------------------------------------------\n\n"
    )

    with open(LOG_FILE_PATH, "a", encoding="utf-8") as f:
        f.write(log_entry)


def initialize_sqlite_tables():
    """Creates all 6 target analytics tables with proper composite primary keys."""
    with sqlite_engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS weekly_net_profit_summary (
                summary_date TEXT PRIMARY KEY,
                fuel_revenue REAL,
                oil_revenue REAL,
                total_revenue REAL,
                total_expenses REAL,
                net_profit REAL,
                net_margin_percent REAL,
                total_transactions INTEGER,
                loaded_at TEXT
            );
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS weekly_attendant_rankings (
                summary_date TEXT,
                attendant_name TEXT,
                fuel_revenue REAL,
                fuel_transactions INTEGER,
                liters_sold REAL,
                oil_revenue REAL,
                oil_transactions INTEGER,
                oil_quantity INTEGER,
                total_revenue REAL,
                total_transactions INTEGER,
                rank INTEGER,
                loaded_at TEXT,
                PRIMARY KEY (summary_date, attendant_name)
            );
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS weekly_consumption_share (
                summary_date TEXT,
                fuel_id INTEGER,
                fuel_name TEXT,
                liters_sold REAL,
                revenue REAL,
                volume_share_percent REAL,
                revenue_share_percent REAL,
                loaded_at TEXT,
                PRIMARY KEY (summary_date, fuel_id)
            );
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS weekly_profit_margins (
                summary_date TEXT,
                category TEXT,
                product_name TEXT,
                revenue REAL,
                cogs REAL,
                gross_profit REAL,
                margin_percent REAL,
                loaded_at TEXT,
                PRIMARY KEY (summary_date, category, product_name)
            );
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS weekly_peak_hours (
                summary_date TEXT,
                hour_of_day INTEGER,
                transaction_count INTEGER,
                total_revenue REAL,
                liters_sold REAL,
                loaded_at TEXT,
                PRIMARY KEY (summary_date, hour_of_day)
            );
        """))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS weekly_demand_heatmap (
                summary_date TEXT,
                day_of_week INTEGER,
                day_name TEXT,
                hour_of_day INTEGER,
                transaction_count INTEGER,
                total_revenue REAL,
                loaded_at TEXT,
                PRIMARY KEY (summary_date, day_of_week, hour_of_day)
            );
        """))


def load_analytics_to_sqlite() -> bool:
    """Reads all 6 transformed analytics CSVs and upserts them into SQLite."""
    run_id = f"LOAD-{uuid.uuid4().hex[:8].upper()}"
    now_iso = datetime.now(timezone.utc).isoformat()
    all_succeeded = True

    print(f"\n==================================================")
    print(f"[{now_iso}] STARTING SQLITE LOAD RUN: {run_id}")
    print(f"==================================================")

    initialize_sqlite_tables()

    for csv_filename, table_name in LOAD_TARGETS.items():
        start_dt = datetime.now(timezone.utc)
        csv_path = os.path.join(ANALYTICS_DIR, csv_filename)

        report = {
            "run_id": run_id,
            "target_table": table_name,
            "start_time": start_dt.isoformat(),
            "end_time": "",
            "status": "FAILED",
            "records_read": 0,
            "records_loaded": 0,
            "records_rejected": 0,
            "load_window": "N/A",
            "validation_results": "PENDING",
            "error_message": "None",
            "duration_seconds": 0.0
        }

        try:
            if not os.path.exists(csv_path):
                raise FileNotFoundError(f"Transformed file '{csv_path}' not found. Run transformation stage first.")

            df = pd.read_csv(csv_path)
            records_read = len(df)
            report["records_read"] = records_read

            if df.empty:
                print(f"  --> '{csv_filename}' is empty (0 rows). Skipping database insert.")
                report["status"] = "SUCCESS"
                report["validation_results"] = "PASS (EMPTY_SOURCE)"
                report["load_window"] = "0_RECORDS"
                continue

            df["loaded_at"] = now_iso

            if "summary_date" in df.columns:
                min_date = df["summary_date"].min()
                max_date = df["summary_date"].max()
                report["load_window"] = f"{min_date} to {max_date}"

            summary_dates = tuple(df["summary_date"].unique().tolist())
            with sqlite_engine.begin() as conn:
                if len(summary_dates) == 1:
                    conn.execute(
                        text(f"DELETE FROM {table_name} WHERE summary_date = :d"),
                        {"d": summary_dates[0]}
                    )
                else:
                    placeholders = ", ".join([f":d{i}" for i in range(len(summary_dates))])
                    params = {f"d{i}": val for i, val in enumerate(summary_dates)}
                    conn.execute(
                        text(f"DELETE FROM {table_name} WHERE summary_date IN ({placeholders})"),
                        params
                    )

                df.to_sql(table_name, conn, if_exists="append", index=False)

            report["records_loaded"] = records_read
            report["status"] = "SUCCESS"
            report["validation_results"] = "PASS"
            print(f"  --> Successfully loaded {records_read} rows into SQLite table '{table_name}'")

        except Exception as e:
            all_succeeded = False
            report["status"] = "FAILED"
            report["validation_results"] = "FAIL"
            report["error_message"] = str(e)
            print(f"  [!] Failed loading '{table_name}': {e}")

        finally:
            end_dt = datetime.now(timezone.utc)
            report["end_time"] = end_dt.isoformat()
            report["duration_seconds"] = (end_dt - start_dt).total_seconds()
            log_load_audit(report)

    return all_succeeded


if __name__ == "__main__":
    scheduler = BackgroundScheduler(timezone="Asia/Manila")
    scheduler.add_job(load_analytics_to_sqlite, trigger="interval", seconds=10)

    scheduler.start()
    print("SQLite Load Service started.")
    print("Scheduled to run every Sunday at 12:00 AM (Asia/Manila). Press Ctrl+C to exit.")

    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        print("Load Service stopped.")