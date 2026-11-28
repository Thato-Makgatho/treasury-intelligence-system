"""
Treasury Intelligence System - transaction data validation.

Supports both legacy synthetic data and company-configured CSV inputs.
Does not connect to banks or payment rails.
"""

import argparse
from pathlib import Path
import pandas as pd

from company_config import load_company_config

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_SOURCE = ROOT / "03_DATA" / "synthetic" / "synthetic_transactions.csv"
DEFAULT_OUTPUT = ROOT / "03_DATA" / "processed" / "transaction_validation_report.csv"

REQUIRED = [
    "Transaction_ID", "Direction", "Category", "Counterparty",
    "Description", "Currency", "Amount_FC", "Due_Date", "Payment_Status"
]

VALID_DIRECTIONS = {"Inflow", "Outflow"}
VALID_CURRENCIES = {"ZAR", "USD", "EUR"}
VALID_STATUSES = {"Expected", "Pending", "Approved", "Paid"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate Treasury Intelligence System transaction data."
    )
    parser.add_argument(
        "--config",
        help="Optional company JSON configuration."
    )
    args = parser.parse_args()

    source = DEFAULT_SOURCE
    output = DEFAULT_OUTPUT
    valid_currencies = set(VALID_CURRENCIES)
    company_name = "Legacy default configuration"

    if args.config:
        loaded = load_company_config(args.config)
        config = loaded["config"]
        company_name = config["company"]["legal_name"]
        source = loaded["transaction_path"]
        output = loaded["processed_dir"] / "transaction_validation_report.csv"
        valid_currencies = set(config["fx"]["rates_to_base"].keys())

    if not source.exists():
        raise FileNotFoundError(f"Input dataset not found: {source}")

    df = pd.read_csv(
        source,
        encoding="utf-8-sig",
        keep_default_na=False
    )

    missing_columns = [column for column in REQUIRED if column not in df.columns]
    if missing_columns:
        raise ValueError(f"Missing required columns: {missing_columns}")

    df["Amount_FC"] = pd.to_numeric(df["Amount_FC"], errors="coerce")
    df["Due_Date"] = pd.to_datetime(df["Due_Date"], errors="coerce")

    checks = pd.DataFrame(index=df.index)
    required_values = df[REQUIRED].astype("string")
    missing_required = required_values.isna() | required_values.apply(
        lambda column: column.str.strip().eq("").fillna(True)
    )
    checks["Missing_Required_Field"] = missing_required.any(axis=1)
    checks["Duplicate_Transaction_ID"] = df["Transaction_ID"].duplicated(keep=False)
    checks["Invalid_Direction"] = ~df["Direction"].isin(VALID_DIRECTIONS)
    checks["Invalid_Currency"] = ~df["Currency"].isin(valid_currencies)
    checks["Invalid_Status"] = ~df["Payment_Status"].isin(VALID_STATUSES)
    checks["Non_Positive_Amount"] = (
        df["Amount_FC"].isna() | (df["Amount_FC"] <= 0)
    )
    checks["Invalid_Due_Date"] = df["Due_Date"].isna()

    issue_columns = list(checks.columns)
    checks["Overall_Flag"] = checks[issue_columns].any(axis=1).map(
        {True: "REVIEW", False: "PASS"}
    )

    report = pd.concat([df, checks], axis=1)
    output.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(
        output,
        index=False,
        date_format="%Y-%m-%d",
        encoding="utf-8-sig",
    )

    passed = int((report["Overall_Flag"] == "PASS").sum())
    flagged = int((report["Overall_Flag"] == "REVIEW").sum())

    print("\nTREASURY TRANSACTION VALIDATION")
    print("--------------------------------")
    print(f"Company: {company_name}")
    print(f"Input file: {source}")
    print(f"Rows checked: {len(report)}")
    print(f"Passed: {passed}")
    print(f"Flagged for review: {flagged}")
    print(f"Report saved to: {output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
