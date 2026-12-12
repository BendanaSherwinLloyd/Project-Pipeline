import time
from datetime import datetime, timezone
from apscheduler.schedulers.background import BackgroundScheduler
from extract import extract_to_csv
from transformation import compute_analytics
from load import load_analytics_to_sqlite

PIPELINE_TIMEZONE = "Asia/Manila"


def run_full_etl():
    now = datetime.now(timezone.utc)
    print("\n=======================================================")
    print(f"[{now.isoformat()}] STARTING FULL ETL PIPELINE (E -> T -> L)")
    print("=======================================================")

    print("\n[STAGE 1/3] Running Extraction...")
    if extract_to_csv() is False:
        print("[!] Pipeline halted at Stage 1 (Extraction). Check logs/extraction.log.")
        return False

    print("\n[STAGE 2/3] Running Transformation & Validation...")
    if compute_analytics() is False:
        print("[!] Pipeline halted at Stage 2 (Transformation). Check logs/transformation.log.")
        return False

    print("\n[STAGE 3/3] Running SQLite Load...")
    if load_analytics_to_sqlite() is False:
        print("[!] Pipeline halted at Stage 3 (Load). Check logs/load.log.")
        return False

    print("\n[✓] FULL ETL PIPELINE COMPLETED SUCCESSFULLY.")
    return True


if __name__ == "__main__":
    run_full_etl()

    scheduler = BackgroundScheduler(timezone=PIPELINE_TIMEZONE)
    scheduler.add_job(
        run_full_etl,
        trigger="cron",
        day_of_week="sun",
        hour=0,
        minute=0,
        second=0,
        id="weekly_etl_pipeline",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600
    )

    scheduler.start()
    next_run = scheduler.get_job("weekly_etl_pipeline").next_run_time
    print(f"\nMaster ETL Service started ({PIPELINE_TIMEZONE}).")
    print(f"Next scheduled run: {next_run.isoformat()}")
    print("Press Ctrl+C to exit.")

    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        print("Master ETL Service stopped.")