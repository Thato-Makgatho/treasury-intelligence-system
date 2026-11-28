"""13-week cash forecast engine for the Treasury Intelligence System.

This prototype uses synthetic transaction records and explicitly illustrative
assumptions. It is not connected to a bank, ERP, payment platform, or live FX feed.

Run from any working directory:
    python cash_forecast.py

The script expects this project structure:
    01_EXCEL_MODEL/
    02_PYTHON/cash_forecast.py
    03_DATA/synthetic/synthetic_transactions.csv
    03_DATA/processed/
    04_DASHBOARD/
"""

from __future__ import annotations

from pathlib import Path
import argparse
import sys

from company_config import load_company_config

import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter


# ---------------------------------------------------------------------------
# 1. MODEL ASSUMPTIONS â€” illustrative values for this portfolio prototype
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parents[1]
INPUT_FILE = PROJECT_ROOT / "03_DATA" / "synthetic" / "synthetic_transactions.csv"
PROCESSED_DIR = PROJECT_ROOT / "03_DATA" / "processed"
DASHBOARD_DIR = PROJECT_ROOT / "04_DASHBOARD"

FORECAST_START = pd.Timestamp("2026-11-30")  # Monday; first forecast week
FORECAST_WEEKS = 13
OPENING_CASH_ZAR = 3_500_000.00
MINIMUM_LIQUIDITY_ZAR = 2_000_000.00

# Illustrative spot rates: ZAR value of one unit of foreign currency.
# Replace with sourced, dated rates in a production-quality model.
FX_RATES_ZAR = {
    "ZAR": 1.00,
    "USD": 17.50,
    "EUR": 20.00,
}

# A positive FX shock represents ZAR depreciation against non-ZAR currencies.
# ZAR-denominated amounts are not changed by the FX shock.
SCENARIOS = {
    "Base": {"receipt_multiplier": 1.00, "outflow_multiplier": 1.00, "fx_shock": 0.00},
    "Downside": {"receipt_multiplier": 0.78, "outflow_multiplier": 1.10, "fx_shock": 0.15},
    "Upside": {"receipt_multiplier": 1.05, "outflow_multiplier": 0.98, "fx_shock": -0.02},
}

# Future pending, expected and approved items are treated as forecast cash
# movements. Pending amounts are included at 100% in this simple prototype;
# a more advanced model can probability-weight uncertain receipts/payments.
# Paid items are excluded to avoid counting already-settled transactions again.
FORECAST_STATUSES = {"Pending", "Expected", "Approved"}
EXCLUDED_SETTLED_STATUS = "Paid"
REQUIRED_COLUMNS = {
    "Transaction_ID",
    "Direction",
    "Category",
    "Currency",
    "Amount_FC",
    "Due_Date",
    "Payment_Status",
}


def load_and_check_transactions(
    file_path: Path,
    fx_rates: dict[str, float],
    forecast_start: pd.Timestamp,
    forecast_weeks: int,
    base_currency: str,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Load transactions and check the fields needed by the forecast."""
    if not file_path.exists():
        raise FileNotFoundError(f"Transaction file not found: {file_path}")

    data = pd.read_csv(file_path)
    missing = REQUIRED_COLUMNS.difference(data.columns)
    if missing:
        raise ValueError(f"Required columns missing from CSV: {', '.join(sorted(missing))}")

    counts = {"input_rows": int(len(data))}

    data["Direction"] = data["Direction"].astype("string").str.strip().str.title()
    data["Currency"] = data["Currency"].astype("string").str.strip().str.upper()
    data["Payment_Status"] = data["Payment_Status"].astype("string").str.strip().str.title()
    data["Due_Date"] = pd.to_datetime(data["Due_Date"], errors="coerce")
    data["Amount_FC"] = pd.to_numeric(data["Amount_FC"], errors="coerce")

    invalid_dates = int(data["Due_Date"].isna().sum())
    invalid_amounts = int(data["Amount_FC"].isna().sum())
    if invalid_dates or invalid_amounts:
        raise ValueError(
            f"Cannot forecast: {invalid_dates} invalid due date(s) and "
            f"{invalid_amounts} invalid amount(s). Correct the source data first."
        )
    if (data["Amount_FC"] < 0).any():
        raise ValueError("Cannot forecast: Amount_FC contains negative values.")

    invalid_directions = sorted(set(data["Direction"].dropna()) - {"Inflow", "Outflow"})
    if invalid_directions:
        raise ValueError(f"Unrecognised Direction value(s): {invalid_directions}")

    if data["Payment_Status"].isna().any():
        missing_status_rows = data.index[data["Payment_Status"].isna()].tolist()
        raise ValueError(
            "Cannot forecast: Payment_Status is blank for row index(es) "
            f"{missing_status_rows[:10]}. Correct the source data first."
        )

    recognised_statuses = FORECAST_STATUSES | {EXCLUDED_SETTLED_STATUS}
    invalid_statuses = sorted(set(data["Payment_Status"]) - recognised_statuses)
    if invalid_statuses:
        raise ValueError(
            f"Unrecognised Payment_Status value(s): {invalid_statuses}. "
            "Review the status mapping before forecasting."
        )

    unknown_currencies = sorted(set(data["Currency"].dropna()) - set(fx_rates))
    if unknown_currencies:
        raise ValueError(
            f"No FX rate configured for: {unknown_currencies}. "
            "Add validated rates to the company FX configuration."
        )

    counts["pending_included"] = int(data["Payment_Status"].eq("Pending").sum())
    counts["expected_included"] = int(data["Payment_Status"].eq("Expected").sum())
    counts["approved_included"] = int(data["Payment_Status"].eq("Approved").sum())
    counts["paid_excluded"] = int(data["Payment_Status"].eq(EXCLUDED_SETTLED_STATUS).sum())
    eligible = data[data["Payment_Status"].isin(FORECAST_STATUSES)].copy()
    counts["forecast_status_records"] = int(len(eligible))

    forecast_end_exclusive = forecast_start + pd.Timedelta(weeks=forecast_weeks)
    in_horizon = eligible[
        eligible["Due_Date"].ge(forecast_start)
        & eligible["Due_Date"].lt(forecast_end_exclusive)
    ].copy()
    counts["eligible_outside_horizon"] = int(len(eligible) - len(in_horizon))
    counts["forecast_transactions"] = int(len(in_horizon))

    in_horizon["Week_Start"] = (
        in_horizon["Due_Date"]
        - pd.to_timedelta(in_horizon["Due_Date"].dt.day_of_week, unit="D")
    )
    in_horizon["Base_FX_Rate_ZAR"] = in_horizon["Currency"].map(fx_rates)
    return in_horizon, counts


def build_scenario_forecast(
    transactions: pd.DataFrame,
    scenario_name: str,
    assumptions: dict,
    forecast_start: pd.Timestamp,
    forecast_weeks: int,
    opening_cash: float,
    minimum_liquidity: float,
    base_currency: str,
) -> pd.DataFrame:
    """Aggregate transaction cash flows and roll cash forward week by week."""
    weeks = pd.DataFrame(
        {"Week_Start": pd.date_range(forecast_start, periods=forecast_weeks, freq="W-MON")}
    )

    working = transactions.copy()
    fx_factor = 1.0 + assumptions["fx_shock"]
    # FX shocks affect foreign-currency items only; ZAR remains at R1 per R1.
    working["Scenario_FX_Rate_ZAR"] = working["Base_FX_Rate_ZAR"]
    foreign_mask = working["Currency"].ne(base_currency)
    working.loc[foreign_mask, "Scenario_FX_Rate_ZAR"] *= fx_factor
    working["Base_Amount_ZAR"] = working["Amount_FC"] * working["Base_FX_Rate_ZAR"]
    working["Scenario_Amount_ZAR"] = working["Amount_FC"] * working["Scenario_FX_Rate_ZAR"]

    is_inflow = working["Direction"].eq("Inflow")
    working["Scenario_Inflows_ZAR"] = 0.0
    working["Scenario_Outflows_ZAR"] = 0.0
    working.loc[is_inflow, "Scenario_Inflows_ZAR"] = (
        working.loc[is_inflow, "Scenario_Amount_ZAR"] * assumptions["receipt_multiplier"]
    )
    working.loc[~is_inflow, "Scenario_Outflows_ZAR"] = (
        working.loc[~is_inflow, "Scenario_Amount_ZAR"] * assumptions["outflow_multiplier"]
    )

    weekly = working.groupby("Week_Start", as_index=False).agg(
        Inflows_ZAR=("Scenario_Inflows_ZAR", "sum"),
        Outflows_ZAR=("Scenario_Outflows_ZAR", "sum"),
        Transaction_Count=("Transaction_ID", "count"),
    )
    result = weeks.merge(weekly, on="Week_Start", how="left").fillna(
        {"Inflows_ZAR": 0.0, "Outflows_ZAR": 0.0, "Transaction_Count": 0}
    )
    result["Transaction_Count"] = result["Transaction_Count"].astype(int)
    result["Net_Cash_Flow_ZAR"] = result["Inflows_ZAR"] - result["Outflows_ZAR"]

    opening_balances = []
    closing_balances = []
    current_opening = opening_cash
    for net_flow in result["Net_Cash_Flow_ZAR"]:
        opening_balances.append(current_opening)
        current_closing = current_opening + float(net_flow)
        closing_balances.append(current_closing)
        current_opening = current_closing

    result["Opening_Cash_ZAR"] = opening_balances
    result["Closing_Cash_ZAR"] = closing_balances
    result["Minimum_Liquidity_ZAR"] = minimum_liquidity
    result["Liquidity_Shortfall_ZAR"] = (
        minimum_liquidity - result["Closing_Cash_ZAR"]
    ).clip(lower=0)
    result["Below_Minimum"] = result["Closing_Cash_ZAR"] < minimum_liquidity
    result.insert(0, "Scenario", scenario_name)
    return result[
        [
            "Scenario",
            "Week_Start",
            "Opening_Cash_ZAR",
            "Inflows_ZAR",
            "Outflows_ZAR",
            "Net_Cash_Flow_ZAR",
            "Closing_Cash_ZAR",
            "Minimum_Liquidity_ZAR",
            "Liquidity_Shortfall_ZAR",
            "Below_Minimum",
            "Transaction_Count",
        ]
    ]


def make_summary(detail: pd.DataFrame, opening_cash: float) -> pd.DataFrame:
    """Produce one decision-focused summary row per scenario."""
    rows = []
    for scenario_name, group in detail.groupby("Scenario", sort=False):
        lowest_idx = group["Closing_Cash_ZAR"].idxmin()
        lowest_row = group.loc[lowest_idx]
        rows.append(
            {
                "Scenario": scenario_name,
                "Opening_Cash_ZAR": opening_cash,
                "Total_Inflows_ZAR": group["Inflows_ZAR"].sum(),
                "Total_Outflows_ZAR": group["Outflows_ZAR"].sum(),
                "Week_13_Closing_Cash_ZAR": group.iloc[-1]["Closing_Cash_ZAR"],
                "Lowest_Closing_Cash_ZAR": lowest_row["Closing_Cash_ZAR"],
                "Lowest_Cash_Week": lowest_row["Week_Start"].date().isoformat(),
                "Weeks_Below_Minimum": int(group["Below_Minimum"].sum()),
                "Maximum_Liquidity_Shortfall_ZAR": group["Liquidity_Shortfall_ZAR"].max(),
                "Transactions_In_Forecast": int(group["Transaction_Count"].sum()),
            }
        )
    return pd.DataFrame(rows)


def create_chart(
    detail: pd.DataFrame,
    output_file: Path,
    minimum_liquidity: float,
    scenarios: dict,
    forecast_weeks: int,
) -> None:
    """Save a chart of weekly closing cash balances under the three scenarios."""
    fig, ax = plt.subplots(figsize=(12, 6.5))
    for scenario_name in scenarios:
        group = detail[detail["Scenario"].eq(scenario_name)]
        ax.plot(
            group["Week_Start"],
            group["Closing_Cash_ZAR"],
            marker="o",
            linewidth=2.2,
            label=scenario_name,
        )

    ax.axhline(
        minimum_liquidity,
        linestyle="--",
        linewidth=1.8,
        label="Minimum liquidity threshold",
    )
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"R{value / 1_000_000:.1f}m"))
    ax.set_title(f"{forecast_weeks}-Week Cash Forecast - Scenario Comparison", fontsize=15, weight="bold")
    ax.set_xlabel("Week commencing")
    ax.set_ylabel("Projected closing cash")
    ax.grid(True, axis="y", alpha=0.25)
    ax.legend(frameon=False, ncol=2)
    fig.autofmt_xdate(rotation=30)
    fig.tight_layout()
    fig.savefig(output_file, dpi=180, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the Treasury Intelligence System cash forecast."
    )
    parser.add_argument(
        "--config",
        help="Optional company JSON configuration. Without it, legacy defaults are used.",
    )
    parser.add_argument(
        "--forecast-start",
        default=FORECAST_START.date().isoformat(),
        help="Forecast start date (must be a Monday), YYYY-MM-DD.",
    )
    args = parser.parse_args()

    forecast_start = pd.Timestamp(args.forecast_start)
    if pd.isna(forecast_start):
        raise ValueError("Invalid forecast start date.")
    if forecast_start.day_of_week != 0:
        raise ValueError("Forecast start date must be a Monday.")

    company_id = "legacy_default"
    company_name = "Legacy default configuration"
    industry = "unspecified"
    base_currency = "ZAR"

    # Preserve the original standalone behaviour when no company config is supplied.
    input_file = INPUT_FILE
    processed_dir = PROCESSED_DIR
    dashboard_dir = DASHBOARD_DIR
    forecast_weeks = FORECAST_WEEKS
    opening_cash = OPENING_CASH_ZAR
    minimum_liquidity = MINIMUM_LIQUIDITY_ZAR
    fx_rates = FX_RATES_ZAR
    depreciation_stress = 0.15

    if args.config:
        company_context = load_company_config(args.config)
        config = company_context["config"]
        company = config["company"]
        treasury = config["treasury"]
        fx = config["fx"]

        company_id = company["company_id"]
        company_name = company["legal_name"]
        industry = company["industry"]
        base_currency = company["base_currency"]

        # Current output fields and chart labels are ZAR-specific.
        if base_currency != "ZAR":
            raise ValueError(
                "This cash forecast version currently supports ZAR reporting "
                "only. Non-ZAR reporting currencies require a separate output-schema upgrade."
            )

        input_file = company_context["transaction_path"]
        processed_dir = company_context["processed_dir"]
        dashboard_dir = company_context["dashboard_dir"]

        forecast_weeks = int(treasury["forecast_horizon_weeks"])
        opening_cash = float(treasury["opening_cash"])
        minimum_liquidity = float(treasury["minimum_liquidity"])
        fx_rates = {
            currency: float(rate)
            for currency, rate in fx["rates_to_base"].items()
        }
        depreciation_stress = float(fx["depreciation_stress_pct"])

    scenarios = {
        "Base": {
            "receipt_multiplier": 1.00,
            "outflow_multiplier": 1.00,
            "fx_shock": 0.00,
        },
        "Downside": {
            "receipt_multiplier": 0.78,
            "outflow_multiplier": 1.10,
            "fx_shock": depreciation_stress,
        },
        "Upside": {
            "receipt_multiplier": 1.05,
            "outflow_multiplier": 0.98,
            "fx_shock": -0.02,
        },
    }

    print("TREASURY INTELLIGENCE SYSTEM - CASH FORECAST")
    print("=" * 58)
    print(f"Company: {company_name}")
    print(f"Company ID: {company_id}")
    print(f"Industry: {industry}")
    print(f"Reporting currency: {base_currency}")
    print(f"Forecast start: {forecast_start.date()}")
    print(f"Forecast horizon: {forecast_weeks} weeks")
    print(f"Opening available cash: R{opening_cash:,.2f}")
    print(f"Minimum liquidity threshold: R{minimum_liquidity:,.2f}")
    print(f"Downside FX depreciation stress: {depreciation_stress:.1%}")

    transactions, counts = load_and_check_transactions(
        input_file,
        fx_rates,
        forecast_start,
        forecast_weeks,
        base_currency,
    )

    all_scenarios = [
        build_scenario_forecast(
            transactions,
            name,
            assumptions,
            forecast_start,
            forecast_weeks,
            opening_cash,
            minimum_liquidity,
            base_currency,
        )
        for name, assumptions in scenarios.items()
    ]

    detail = pd.concat(all_scenarios, ignore_index=True)
    summary = make_summary(detail, opening_cash)

    processed_dir.mkdir(parents=True, exist_ok=True)
    dashboard_dir.mkdir(parents=True, exist_ok=True)

    detail_file = processed_dir / "cash_forecast_detail.csv"
    summary_file = processed_dir / "cash_forecast_summary.csv"
    chart_file = dashboard_dir / "cash_forecast_scenarios.png"
    audit_file = processed_dir / "cash_forecast_run_audit.csv"

    detail.to_csv(detail_file, index=False, date_format="%Y-%m-%d")
    summary.to_csv(summary_file, index=False)
    create_chart(
        detail,
        chart_file,
        minimum_liquidity,
        scenarios,
        forecast_weeks,
    )

    audit = pd.DataFrame(
        [{"Metric": key, "Value": value} for key, value in counts.items()]
        + [
            {"Metric": "company_id", "Value": company_id},
            {"Metric": "company_name", "Value": company_name},
            {"Metric": "industry", "Value": industry},
            {"Metric": "base_currency", "Value": base_currency},
            {"Metric": "forecast_start", "Value": forecast_start.date().isoformat()},
            {"Metric": "forecast_weeks", "Value": forecast_weeks},
            {"Metric": "opening_cash_zar", "Value": opening_cash},
            {"Metric": "minimum_liquidity_zar", "Value": minimum_liquidity},
            {"Metric": "downside_fx_depreciation_stress", "Value": depreciation_stress},
            {"Metric": "data_classification", "Value": "synthetic_demo" if args.config else "legacy_demo"},
        ]
    )
    audit.to_csv(audit_file, index=False)

    print("\nTRANSACTION SCOPE")
    print(f"Input records: {counts['input_rows']}")
    print(f"Pending records included: {counts['pending_included']}")
    print(f"Expected records included: {counts['expected_included']}")
    print(f"Approved records included: {counts['approved_included']}")
    print(f"Paid records excluded: {counts['paid_excluded']}")
    print(f"Eligible records outside forecast horizon: {counts['eligible_outside_horizon']}")
    print(f"Records included in forecast: {counts['forecast_transactions']}")

    display_columns = [
        "Scenario",
        "Week_13_Closing_Cash_ZAR",
        "Lowest_Closing_Cash_ZAR",
        "Weeks_Below_Minimum",
        "Maximum_Liquidity_Shortfall_ZAR",
    ]
    print("\nSCENARIO SUMMARY (ZAR)")
    print(summary[display_columns].to_string(index=False, formatters={
        "Week_13_Closing_Cash_ZAR": lambda x: f"R{x:,.2f}",
        "Lowest_Closing_Cash_ZAR": lambda x: f"R{x:,.2f}",
        "Maximum_Liquidity_Shortfall_ZAR": lambda x: f"R{x:,.2f}",
    }))

    print("\nOUTPUT FILES")
    print(f"Detailed weekly forecast: {detail_file}")
    print(f"Scenario summary: {summary_file}")
    print(f"Run audit: {audit_file}")
    print(f"Scenario chart: {chart_file}")
    print("\nMODELLING NOTE: Pending, expected and approved items are included at 100% of their listed amount.")
    print("A production forecast should assess receipt/payment certainty and expected settlement dates.")
    print("This is a synthetic demonstration model, not a live company or bank-connected forecast.")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
