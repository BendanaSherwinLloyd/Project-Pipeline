import os
import time
import uuid
from datetime import datetime, timedelta, timezone
import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler

RAW_STAGING_DIR = "raw_data"
TRANSFORMED_DIR = "transformed"
ANALYTICS_DIR = "analytics_output"
LOGS_DIR = "logs"
LOG_FILE_PATH = os.path.join(LOGS_DIR, "transformation.log")

REQUIRED_SCHEMA = {
    "sale": ["id", "fuel_id", "sold_at", "liters_sold", "total_amount", "attendant_name"],
    "oil_sale": ["id", "oil_product_id", "sold_at", "quantity", "total_amount", "attendant_name"],
    "fuel": ["id", "name"],
    "oil_product": ["id", "brand", "name", "cost"],
    "fuel_sale_batch": ["sale_id", "batch_id", "liters_consumed"],
    "fuel_batch": ["id", "fuel_id", "cost_per_liter"],
    "expense": ["id", "amount", "category", "expense_date"]
}

PRIMARY_KEYS = {
    "sale": "id",
    "oil_sale": "id",
    "fuel": "id",
    "oil_product": "id",
    "fuel_sale_batch": "sale_id",
    "fuel_batch": "id",
    "expense": "id"
}

def prepare_transformed_files():
    """Reads all 7 raw CSVs, verifies schema, drops null keys, and outputs clean CSVs."""
    os.makedirs(TRANSFORMED_DIR, exist_ok=True)
    
    for table_name, cols in REQUIRED_SCHEMA.items():
        raw_csv_path = os.path.join(RAW_STAGING_DIR, f"{table_name}.csv")
        
        if not os.path.exists(raw_csv_path):
            print(f"  [!] Missing raw file: '{raw_csv_path}'. Ensure extraction stage ran!")
            return False
            
        df_raw = pd.read_csv(raw_csv_path)
        
        missing_cols = [c for c in cols if c not in df_raw.columns]
        if missing_cols:
            print(f"  [!] Missing columns in '{table_name}': {missing_cols}")
            return False

        pk = PRIMARY_KEYS[table_name]
        df_clean = df_raw[cols].dropna(subset=[pk]).copy()
        output_csv_path = os.path.join(TRANSFORMED_DIR, f"{table_name}.csv")
        df_clean.to_csv(output_csv_path, index=False)
        print(f"  --> Prepared '{output_csv_path}' ({len(df_clean)} rows)")

    return True

def log_transformation_audit(report_data: dict):
    """Appends a structured 12-field audit report to logs/transformation.log."""
    os.makedirs(LOGS_DIR, exist_ok=True)
    
    log_entry = (
        f"--------------------------------------------------\n"
        f"Pipeline Run ID      : {report_data['run_id']}\n"
        f"Metric Target        : {report_data['metric_target']}\n"
        f"Start Timestamp      : {report_data['start_time']}\n"
        f"End Timestamp        : {report_data['end_time']}\n"
        f"Status               : {report_data['status']}\n"
        f"Records Processed    : {report_data['records_processed']}\n"
        f"Summaries Generated  : {report_data['summaries_generated']}\n"
        f"Records Rejected     : {report_data['rejected_records']}\n"
        f"Output Destination   : {report_data['target_dest']}\n"
        f"Validation Results   : {report_data['validation_results']}\n"
        f"Error Message        : {report_data['error_message']}\n"
        f"Duration (sec)       : {report_data['duration_seconds']:.2f}\n"
        f"--------------------------------------------------\n\n"
    )
    
    with open(LOG_FILE_PATH, "a") as f:
        f.write(log_entry)

def _save_and_log(run_id, metric_name, csv_filename, records_processed, compute_fn):
    """Helper wrapper to execute a metric calculation, export CSV, and log 12 audit fields."""
    start_dt = datetime.now(timezone.utc)
    out_path = os.path.join(ANALYTICS_DIR, csv_filename)
    report = {
        "run_id": run_id,
        "metric_target": metric_name,
        "start_time": start_dt.isoformat(),
        "end_time": "",
        "status": "FAILED",
        "records_processed": records_processed,
        "summaries_generated": 0,
        "rejected_records": 0,
        "target_dest": out_path,
        "validation_results": "PENDING",
        "error_message": "None",
        "duration_seconds": 0.0
    }

    try:
        result_df = compute_fn()
        result_df.to_csv(out_path, index=False)
        print(f"  --> Saved '{out_path}' ({len(result_df)} rows)")

        report["summaries_generated"] = len(result_df)
        report["status"] = "SUCCESS"
        report["validation_results"] = "PASS" if not result_df.empty else "PASS (EMPTY_WINDOW)"
    except Exception as e:
        report["status"] = "FAILED"
        report["validation_results"] = "FAIL"
        report["error_message"] = str(e)
        print(f"  [!] Failed '{metric_name}': {e}")
    finally:
        end_dt = datetime.now(timezone.utc)
        report["end_time"] = end_dt.isoformat()
        report["duration_seconds"] = (end_dt - start_dt).total_seconds()
        log_transformation_audit(report)

def compute_analytics():
    os.makedirs(ANALYTICS_DIR, exist_ok=True)
    run_id = f"ANLYT-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(timezone.utc)
    week_start = now - timedelta(days=7)
    summary_date = str(now.date())

    print(f"\n==================================================")
    print(f"[{now.isoformat()}] STARTING FULL ANALYTICS COMPUTATION: {run_id}")
    print(f"==================================================")

    if not prepare_transformed_files():
        print("  [!] Aborting computation due to missing raw staging files.")
        return

    sales_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "sale.csv"))
    oil_sales_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "oil_sale.csv"))
    fuel_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "fuel.csv"))
    oil_prod_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "oil_product.csv"))
    fsb_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "fuel_sale_batch.csv"))
    fb_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "fuel_batch.csv"))
    expense_df = pd.read_csv(os.path.join(TRANSFORMED_DIR, "expense.csv"))
    sales_df["sold_at"] = pd.to_datetime(sales_df["sold_at"], utc=True)
    oil_sales_df["sold_at"] = pd.to_datetime(oil_sales_df["sold_at"], utc=True)
    expense_df["expense_date"] = pd.to_datetime(expense_df["expense_date"], utc=True)
    recent_sales = sales_df[sales_df["sold_at"] >= week_start].copy()
    recent_oil = oil_sales_df[oil_sales_df["sold_at"] >= week_start].copy()
    recent_expenses = expense_df[expense_df["expense_date"] >= week_start].copy()

    def calc_net_profit():
        fuel_rev = float(recent_sales["total_amount"].sum()) if not recent_sales.empty else 0.0
        oil_rev = float(recent_oil["total_amount"].sum()) if not recent_oil.empty else 0.0
        total_rev = fuel_rev + oil_rev
        total_exp = float(recent_expenses["amount"].sum()) if not recent_expenses.empty else 0.0
        net_profit = total_rev - total_exp
        net_margin = (net_profit / total_rev * 100) if total_rev > 0 else 0.0

        return pd.DataFrame([{
            "summary_date": summary_date,
            "fuel_revenue": round(fuel_rev, 2),
            "oil_revenue": round(oil_rev, 2),
            "total_revenue": round(total_rev, 2),
            "total_expenses": round(total_exp, 2),
            "net_profit": round(net_profit, 2),
            "net_margin_percent": round(net_margin, 2),
            "total_transactions": len(recent_sales) + len(recent_oil)
        }])

    _save_and_log(
        run_id, "weekly_net_profit_summary", "weekly_net_profit_summary.csv",
        len(recent_sales) + len(recent_oil) + len(recent_expenses), calc_net_profit
    )

    def calc_attendants():
        cols = [
            "attendant_name", "fuel_revenue", "fuel_transactions", "liters_sold",
            "oil_revenue", "oil_transactions", "oil_quantity", "total_revenue",
            "total_transactions", "rank", "summary_date"
        ]
        if recent_sales.empty and recent_oil.empty:
            return pd.DataFrame(columns=cols)

        fuel_att = recent_sales.groupby("attendant_name").agg(
            fuel_revenue=("total_amount", "sum"),
            fuel_transactions=("id", "count"),
            liters_sold=("liters_sold", "sum")
        ).reset_index() if not recent_sales.empty else pd.DataFrame(columns=["attendant_name", "fuel_revenue", "fuel_transactions", "liters_sold"])

        oil_att = recent_oil.groupby("attendant_name").agg(
            oil_revenue=("total_amount", "sum"),
            oil_transactions=("id", "count"),
            oil_quantity=("quantity", "sum")
        ).reset_index() if not recent_oil.empty else pd.DataFrame(columns=["attendant_name", "oil_revenue", "oil_transactions", "oil_quantity"])

        merged = pd.merge(fuel_att, oil_att, on="attendant_name", how="outer").fillna(0)
        merged["total_revenue"] = merged["fuel_revenue"] + merged["oil_revenue"]
        merged["total_transactions"] = merged["fuel_transactions"] + merged["oil_transactions"]
        merged.sort_values(by="total_revenue", ascending=False, inplace=True)
        merged["rank"] = range(1, len(merged) + 1)
        merged["summary_date"] = summary_date
        return merged[cols]

    _save_and_log(
        run_id, "weekly_attendant_rankings", "weekly_attendant_rankings.csv",
        len(recent_sales) + len(recent_oil), calc_attendants
    )

    def calc_consumption_share():
        cols = ["summary_date", "fuel_id", "fuel_name", "liters_sold", "revenue", "volume_share_percent", "revenue_share_percent"]
        if recent_sales.empty:
            return pd.DataFrame(columns=cols)

        grouped = recent_sales.groupby("fuel_id").agg(
            liters_sold=("liters_sold", "sum"),
            revenue=("total_amount", "sum")
        ).reset_index()

        merged = pd.merge(grouped, fuel_df, left_on="fuel_id", right_on="id", how="left")
        merged["fuel_name"] = merged["name"].fillna("Unknown Fuel")

        total_liters = merged["liters_sold"].sum()
        total_rev = merged["revenue"].sum()

        merged["volume_share_percent"] = ((merged["liters_sold"] / total_liters) * 100).round(2) if total_liters > 0 else 0.0
        merged["revenue_share_percent"] = ((merged["revenue"] / total_rev) * 100).round(2) if total_rev > 0 else 0.0
        merged["summary_date"] = summary_date
        return merged[cols]

    _save_and_log(
        run_id, "weekly_consumption_share", "weekly_consumption_share.csv",
        len(recent_sales), calc_consumption_share
    )

    def calc_profit_margins():
        cols = ["summary_date", "category", "product_name", "revenue", "cogs", "gross_profit", "margin_percent"]
        rows = []

        if not recent_sales.empty:
            batch_costs = pd.merge(fsb_df, fb_df, left_on="batch_id", right_on="id", how="inner")
            batch_costs["batch_cogs"] = batch_costs["liters_consumed"] * batch_costs["cost_per_liter"]
            sale_cogs = batch_costs.groupby("sale_id")["batch_cogs"].sum().reset_index()

            sales_with_cogs = pd.merge(recent_sales, sale_cogs, left_on="id", right_on="sale_id", how="left")
            sales_with_cogs["batch_cogs"] = sales_with_cogs["batch_cogs"].fillna(0.0)

            fuel_grouped = sales_with_cogs.groupby("fuel_id").agg(
                revenue=("total_amount", "sum"),
                cogs=("batch_cogs", "sum")
            ).reset_index()
            fuel_grouped = pd.merge(fuel_grouped, fuel_df, left_on="fuel_id", right_on="id", how="left")

            for _, r in fuel_grouped.iterrows():
                rev = float(r["revenue"])
                cogs = float(r["cogs"])
                gp = rev - cogs
                margin = (gp / rev * 100) if rev > 0 else 0.0
                rows.append({
                    "summary_date": summary_date,
                    "category": "Fuel",
                    "product_name": r["name"] if pd.notna(r["name"]) else f"Fuel #{r['fuel_id']}",
                    "revenue": round(rev, 2),
                    "cogs": round(cogs, 2),
                    "gross_profit": round(gp, 2),
                    "margin_percent": round(margin, 2)
                })

        if not recent_oil.empty:
            oil_merged = pd.merge(recent_oil, oil_prod_df, left_on="oil_product_id", right_on="id", how="left")
            oil_merged["line_cogs"] = oil_merged["quantity"] * oil_merged["cost"].fillna(0.0)
            oil_merged["full_name"] = oil_merged["brand"].fillna("") + " " + oil_merged["name"].fillna("Unknown Oil")

            oil_grouped = oil_merged.groupby(["oil_product_id", "full_name"]).agg(
                revenue=("total_amount", "sum"),
                cogs=("line_cogs", "sum")
            ).reset_index()

            for _, r in oil_grouped.iterrows():
                rev = float(r["revenue"])
                cogs = float(r["cogs"])
                gp = rev - cogs
                margin = (gp / rev * 100) if rev > 0 else 0.0
                rows.append({
                    "summary_date": summary_date,
                    "category": "Oil",
                    "product_name": r["full_name"].strip(),
                    "revenue": round(rev, 2),
                    "cogs": round(cogs, 2),
                    "gross_profit": round(gp, 2),
                    "margin_percent": round(margin, 2)
                })

        return pd.DataFrame(rows, columns=cols)

    _save_and_log(
        run_id, "weekly_profit_margins", "weekly_profit_margins.csv",
        len(recent_sales) + len(recent_oil), calc_profit_margins
    )

    def _get_ph_combined_sales():
        frames = []
        if not recent_sales.empty:
            s = recent_sales[["sold_at", "total_amount", "liters_sold"]].copy()
            s["sold_at_ph"] = s["sold_at"].dt.tz_convert("Asia/Manila")
            frames.append(s)
        if not recent_oil.empty:
            o = recent_oil[["sold_at", "total_amount"]].copy()
            o["liters_sold"] = 0.0
            o["sold_at_ph"] = o["sold_at"].dt.tz_convert("Asia/Manila")
            frames.append(o)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    combined_ph = _get_ph_combined_sales()

    def calc_peak_hours():
        cols = ["summary_date", "hour_of_day", "transaction_count", "total_revenue", "liters_sold"]
        if combined_ph.empty:
            return pd.DataFrame(columns=cols)

        combined_ph["hour_of_day"] = combined_ph["sold_at_ph"].dt.hour
        hourly = combined_ph.groupby("hour_of_day").agg(
            transaction_count=("total_amount", "count"),
            total_revenue=("total_amount", "sum"),
            liters_sold=("liters_sold", "sum")
        ).reset_index()

        hourly["total_revenue"] = hourly["total_revenue"].round(2)
        hourly["liters_sold"] = hourly["liters_sold"].round(2)
        hourly["summary_date"] = summary_date
        return hourly[cols].sort_values(by="hour_of_day")

    _save_and_log(
        run_id, "weekly_peak_hours", "weekly_peak_hours.csv",
        len(combined_ph), calc_peak_hours
    )

    def calc_demand_heatmap():
        cols = ["summary_date", "day_of_week", "day_name", "hour_of_day", "transaction_count", "total_revenue"]
        if combined_ph.empty:
            return pd.DataFrame(columns=cols)

        combined_ph["day_of_week"] = combined_ph["sold_at_ph"].dt.dayofweek
        combined_ph["day_name"] = combined_ph["sold_at_ph"].dt.day_name()
        combined_ph["hour_of_day"] = combined_ph["sold_at_ph"].dt.hour

        heatmap = combined_ph.groupby(["day_of_week", "day_name", "hour_of_day"]).agg(
            transaction_count=("total_amount", "count"),
            total_revenue=("total_amount", "sum")
        ).reset_index()

        heatmap["total_revenue"] = heatmap["total_revenue"].round(2)
        heatmap["summary_date"] = summary_date
        return heatmap[cols].sort_values(by=["day_of_week", "hour_of_day"])

    _save_and_log(
        run_id, "weekly_demand_heatmap", "weekly_demand_heatmap.csv",
        len(combined_ph), calc_demand_heatmap
    )

if __name__ == "__main__":
    scheduler = BackgroundScheduler()

    scheduler.add_job(
        compute_analytics,
        trigger="cron",
        day_of_week="sun",
        hour=0,
        minute=0
    )

    scheduler.start()
    print("Analytics Transformation Service started.")
    print("Scheduled to run every Sunday at 12:00 AM. Press Ctrl+C to exit.")

    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        print("Transformation Service stopped.")