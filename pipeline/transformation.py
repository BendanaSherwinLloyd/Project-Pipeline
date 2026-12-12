import os
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler

RAW_STAGING_DIR = "handover"
MANIFEST_PATH = os.path.join(RAW_STAGING_DIR, "extraction_manifest.json")
TRANSFORMED_DIR = "transformed"
QUARANTINE_DIR = "quarantine"
ANALYTICS_DIR = "analytics_output"
LOGS_DIR = "logs"
LOG_FILE_PATH = os.path.join(LOGS_DIR, "transformation.log")

CRITICAL_SCHEMA = {
    "sale": ["id", "fuel_id", "sold_at", "liters_sold", "total_amount"],
    "oil_sale": ["id", "oil_product_id", "sold_at", "quantity", "total_amount"],
    "fuel": ["id", "name"],
    "oil_product": ["id", "brand", "name", "cost"],
    "fuel_sale_batch": ["sale_id", "batch_id", "liters_consumed"],
    "fuel_batch": ["id", "fuel_id", "cost_per_liter"],
    "expense": ["id", "amount", "expense_date"]
}

CURABLE_DEFAULTS = {
    "sale": {"attendant_name": "Unknown Attendant"},
    "oil_sale": {"attendant_name": "Unknown Attendant"},
    "expense": {"category": "Uncategorized"}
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

NUMERIC_COLUMNS = {
    "sale": ["id", "fuel_id", "liters_sold", "total_amount"],
    "oil_sale": ["id", "oil_product_id", "quantity", "total_amount"],
    "fuel": ["id"],
    "oil_product": ["id", "cost"],
    "fuel_sale_batch": ["sale_id", "batch_id", "liters_consumed"],
    "fuel_batch": ["id", "fuel_id", "cost_per_liter"],
    "expense": ["id", "amount"]
}

DATE_COLUMNS = {
    "sale": "sold_at",
    "oil_sale": "sold_at",
    "expense": "expense_date"
}

ESSENTIAL_TABLES = {"sale", "fuel"}

TRANSFORMATION_VALIDATION_CHECKS = [
    {
        "name": "T_CHK_01_MANIFEST_AWARENESS",
        "target": "raw_data/extraction_manifest.json",
        "purpose": "Identify which staged tables were flagged as needing quarantine vs. blocked at extraction",
        "measurable_criteria": "Manifest read cleanly; flagged tables undergo targeted quarantine & curing"
    },
    {
        "name": "T_CHK_02_CRITICAL_SCHEMA",
        "target": "CRITICAL_SCHEMA per table",
        "purpose": "Ensure all mandatory columns exist before transforming",
        "measurable_criteria": "Missing critical column count == 0"
    },
    {
        "name": "T_CHK_03_NON_CRITICAL_CURING",
        "target": "CURABLE_DEFAULTS (attendant_name, category) & blocked supporting tables",
        "purpose": "Cure missing non-essential attributes with safe defaults so valid metrics still compute",
        "measurable_criteria": "0 null/blank values in curable columns after imputation"
    },
    {
        "name": "T_CHK_04_QUARANTINE_AND_ISOLATION",
        "target": "Null/duplicate PKs, invalid numbers, and unparseable dates",
        "purpose": "Isolate corrupted rows into quarantine/<table_name>_quarantine.csv while preserving valid rows",
        "measurable_criteria": "All invalid rows written to quarantine/ with rejection_reason and excluded from transformed/"
    },
    {
        "name": "T_CHK_05_ESSENTIAL_COMPLETENESS",
        "target": "ESSENTIAL_TABLES ('sale', 'fuel')",
        "purpose": "Halt transformation if core fuel/sales tables have 0 valid records remaining",
        "measurable_criteria": "len(valid_df) >= 1 for 'sale' and 'fuel'"
    }
]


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


def _load_extraction_manifest() -> dict:
    """Reads extraction_manifest.json so transformation knows which tables need quarantine."""
    if os.path.exists(MANIFEST_PATH):
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as mf:
                return json.load(mf)
        except Exception as e:
            print(f"  [!] Warning: Could not parse '{MANIFEST_PATH}' ({e}). Falling back to full scan.")
    return {}


def _save_quarantine(table_name: str, bad_df: pd.DataFrame, run_id: str, extract_run_id: str):
    """Writes quarantined rows to quarantine/<table_name>_quarantine.csv."""
    if bad_df.empty:
        return
    os.makedirs(QUARANTINE_DIR, exist_ok=True)
    q_path = os.path.join(QUARANTINE_DIR, f"{table_name}_quarantine.csv")
    bad_df = bad_df.copy()
    bad_df["extraction_run_id"] = extract_run_id
    bad_df["transformation_run_id"] = run_id
    bad_df["quarantined_at"] = datetime.now(timezone.utc).isoformat()
    write_header = not os.path.exists(q_path)
    bad_df.to_csv(q_path, mode="a", header=write_header, index=False)


def prepare_and_cure_tables(run_id: str):
    """
    Uses extraction_manifest.json to know which tables were flagged for quarantine,
    quarantines bad rows, cures non-critical missing fields/supporting tables,
    and hard-fails only if an essential table is missing or 100% corrupted.
    """
    os.makedirs(TRANSFORMED_DIR, exist_ok=True)
    manifest = _load_extraction_manifest()
    extract_run_id = manifest.get("extraction_run_id", "UNKNOWN")
    flagged_tables = set(manifest.get("tables_needing_quarantine", []))
    blocked_tables = set(manifest.get("blocked_tables", []))
    manifest_table_meta = manifest.get("tables", {})

    if manifest:
        print(f"  [Manifest Aware] Linked to Extraction Run: {extract_run_id}")
        print(f"    -> Tables flagged needing quarantine : {sorted(flagged_tables) if flagged_tables else 'None'}")
        print(f"    -> Tables blocked at extraction (>=30%): {sorted(blocked_tables) if blocked_tables else 'None'}")

    cleaned_dfs = {}
    rejected_counts = {}

    for table_name, req_cols in CRITICAL_SCHEMA.items():
        raw_csv_path = os.path.join(RAW_STAGING_DIR, f"{table_name}.csv")
        table_meta = manifest_table_meta.get(table_name, {})
        needs_q = table_meta.get("needs_quarantine", table_name in flagged_tables)
        expected_flagged = table_meta.get("flagged_rows_count", 0)

        if table_name in blocked_tables or not os.path.exists(raw_csv_path):
            if table_name in ESSENTIAL_TABLES:
                reason = table_meta.get("reason", f"Missing critical raw file '{raw_csv_path}'")
                raise ValueError(f"Essential table '{table_name}' unavailable: {reason}")
            else:
                print(
                    f"  [!] Supporting table '{table_name}' was blocked/missing at extraction "
                    f"-> Curing as empty 0-row table so core metrics still proceed."
                )
                empty_cols = req_cols + list(CURABLE_DEFAULTS.get(table_name, {}).keys())
                empty_df = pd.DataFrame(columns=empty_cols)
                empty_df.to_csv(os.path.join(TRANSFORMED_DIR, f"{table_name}.csv"), index=False)
                cleaned_dfs[table_name] = empty_df
                rejected_counts[table_name] = table_meta.get("records_read", 0)
                continue

        try:
            df_raw = pd.read_csv(raw_csv_path)
        except Exception as e:
            raise ValueError(f"Corrupted/unreadable CSV '{table_name}.csv': {e}")

        missing_cols = [c for c in req_cols if c not in df_raw.columns]
        if missing_cols:
            raise ValueError(f"Critical schema failure in '{table_name}.csv' - missing columns: {missing_cols}")

        df = df_raw.copy()

        for col, default_val in CURABLE_DEFAULTS.get(table_name, {}).items():
            if col not in df.columns:
                df[col] = default_val
            else:
                df[col] = df[col].fillna(default_val)
                blank_mask = df[col].astype(str).str.strip() == ""
                df.loc[blank_mask, col] = default_val

        if needs_q:
            print(f"  [*] '{table_name}.csv' flagged by Extraction ({expected_flagged} bad rows expected) -> Running Quarantine & Cure...")

        reject_reasons = pd.Series("", index=df.index)

        pk = PRIMARY_KEYS[table_name]
        null_pk_mask = df[pk].isna()
        dup_pk_mask = ~null_pk_mask & df[pk].duplicated(keep="first")
        reject_reasons.loc[null_pk_mask] += f"Null primary key ({pk}); "
        reject_reasons.loc[dup_pk_mask] += f"Duplicate primary key ({pk}); "

        for num_col in NUMERIC_COLUMNS[table_name]:
            coerced = pd.to_numeric(df[num_col], errors="coerce")
            bad_num_mask = df[num_col].notna() & coerced.isna()
            reject_reasons.loc[bad_num_mask] += f"Invalid number in {num_col}; "
            df[num_col] = coerced

        if table_name in DATE_COLUMNS:
            dt_col = DATE_COLUMNS[table_name]
            parsed_dt = pd.to_datetime(df[dt_col], utc=True, errors="coerce")
            bad_dt_mask = parsed_dt.isna()
            reject_reasons.loc[bad_dt_mask] += f"Invalid date in {dt_col}; "
            df[dt_col] = parsed_dt

        bad_mask = reject_reasons != ""
        bad_rows = df[bad_mask].copy()
        if not bad_rows.empty:
            bad_rows["rejection_reason"] = reject_reasons[bad_mask].str.rstrip("; ")
            _save_quarantine(table_name, bad_rows, run_id, extract_run_id)

        valid_df = df[~bad_mask].copy()
        rejected_counts[table_name] = int(bad_mask.sum())

        if table_name in ESSENTIAL_TABLES and valid_df.empty:
            raise ValueError(
                f"Total table failure: 0 valid rows remaining in essential table '{table_name}.csv' "
                f"({rejected_counts[table_name]} rows quarantined)."
            )

        keep_cols = req_cols + list(CURABLE_DEFAULTS.get(table_name, {}).keys())
        valid_df = valid_df[keep_cols]

        out_csv = os.path.join(TRANSFORMED_DIR, f"{table_name}.csv")
        valid_df.to_csv(out_csv, index=False)
        cleaned_dfs[table_name] = valid_df

        status_tag = "QUARANTINED & CURED" if rejected_counts[table_name] > 0 else "CLEAN"
        print(f"  --> [{status_tag}] '{out_csv}': {len(valid_df)} valid, {rejected_counts[table_name]} quarantined")

    return cleaned_dfs, rejected_counts


def _save_and_log(run_id, metric_name, csv_filename, records_processed, rejected_records, compute_fn):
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
        "rejected_records": rejected_records,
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
        if rejected_records > 0:
            report["validation_results"] = f"PASS_WITH_QUARANTINE ({rejected_records} rejected/cured)"
        else:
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

    print("Active Transformation Validation Checks:")
    for chk in TRANSFORMATION_VALIDATION_CHECKS:
        print(f"  - [{chk['name']}] Target: {chk['target']} | Criteria: {chk['measurable_criteria']}")

    try:
        cleaned_dfs, rejected_counts = prepare_and_cure_tables(run_id)
    except Exception as e:
        end_dt = datetime.now(timezone.utc)
        print(f"  [!] PIPELINE HARD-FAILED: {e}")
        log_transformation_audit({
            "run_id": run_id,
            "metric_target": "STAGING_VALIDATION",
            "start_time": now.isoformat(),
            "end_time": end_dt.isoformat(),
            "status": "FAILED",
            "records_processed": 0,
            "summaries_generated": 0,
            "rejected_records": 0,
            "target_dest": TRANSFORMED_DIR,
            "validation_results": "FAIL",
            "error_message": str(e),
            "duration_seconds": (end_dt - now).total_seconds()
        })
        return False

    sales_df = cleaned_dfs["sale"]
    oil_sales_df = cleaned_dfs["oil_sale"]
    fuel_df = cleaned_dfs["fuel"]
    oil_prod_df = cleaned_dfs["oil_product"]
    fsb_df = cleaned_dfs["fuel_sale_batch"]
    fb_df = cleaned_dfs["fuel_batch"]
    expense_df = cleaned_dfs["expense"]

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
        len(recent_sales) + len(recent_oil) + len(recent_expenses),
        rejected_counts["sale"] + rejected_counts["oil_sale"] + rejected_counts["expense"],
        calc_net_profit
    )

    def calc_attendants():
        cols = ["attendant_name", "fuel_revenue", "fuel_transactions", "liters_sold",
                "oil_revenue", "oil_transactions", "oil_quantity", "total_revenue",
                "total_transactions", "rank", "summary_date"]
        if recent_sales.empty and recent_oil.empty:
            return pd.DataFrame(columns=cols)
        fuel_att = recent_sales.groupby("attendant_name").agg(
            fuel_revenue=("total_amount", "sum"), fuel_transactions=("id", "count"), liters_sold=("liters_sold", "sum")
        ).reset_index() if not recent_sales.empty else pd.DataFrame(columns=["attendant_name", "fuel_revenue", "fuel_transactions", "liters_sold"])
        oil_att = recent_oil.groupby("attendant_name").agg(
            oil_revenue=("total_amount", "sum"), oil_transactions=("id", "count"), oil_quantity=("quantity", "sum")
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
        len(recent_sales) + len(recent_oil),
        rejected_counts["sale"] + rejected_counts["oil_sale"],
        calc_attendants
    )

    def calc_consumption_share():
        cols = ["summary_date", "fuel_id", "fuel_name", "liters_sold", "revenue", "volume_share_percent", "revenue_share_percent"]
        if recent_sales.empty:
            return pd.DataFrame(columns=cols)
        grouped = recent_sales.groupby("fuel_id").agg(liters_sold=("liters_sold", "sum"), revenue=("total_amount", "sum")).reset_index()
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
        len(recent_sales), rejected_counts["sale"], calc_consumption_share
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
            fuel_grouped = sales_with_cogs.groupby("fuel_id").agg(revenue=("total_amount", "sum"), cogs=("batch_cogs", "sum")).reset_index()
            fuel_grouped = pd.merge(fuel_grouped, fuel_df, left_on="fuel_id", right_on="id", how="left")
            for _, r in fuel_grouped.iterrows():
                rev, cogs = float(r["revenue"]), float(r["cogs"])
                gp = rev - cogs
                rows.append({
                    "summary_date": summary_date, "category": "Fuel",
                    "product_name": r["name"] if pd.notna(r["name"]) else f"Fuel #{r['fuel_id']}",
                    "revenue": round(rev, 2), "cogs": round(cogs, 2),
                    "gross_profit": round(gp, 2), "margin_percent": round((gp / rev * 100) if rev > 0 else 0.0, 2)
                })
        if not recent_oil.empty:
            oil_merged = pd.merge(recent_oil, oil_prod_df, left_on="oil_product_id", right_on="id", how="left")
            oil_merged["line_cogs"] = oil_merged["quantity"] * oil_merged["cost"].fillna(0.0)
            oil_merged["full_name"] = (
                (oil_merged["brand"].fillna("") + " " + oil_merged["name"].fillna("Unknown Oil"))
                .str.strip()
                .str.replace(r"\s+", " ", regex=True)
            )
            oil_grouped = oil_merged.groupby("full_name", as_index=False).agg(
                revenue=("total_amount", "sum"),
                cogs=("line_cogs", "sum")
            )
            for _, r in oil_grouped.iterrows():
                rev, cogs = float(r["revenue"]), float(r["cogs"])
                gp = rev - cogs
                rows.append({
                    "summary_date": summary_date, "category": "Oil", "product_name": r["full_name"],
                    "revenue": round(rev, 2), "cogs": round(cogs, 2),
                    "gross_profit": round(gp, 2), "margin_percent": round((gp / rev * 100) if rev > 0 else 0.0, 2)
                })
        return pd.DataFrame(rows, columns=cols)

    _save_and_log(
        run_id, "weekly_profit_margins", "weekly_profit_margins.csv",
        len(recent_sales) + len(recent_oil),
        rejected_counts["sale"] + rejected_counts["oil_sale"],
        calc_profit_margins
    )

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
    combined_ph = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def calc_peak_hours():
        cols = ["summary_date", "hour_of_day", "transaction_count", "total_revenue", "liters_sold"]
        if combined_ph.empty:
            return pd.DataFrame(columns=cols)
        combined_ph["hour_of_day"] = combined_ph["sold_at_ph"].dt.hour
        hourly = combined_ph.groupby("hour_of_day").agg(
            transaction_count=("total_amount", "count"), total_revenue=("total_amount", "sum"), liters_sold=("liters_sold", "sum")
        ).reset_index()
        hourly["total_revenue"] = hourly["total_revenue"].round(2)
        hourly["liters_sold"] = hourly["liters_sold"].round(2)
        hourly["summary_date"] = summary_date
        return hourly[cols].sort_values(by="hour_of_day")

    _save_and_log(
        run_id, "weekly_peak_hours", "weekly_peak_hours.csv",
        len(combined_ph), rejected_counts["sale"] + rejected_counts["oil_sale"], calc_peak_hours
    )

    def calc_demand_heatmap():
        cols = ["summary_date", "day_of_week", "day_name", "hour_of_day", "transaction_count", "total_revenue"]
        if combined_ph.empty:
            return pd.DataFrame(columns=cols)
        combined_ph["day_of_week"] = combined_ph["sold_at_ph"].dt.dayofweek
        combined_ph["day_name"] = combined_ph["sold_at_ph"].dt.day_name()
        combined_ph["hour_of_day"] = combined_ph["sold_at_ph"].dt.hour
        heatmap = combined_ph.groupby(["day_of_week", "day_name", "hour_of_day"]).agg(
            transaction_count=("total_amount", "count"), total_revenue=("total_amount", "sum")
        ).reset_index()
        heatmap["total_revenue"] = heatmap["total_revenue"].round(2)
        heatmap["summary_date"] = summary_date
        return heatmap[cols].sort_values(by=["day_of_week", "hour_of_day"])

    _save_and_log(
        run_id, "weekly_demand_heatmap", "weekly_demand_heatmap.csv",
        len(combined_ph), rejected_counts["sale"] + rejected_counts["oil_sale"], calc_demand_heatmap
    )

    return True


if __name__ == "__main__":
    compute_analytics()

    scheduler = BackgroundScheduler()
    scheduler.add_job(compute_analytics, trigger="interval", seconds=10)
    scheduler.start()
    print("Analytics Transformation Service started. Press Ctrl+C to exit.")

    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        print("Transformation Service stopped.")