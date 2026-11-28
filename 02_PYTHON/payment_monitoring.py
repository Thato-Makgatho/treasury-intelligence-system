#!/usr/bin/env python3
"""Payment monitoring and exception management for the Treasury Intelligence System.

Reads the synthetic transaction ledger and creates operational monitoring reports.
The script identifies exceptions; it does not approve, release, or initiate payments.
All amounts and FX rates are illustrative and must be replaced with governed,
dated production inputs before this is used for a real treasury decision.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from company_config import load_company_config

import pandas as pd
import matplotlib.pyplot as plt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
INPUT_FILE = PROJECT_ROOT / "03_DATA" / "synthetic" / "synthetic_transactions.csv"
OUTPUT_DIR = PROJECT_ROOT / "03_DATA" / "processed"
DASHBOARD_DIR = PROJECT_ROOT / "04_DASHBOARD"

# Keep these rates aligned with the existing FX module. Illustrative only.
FX_RATES_ZAR = {
    "ZAR": 1.00,
    "USD": 17.50,
    "EUR": 20.00,
}

KNOWN_STATUSES = {"PENDING", "EXPECTED", "APPROVED", "PAID"}
KNOWN_DIRECTIONS = {"INFLOW", "OUTFLOW"}
FORECAST_START = pd.Timestamp("2026-11-30")
FORECAST_END = pd.Timestamp("2027-02-28")
DEFAULT_HIGH_VALUE_THRESHOLD_ZAR = 250_000.00


def money(value: float) -> str:
    return f"R{value:,.2f}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate payment monitoring, exception and collections reports."
    )
    parser.add_argument(
        "--as-of-date",
        default=pd.Timestamp.today().strftime("%Y-%m-%d"),
        help="Monitoring date in YYYY-MM-DD format; defaults to today's date.",
    )
    parser.add_argument(
        "--high-value-threshold-zar",
        type=float,
        default=DEFAULT_HIGH_VALUE_THRESHOLD_ZAR,
        help="High-value transaction threshold in ZAR (default: 250000).",
    )
    parser.add_argument(
        "--config",
        help="Optional company JSON configuration path."
    )
    parser.add_argument(
        "--forecast-start",
        default=None,
        help="Forecast start date in YYYY-MM-DD format."
    )
    return parser.parse_args()



def load_transactions(
    input_file: Path = INPUT_FILE,
    fx_rates: dict[str, float] | None = None,
) -> pd.DataFrame:
    if fx_rates is None:
        fx_rates = FX_RATES_ZAR

    if not input_file.exists():
        raise FileNotFoundError(
            f"Input transaction file not found: {input_file}"
        )

    df = pd.read_csv(input_file)
    required = {
        "Transaction_ID", "Direction", "Category", "Counterparty",
        "Description", "Currency", "Amount_FC", "Due_Date", "Payment_Status",
    }
    missing = required.difference(df.columns)
    if missing:
        raise ValueError(
            f"Missing required column(s): {', '.join(sorted(missing))}"
        )

    df = df.copy()
    for col in [
        "Transaction_ID", "Direction", "Category", "Counterparty",
        "Description", "Currency", "Payment_Status"
    ]:
        df[col] = df[col].astype(str).str.strip()

    df["Direction_Normalised"] = df["Direction"].str.upper()
    df["Currency"] = df["Currency"].str.upper()
    df["Payment_Status_Normalised"] = df["Payment_Status"].str.upper()
    df["Due_Date"] = pd.to_datetime(
        df["Due_Date"], format="%Y-%m-%d", errors="raise"
    )
    df["Amount_FC"] = pd.to_numeric(df["Amount_FC"], errors="raise")

    if df["Transaction_ID"].duplicated().any():
        duplicates = sorted(
            df.loc[
                df["Transaction_ID"].duplicated(False),
                "Transaction_ID"
            ].unique()
        )
        raise ValueError(f"Duplicate Transaction_ID value(s): {duplicates}")

    if (df["Amount_FC"] < 0).any():
        raise ValueError(
            "Negative Amount_FC found; direction should determine inflow/outflow."
        )

    if not set(df["Direction_Normalised"].unique()).issubset(KNOWN_DIRECTIONS):
        bad = sorted(set(df["Direction_Normalised"].unique()) - KNOWN_DIRECTIONS)
        raise ValueError(f"Unrecognised Direction value(s): {bad}")

    if not set(df["Payment_Status_Normalised"].unique()).issubset(KNOWN_STATUSES):
        bad = sorted(
            set(df["Payment_Status_Normalised"].unique()) - KNOWN_STATUSES
        )
        raise ValueError(f"Unrecognised Payment_Status value(s): {bad}")

    if not set(df["Currency"].unique()).issubset(fx_rates):
        bad = sorted(set(df["Currency"].unique()) - set(fx_rates))
        raise ValueError(
            f"No configured FX rate for {bad}. "
            "Add the currencies to the company FX configuration."
        )

    df["FX_Rate_ZAR"] = df["Currency"].map(fx_rates).astype(float)
    df["Amount_ZAR"] = df["Amount_FC"] * df["FX_Rate_ZAR"]
    df["Week_Start"] = (
        df["Due_Date"]
        - pd.to_timedelta(df["Due_Date"].dt.day_of_week, unit="D")
    )
    return df




def payment_flags(row: pd.Series, as_of: pd.Timestamp, threshold: float) -> tuple[list[str], str, str]:
    status = row["Payment_Status_Normalised"]
    days_to_due = int(row["Days_To_Due"])
    amount_zar = float(row["Amount_ZAR"])
    foreign_currency = row["Currency"] != "ZAR"

    # A settled payment is retained in the audit detail but is not an open exception.
    if status == "PAID":
        return [], "Settled", "No action required; retain settlement evidence."

    flags: list[str] = []
    if days_to_due < 0:
        flags.append("OVERDUE")
    if status == "PENDING":
        flags.append("AWAITING_APPROVAL")
    if days_to_due == 0:
        flags.append("DUE_TODAY")
    elif 0 < days_to_due <= 3:
        flags.append("DUE_WITHIN_3_DAYS")
    elif 3 < days_to_due <= 7:
        flags.append("DUE_WITHIN_7_DAYS")
    if amount_zar >= threshold:
        flags.append("HIGH_VALUE")
    if foreign_currency:
        flags.append("FOREIGN_CURRENCY_SETTLEMENT")

    if "OVERDUE" in flags:
        severity = "CRITICAL"
        action = "Escalate immediately; confirm cause, revised value date and settlement plan."
    elif "AWAITING_APPROVAL" in flags and days_to_due <= 3:
        severity = "CRITICAL"
        action = "Obtain approval through the authorised workflow before the due date."
    elif "AWAITING_APPROVAL" in flags:
        severity = "HIGH"
        action = "Route to the authorised approver and monitor approval completion."
    elif days_to_due <= 3:
        severity = "HIGH"
        action = "Confirm funding, payment instructions and settlement readiness."
    elif amount_zar >= threshold and days_to_due <= 7:
        severity = "HIGH"
        action = "Verify invoice, beneficiary, supporting documents and approval controls."
    elif foreign_currency and days_to_due <= 7:
        severity = "HIGH"
        action = "Confirm currency availability, value date and approved FX execution."
    elif amount_zar >= threshold or foreign_currency:
        severity = "MEDIUM"
        action = "Review payment support and funding/FX requirements ahead of settlement."
    elif days_to_due <= 7:
        severity = "MEDIUM"
        action = "Monitor upcoming payment and confirm it remains scheduled."
    else:
        severity = "ROUTINE"
        action = "Continue normal payment monitoring."

    return flags, severity, action


def collection_flags(row: pd.Series, threshold: float) -> tuple[list[str], str, str]:
    status = row["Payment_Status_Normalised"]
    days_to_due = int(row["Days_To_Due"])
    amount_zar = float(row["Amount_ZAR"])

    if status == "PAID":
        return [], "Settled", "No action required; retain receipt evidence."

    flags: list[str] = []
    if days_to_due < 0:
        flags.append("OVERDUE_RECEIPT")
    elif days_to_due == 0:
        flags.append("RECEIPT_DUE_TODAY")
    elif days_to_due <= 7:
        flags.append("RECEIPT_DUE_WITHIN_7_DAYS")
    if status == "PENDING":
        flags.append("COLLECTION_PENDING_CONFIRMATION")
    if amount_zar >= threshold:
        flags.append("HIGH_VALUE_RECEIPT")

    if "OVERDUE_RECEIPT" in flags:
        severity = "HIGH"
        action = "Contact customer, verify dispute status and escalate overdue collection."
    elif days_to_due <= 7 and days_to_due >= 0:
        severity = "MEDIUM"
        action = "Confirm expected remittance date and monitor receipt into the bank account."
    elif status == "PENDING":
        severity = "MEDIUM"
        action = "Confirm customer payment commitment and expected settlement date."
    elif "HIGH_VALUE_RECEIPT" in flags:
        severity = "MEDIUM"
        action = "Monitor this material receipt and confirm collection arrangements."
    else:
        severity = "ROUTINE"
        action = "Continue normal collections monitoring."
    return flags, severity, action


def build_monitoring(df: pd.DataFrame, as_of: pd.Timestamp, threshold: float) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    tx = df.copy()
    tx["As_Of_Date"] = as_of
    tx["Days_To_Due"] = (tx["Due_Date"] - as_of).dt.days
    tx["Due_Status"] = tx["Days_To_Due"].apply(
        lambda d: "Overdue" if d < 0 else ("Due today" if d == 0 else ("Due within 3 days" if d <= 3 else ("Due within 7 days" if d <= 7 else "Future due")))
    )
    tx["Amount_ZAR"] = tx["Amount_ZAR"].round(2)
    tx["High_Value_Flag"] = tx["Amount_ZAR"] >= threshold
    tx["Foreign_Currency_Flag"] = tx["Currency"] != "ZAR"

    payments = tx[tx["Direction_Normalised"] == "OUTFLOW"].copy()
    payments["Unsettled_Flag"] = payments["Payment_Status_Normalised"] != "PAID"

    flag_results = payments.apply(
        lambda row: payment_flags(row, as_of, threshold), axis=1
    )
    payments["Exception_Flags"] = [";".join(item[0]) for item in flag_results]
    payments["Exception_Severity"] = [item[1] for item in flag_results]
    payments["Recommended_Action"] = [item[2] for item in flag_results]
    payments["Monitoring_Status"] = payments["Payment_Status_Normalised"].map({
        "PENDING": "Awaiting approval",
        "APPROVED": "Approved - awaiting settlement",
        "PAID": "Settled",
        "EXPECTED": "Expected",
    }).fillna("Review")

    collections = tx[tx["Direction_Normalised"] == "INFLOW"].copy()
    collection_results = collections.apply(
        lambda row: collection_flags(row, threshold), axis=1
    )
    collections["Exception_Flags"] = [";".join(item[0]) for item in collection_results]
    collections["Exception_Severity"] = [item[1] for item in collection_results]
    collections["Recommended_Action"] = [item[2] for item in collection_results]
    collections["Monitoring_Status"] = collections["Payment_Status_Normalised"].map({
        "PENDING": "Pending customer confirmation",
        "EXPECTED": "Expected receipt",
        "APPROVED": "Approved",
        "PAID": "Received / settled",
    }).fillna("Review")

    return payments, collections, tx


def create_outputs(
    payments: pd.DataFrame,
    collections: pd.DataFrame,
    source: pd.DataFrame,
    as_of: pd.Timestamp,
    threshold: float,
    output_dir: Path = OUTPUT_DIR,
    dashboard_dir: Path = DASHBOARD_DIR,
    forecast_start: pd.Timestamp = FORECAST_START,
    forecast_end: pd.Timestamp = FORECAST_END,
    company_metadata: dict[str, str] | None = None,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    dashboard_dir.mkdir(parents=True, exist_ok=True)
    company_metadata = company_metadata or {}

    detail_columns = [
        "As_Of_Date", "Transaction_ID", "Due_Date", "Days_To_Due", "Due_Status",
        "Category", "Counterparty", "Currency", "Amount_FC", "FX_Rate_ZAR",
        "Amount_ZAR", "Payment_Status", "Monitoring_Status", "Unsettled_Flag",
        "High_Value_Flag", "Foreign_Currency_Flag", "Exception_Flags",
        "Exception_Severity", "Recommended_Action", "Description",
    ]
    payment_detail = payments[detail_columns].copy()
    payment_detail["As_Of_Date"] = payment_detail["As_Of_Date"].dt.strftime("%Y-%m-%d")
    payment_detail["Due_Date"] = payment_detail["Due_Date"].dt.strftime("%Y-%m-%d")
    payment_detail = payment_detail.sort_values(["Days_To_Due", "Amount_ZAR"], ascending=[True, False])

    exceptions = payment_detail[
        (payment_detail["Unsettled_Flag"] == True) & (payment_detail["Exception_Flags"] != "")
    ].copy()

    # Weekly payment calendar for open outflows only; paid items are excluded.
    open_payments = payments[payments["Unsettled_Flag"]].copy()
    if not open_payments.empty:
        calendar = open_payments.groupby("Week_Start", as_index=False).agg(
            Payment_Count=("Transaction_ID", "count"),
            Total_Open_Payments_ZAR=("Amount_ZAR", "sum"),
            Pending_Approval_Count=("Payment_Status_Normalised", lambda s: int((s == "PENDING").sum())),
            Pending_Approval_ZAR=("Amount_ZAR", lambda s: float(s[open_payments.loc[s.index, "Payment_Status_Normalised"] == "PENDING"].sum())),
            Approved_Unsettled_Count=("Payment_Status_Normalised", lambda s: int((s == "APPROVED").sum())),
            Foreign_Currency_Count=("Currency", lambda s: int((s != "ZAR").sum())),
            Foreign_Currency_ZAR=("Amount_ZAR", lambda s: float(s[open_payments.loc[s.index, "Currency"] != "ZAR"].sum())),
            High_Value_Count=("Amount_ZAR", lambda s: int((s >= threshold).sum())),
        )
        calendar["Week_Start"] = calendar["Week_Start"].dt.strftime("%Y-%m-%d")
        calendar = calendar.sort_values("Week_Start")
    else:
        calendar = pd.DataFrame(columns=[
            "Week_Start", "Payment_Count", "Total_Open_Payments_ZAR",
            "Pending_Approval_Count", "Pending_Approval_ZAR", "Approved_Unsettled_Count",
            "Foreign_Currency_Count", "Foreign_Currency_ZAR", "High_Value_Count",
        ])

    # Category/status view supports operational review without mixing inflows into payments.
    if not open_payments.empty:
        category_summary = open_payments.groupby(
            ["Category", "Payment_Status_Normalised", "Currency"], as_index=False
        ).agg(
            Transaction_Count=("Transaction_ID", "count"),
            Outstanding_Amount_ZAR=("Amount_ZAR", "sum"),
            Highest_Transaction_ZAR=("Amount_ZAR", "max"),
        ).sort_values("Outstanding_Amount_ZAR", ascending=False)
    else:
        category_summary = pd.DataFrame(columns=[
            "Category", "Payment_Status_Normalised", "Currency", "Transaction_Count",
            "Outstanding_Amount_ZAR", "Highest_Transaction_ZAR",
        ])

    collection_columns = [
        "As_Of_Date", "Transaction_ID", "Due_Date", "Days_To_Due", "Due_Status",
        "Category", "Counterparty", "Currency", "Amount_FC", "FX_Rate_ZAR",
        "Amount_ZAR", "Payment_Status", "Monitoring_Status", "Exception_Flags",
        "Exception_Severity", "Recommended_Action",
    ]
    collection_detail = collections[collection_columns].copy()
    collection_detail["As_Of_Date"] = collection_detail["As_Of_Date"].dt.strftime("%Y-%m-%d")
    collection_detail["Due_Date"] = collection_detail["Due_Date"].dt.strftime("%Y-%m-%d")
    collection_detail = collection_detail.sort_values(["Days_To_Due", "Amount_ZAR"], ascending=[True, False])

    unsettled = payments[payments["Unsettled_Flag"]]
    paid = payments[~payments["Unsettled_Flag"]]
    pending = unsettled[unsettled["Payment_Status_Normalised"] == "PENDING"]
    approved = unsettled[unsettled["Payment_Status_Normalised"] == "APPROVED"]
    overdue = unsettled[unsettled["Days_To_Due"] < 0]
    due_today = unsettled[unsettled["Days_To_Due"] == 0]
    due_3 = unsettled[unsettled["Days_To_Due"].between(0, 3)]
    due_7 = unsettled[unsettled["Days_To_Due"].between(0, 7)]
    high_value = unsettled[unsettled["High_Value_Flag"]]
    foreign = unsettled[unsettled["Foreign_Currency_Flag"]]
    critical = unsettled[unsettled["Exception_Severity"] == "CRITICAL"]

    exception_ids = exceptions["Transaction_ID"].unique() if not exceptions.empty else []
    exception_payments = unsettled[unsettled["Transaction_ID"].isin(exception_ids)]

    summary_rows = [
        ("Company_ID", company_metadata.get("company_id", "legacy_default")),
        ("Company_Name", company_metadata.get("company_name", "Legacy default configuration")),
        ("Industry", company_metadata.get("industry", "unspecified")),
        ("Reporting_Currency", company_metadata.get("base_currency", "ZAR")),
        ("Forecast_Weeks", company_metadata.get("forecast_weeks", "13")),
        ("As_Of_Date", as_of.strftime("%Y-%m-%d")),
        ("Source_Transaction_Count", int(len(source))),
        ("Payment_Record_Count", int(len(payments))),
        ("Paid_Payment_Count", int(len(paid))),
        ("Paid_Payment_Amount_ZAR", round(float(paid["Amount_ZAR"].sum()), 2)),
        ("Outstanding_Payment_Count", int(len(unsettled))),
        ("Outstanding_Payment_Amount_ZAR", round(float(unsettled["Amount_ZAR"].sum()), 2)),
        ("Pending_Approval_Count", int(len(pending))),
        ("Pending_Approval_Amount_ZAR", round(float(pending["Amount_ZAR"].sum()), 2)),
        ("Approved_Unsettled_Count", int(len(approved))),
        ("Approved_Unsettled_Amount_ZAR", round(float(approved["Amount_ZAR"].sum()), 2)),
        ("Overdue_Unsettled_Count", int(len(overdue))),
        ("Overdue_Unsettled_Amount_ZAR", round(float(overdue["Amount_ZAR"].sum()), 2)),
        ("Due_Today_Count", int(len(due_today))),
        ("Due_Within_3_Days_Count", int(len(due_3))),
        ("Due_Within_3_Days_Amount_ZAR", round(float(due_3["Amount_ZAR"].sum()), 2)),
        ("Due_Within_7_Days_Count", int(len(due_7))),
        ("Due_Within_7_Days_Amount_ZAR", round(float(due_7["Amount_ZAR"].sum()), 2)),
        ("High_Value_Unsettled_Count", int(len(high_value))),
        ("High_Value_Unsettled_Amount_ZAR", round(float(high_value["Amount_ZAR"].sum()), 2)),
        ("Foreign_Currency_Unsettled_Count", int(len(foreign))),
        ("Foreign_Currency_Unsettled_Amount_ZAR", round(float(foreign["Amount_ZAR"].sum()), 2)),
        ("Exception_Payment_Count", int(exception_payments["Transaction_ID"].nunique())),
        ("Exception_Payment_Amount_ZAR", round(float(exception_payments["Amount_ZAR"].sum()), 2)),
        ("Critical_Exception_Count", int(len(critical))),
        ("High_Value_Threshold_ZAR", float(threshold)),
        ("Forecast_Start", forecast_start.strftime("%Y-%m-%d")),
        ("Forecast_End", forecast_end.strftime("%Y-%m-%d")),
    ]
    summary = pd.DataFrame(summary_rows, columns=["Metric", "Value"])

    # Save reports with numeric decimal points (CSV standard) to avoid locale parsing issues.
    paths = {
        "detail": output_dir / "payment_monitoring_detail.csv",
        "exceptions": output_dir / "payment_exceptions.csv",
        "calendar": output_dir / "payment_due_calendar.csv",
        "category": output_dir / "payment_category_summary.csv",
        "collections": output_dir / "collections_monitoring.csv",
        "summary": output_dir / "payment_monitoring_summary.csv",
        "chart": dashboard_dir / "payment_monitoring.png",
    }
    payment_detail.to_csv(paths["detail"], index=False, float_format="%.2f")
    exceptions.to_csv(paths["exceptions"], index=False, float_format="%.2f")
    calendar.to_csv(paths["calendar"], index=False, float_format="%.2f")
    category_summary.to_csv(paths["category"], index=False, float_format="%.2f")
    collection_detail.to_csv(paths["collections"], index=False, float_format="%.2f")
    summary.to_csv(paths["summary"], index=False)

    # Dashboard chart: weekly open payment obligations and pending-approval amounts.
    fig, ax = plt.subplots(figsize=(11, 6))
    if not calendar.empty:
        weeks = pd.to_datetime(calendar["Week_Start"])
        ax.bar(weeks, calendar["Total_Open_Payments_ZAR"], width=4.5, label="Open payments due")
        ax.plot(weeks, calendar["Pending_Approval_ZAR"], marker="o", linewidth=2, label="Awaiting approval")
        ax.set_ylabel("ZAR")
        ax.set_title("Weekly Payment Obligations and Pending Approvals")
        ax.ticklabel_format(axis="y", style="plain")
        ax.grid(axis="y", alpha=0.25)
        ax.legend()
        fig.autofmt_xdate()
    else:
        ax.text(0.5, 0.5, "No unsettled payment obligations found", ha="center", va="center")
        ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(paths["chart"], dpi=160)
    plt.close(fig)
    return paths



def main() -> int:
    args = parse_args()

    as_of = pd.to_datetime(
        args.as_of_date,
        format="%Y-%m-%d",
        errors="raise"
    ).normalize()

    threshold = float(args.high_value_threshold_zar)
    if not pd.notna(threshold) or threshold <= 0:
        raise ValueError("High-value threshold must be a finite number greater than zero.")

    input_file = INPUT_FILE
    output_dir = OUTPUT_DIR
    dashboard_dir = DASHBOARD_DIR
    fx_rates = FX_RATES_ZAR.copy()

    company_name = "Legacy default configuration"
    company_id = "legacy_default"
    industry = "unspecified"
    base_currency = "ZAR"

    forecast_start = (
        pd.to_datetime(
            args.forecast_start,
            format="%Y-%m-%d",
            errors="raise"
        ).normalize()
        if args.forecast_start
        else FORECAST_START
    )

    forecast_weeks = int((FORECAST_END - FORECAST_START).days + 1) // 7

    if args.config:
        loaded = load_company_config(args.config)
        config = loaded["config"]

        company = config["company"]
        treasury = config["treasury"]
        base_currency = company["base_currency"]

        if base_currency != "ZAR":
            raise ValueError(
                "Payment monitoring currently supports ZAR reporting only. "
                f"The company base currency is {base_currency!r}."
            )

        company_name = company["legal_name"]
        company_id = company["company_id"]
        industry = company["industry"]
        forecast_weeks = treasury["forecast_horizon_weeks"]

        fx_rates = {
            str(currency).upper(): float(rate)
            for currency, rate in config["fx"]["rates_to_base"].items()
        }

        if fx_rates.get("ZAR") != 1.0:
            raise ValueError(
                "ZAR reporting requires the configured ZAR FX rate to equal 1.0."
            )

        input_file = loaded["transaction_path"]
        output_dir = loaded["processed_dir"]
        dashboard_dir = loaded["dashboard_dir"]

    forecast_end = (
        forecast_start
        + pd.Timedelta(weeks=forecast_weeks)
        - pd.Timedelta(days=1)
    )

    company_metadata = {
        "company_id": company_id,
        "company_name": company_name,
        "industry": industry,
        "base_currency": base_currency,
        "forecast_weeks": str(forecast_weeks),
    }

    print("TREASURY INTELLIGENCE SYSTEM - PAYMENT MONITORING")
    print("=" * 70)
    print(f"Company: {company_name}")
    print(f"Company ID: {company_id}")
    print(f"Industry: {industry}")
    print(f"Reporting currency: {base_currency}")
    print(f"Input file: {input_file}")
    print(f"As-of date: {as_of.date()}")
    print(f"Forecast window: {forecast_start.date()} to {forecast_end.date()} ({forecast_weeks} weeks)")
    print(f"High-value threshold: {money(threshold)}")
    print("Monitoring scope: unsettled outflows; collections monitored separately")

    source = load_transactions(input_file=input_file, fx_rates=fx_rates)
    payments, collections, _ = build_monitoring(source, as_of, threshold)

    paths = create_outputs(
        payments,
        collections,
        source,
        as_of,
        threshold,
        output_dir=output_dir,
        dashboard_dir=dashboard_dir,
        forecast_start=forecast_start,
        forecast_end=forecast_end,
        company_metadata=company_metadata,
    )

    unsettled = payments[payments["Unsettled_Flag"]]
    pending = unsettled[unsettled["Payment_Status_Normalised"] == "PENDING"]
    overdue = unsettled[unsettled["Days_To_Due"] < 0]
    due_7 = unsettled[unsettled["Days_To_Due"].between(0, 7)]
    high_value = unsettled[unsettled["High_Value_Flag"]]
    foreign = unsettled[unsettled["Foreign_Currency_Flag"]]
    exceptions = unsettled[unsettled["Exception_Flags"] != ""]

    print("\nTRANSACTION SCOPE")
    print(f"Source records: {len(source)}")
    print(f"Payment records (outflows): {len(payments)}")
    print(f"Unsettled payments: {len(unsettled)}")
    print(f"Settled payments: {(payments['Payment_Status_Normalised'] == 'PAID').sum()}")
    print(f"Collections monitored separately: {len(collections)}")

    print("\nPAYMENT MONITORING SUMMARY")
    print(f"Outstanding payment value: {money(unsettled['Amount_ZAR'].sum())}")
    print(f"Awaiting approval: {len(pending)} payments / {money(pending['Amount_ZAR'].sum())}")
    print(f"Overdue: {len(overdue)} payments / {money(overdue['Amount_ZAR'].sum())}")
    print(f"Due within 7 days: {len(due_7)} payments / {money(due_7['Amount_ZAR'].sum())}")
    print(f"High-value unsettled: {len(high_value)} payments / {money(high_value['Amount_ZAR'].sum())}")
    print(f"Foreign-currency unsettled: {len(foreign)} payments / {money(foreign['Amount_ZAR'].sum())}")
    print(f"Payments with one or more exception flags: {len(exceptions)}")

    print("\nPRIORITY EXCEPTIONS")
    if exceptions.empty:
        print("No payment exceptions identified under the configured rules.")
    else:
        priority = exceptions.sort_values(
            ["Exception_Severity", "Days_To_Due", "Amount_ZAR"],
            ascending=[True, True, False],
        )
        for _, row in priority.head(12).iterrows():
            print(
                f"{row['Transaction_ID']} | {row['Due_Date'].date()} | "
                f"{row['Counterparty']} | {money(row['Amount_ZAR'])} | "
                f"{row['Exception_Severity']} | {row['Exception_Flags']}"
            )

    print("\nOUTPUT FILES")
    for name, path in paths.items():
        print(f"{path.name}: {path}")

    print("\nCONTROL NOTES")
    print("- Reports identify exceptions only; they do not approve or initiate payments.")
    print("- Paid transactions are retained in detail but excluded from outstanding obligations.")
    print("- Expected and pending inflows are placed in a separate collections report.")
    print("- High-value threshold and FX rates are illustrative assumptions.")
    print("- Overdue status is measured against the selected as-of date.")
    print("- Company-specific reports are stored separately; source transaction data remains governed by the input file.")
    return 0




if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # show a concise, actionable message in the terminal
        print(f"\nERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
