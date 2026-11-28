#!/usr/bin/env python3
"""Run the Treasury Intelligence System modules in sequence and reconcile outputs.

This orchestration script does not replace the individual analytical modules.
It runs them in dependency order, builds a locale-safe cumulative FX/liquidity
bridge, then produces integrated KPI and reconciliation CSVs.

Run from the project root or any working directory:
    python 02_PYTHON/run_treasury_system.py --as-of-date 2026-11-27

All rates, shocks, thresholds and balances are illustrative training assumptions.
The system uses synthetic transactions and does not connect to banks or payment rails.
"""
from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable

from company_config import load_company_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PYTHON_DIR = PROJECT_ROOT / "02_PYTHON"
DATA_DIR = PROJECT_ROOT / "03_DATA"
SOURCE_DIR = DATA_DIR / "synthetic"
PROCESSED_DIR = DATA_DIR / "processed"
DASHBOARD_DIR = PROJECT_ROOT / "04_DASHBOARD"

FORECAST_START = date(2026, 11, 30)
FORECAST_END = date(2027, 2, 28)
FORECAST_WEEKS = 13
MINIMUM_LIQUIDITY = Decimal("2000000.00")
FX_DEPRECIATION_SHOCK = Decimal("0.15")
CENT = Decimal("0.01")
TOLERANCE = Decimal("0.02")


@dataclass
class Check:
    name: str
    actual: str
    expected: str
    passed: bool
    note: str = ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run all Treasury Intelligence System modules and reconcile outputs."
    )
    parser.add_argument(
        "--as-of-date",
        default="2026-11-27",
        help="Payment monitoring date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--forecast-start",
        default=FORECAST_START.isoformat(),
        help="Forecast start date in YYYY-MM-DD format; must be a Monday.",
    )
    parser.add_argument(
        "--config",
        help="Optional company JSON configuration. Without it, legacy defaults are used.",
    )
    return parser.parse_args()


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Required output/input file not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, object]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def dec(value: object, field: str) -> Decimal:
    try:
        # All model CSVs must use invariant decimal points (e.g. 1234.56).
        return Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"Invalid invariant numeric value for {field}: {value!r}") from exc


def money(value: Decimal) -> str:
    return f"R{value:,.2f}"


def close_enough(a: Decimal, b: Decimal, tolerance: Decimal = TOLERANCE) -> bool:
    return abs(a - b) <= tolerance


def is_true(value: object) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes", "y"}


def run_python_module(label: str, filename: str, args: Iterable[str] = ()) -> None:
    script = PYTHON_DIR / filename
    if not script.exists():
        raise FileNotFoundError(f"Cannot run {label}; script missing: {script}")
    print(f"\n{'=' * 76}\nSTEP: {label}\nSCRIPT: {script.name}\n{'=' * 76}", flush=True)
    subprocess.run(
        [sys.executable, str(script), *list(args)],
        cwd=PROJECT_ROOT,
        check=True,
    )


def build_fx_liquidity_bridge(
    forecast_path: Path = PROCESSED_DIR / "cash_forecast_detail.csv",
    fx_weekly_path: Path = PROCESSED_DIR / "fx_exposure_weekly.csv",
    output_path: Path = PROCESSED_DIR / "fx_liquidity_bridge.csv",
    forecast_weeks: int = FORECAST_WEEKS,
    fx_depreciation_shock: Decimal = FX_DEPRECIATION_SHOCK,
    minimum_liquidity: Decimal = MINIMUM_LIQUIDITY,
) -> list[dict[str, str]]:
    """Apply configured weekly net FX exposure to the Base cash forecast.

    Net exposure = gross payables less gross receivables.
    A depreciation shock increases the cost of net foreign-currency payables.
    Net foreign-currency receivables offset that additional cost.
    """
    forecast_rows = [
        row for row in read_csv(forecast_path)
        if row.get("Scenario") == "Base"
    ]
    fx_rows = read_csv(fx_weekly_path)

    if len(forecast_rows) != forecast_weeks:
        raise ValueError(
            f"Expected {forecast_weeks} Base forecast weeks; "
            f"found {len(forecast_rows)}."
        )

    weekly_net_exposure: dict[str, Decimal] = {}
    for row in fx_rows:
        week = row["Week_Start"]
        payables = dec(row["Gross_Payables_ZAR"], "Gross_Payables_ZAR")
        receivables = dec(row["Gross_Receivables_ZAR"], "Gross_Receivables_ZAR")
        weekly_net_exposure[week] = (
            weekly_net_exposure.get(week, Decimal("0"))
            + payables - receivables
        )

    cumulative_fx_cost = Decimal("0")
    results: list[dict[str, str]] = []

    for row in sorted(forecast_rows, key=lambda item: item["Week_Start"]):
        week = row["Week_Start"]
        base_cash = dec(row["Closing_Cash_ZAR"], "Closing_Cash_ZAR")
        weekly_net = weekly_net_exposure.get(week, Decimal("0"))
        weekly_fx_cost = weekly_net * fx_depreciation_shock
        cumulative_fx_cost += weekly_fx_cost

        adjusted_cash = base_cash - cumulative_fx_cost
        shortfall = max(
            Decimal("0"),
            minimum_liquidity - adjusted_cash
        )

        results.append({
            "Week_Start": week,
            "Base_Closing_Cash_ZAR": f"{base_cash.quantize(CENT, rounding=ROUND_HALF_UP):.2f}",
            "Weekly_Net_FX_Cost_ZAR": f"{weekly_fx_cost.quantize(CENT, rounding=ROUND_HALF_UP):.2f}",
            "Cumulative_Net_FX_Cost_ZAR": f"{cumulative_fx_cost.quantize(CENT, rounding=ROUND_HALF_UP):.2f}",
            "FX_Adjusted_Closing_Cash_ZAR": f"{adjusted_cash.quantize(CENT, rounding=ROUND_HALF_UP):.2f}",
            "Liquidity_Shortfall_ZAR": f"{shortfall.quantize(CENT, rounding=ROUND_HALF_UP):.2f}",
            "Below_Minimum": str(adjusted_cash < minimum_liquidity),
        })

    write_csv(
        output_path,
        results,
        [
            "Week_Start",
            "Base_Closing_Cash_ZAR",
            "Weekly_Net_FX_Cost_ZAR",
            "Cumulative_Net_FX_Cost_ZAR",
            "FX_Adjusted_Closing_Cash_ZAR",
            "Liquidity_Shortfall_ZAR",
            "Below_Minimum",
        ],
    )

    print(f"FX/liquidity bridge saved: {output_path}")
    print(f"Configured FX depreciation shock: {fx_depreciation_shock:.1%}")
    print(f"Configured minimum liquidity: {money(minimum_liquidity)}")
    return results


def reconcile_and_write(
    source_path: Path = SOURCE_DIR / "synthetic_transactions.csv",
    processed_dir: Path = PROCESSED_DIR,
    forecast_start: date = FORECAST_START,
    forecast_weeks: int = FORECAST_WEEKS,
    fx_depreciation_shock: Decimal = FX_DEPRECIATION_SHOCK,
) -> tuple[list[Check], list[dict[str, str]]]:
    forecast_end = forecast_start + timedelta(weeks=forecast_weeks) - timedelta(days=1)
    source = read_csv(source_path)
    payment_detail = read_csv(processed_dir / "payment_monitoring_detail.csv")
    collections = read_csv(processed_dir / "collections_monitoring.csv")
    due_calendar = read_csv(processed_dir / "payment_due_calendar.csv")
    category_summary = read_csv(processed_dir / "payment_category_summary.csv")
    exceptions = read_csv(processed_dir / "payment_exceptions.csv")
    cash_detail = read_csv(processed_dir / "cash_forecast_detail.csv")
    fx_detail = read_csv(processed_dir / "fx_exposure_transaction_detail.csv")
    fx_weekly = read_csv(processed_dir / "fx_exposure_weekly.csv")
    rcf_detail = read_csv(processed_dir / "revolving_credit_facility_detail.csv")
    rcf_summary_rows = read_csv(processed_dir / "revolving_credit_facility_summary.csv")
    bridge = read_csv(processed_dir / "fx_liquidity_bridge.csv")

    checks: list[Check] = []

    # Source identity and direction checks.
    source_ids = [row["Transaction_ID"] for row in source]
    duplicate_count = len(source_ids) - len(set(source_ids))
    source_outflow_ids = {row["Transaction_ID"] for row in source if row["Direction"] == "Outflow"}
    source_inflow_ids = {row["Transaction_ID"] for row in source if row["Direction"] == "Inflow"}
    payment_ids = {row["Transaction_ID"] for row in payment_detail}
    collection_ids = {row["Transaction_ID"] for row in collections}

    checks.append(Check(
        "Source transaction IDs are unique", str(duplicate_count), "0 duplicates", duplicate_count == 0
    ))
    checks.append(Check(
        "Source records split into payments and collections",
        f"{len(source)} = {len(payment_detail)} + {len(collections)}",
        "Source count = payment rows + collection rows",
        len(source) == len(payment_detail) + len(collections),
    ))
    checks.append(Check(
        "Payment transaction IDs reconcile",
        f"{len(source_outflow_ids - payment_ids)} missing; {len(payment_ids - source_outflow_ids)} unexpected",
        "0 missing and 0 unexpected",
        source_outflow_ids == payment_ids,
    ))
    checks.append(Check(
        "Collection transaction IDs reconcile",
        f"{len(source_inflow_ids - collection_ids)} missing; {len(collection_ids - source_inflow_ids)} unexpected",
        "0 missing and 0 unexpected",
        source_inflow_ids == collection_ids,
    ))

    # Base cash forecast rows and rolling cash controls.
    base_rows = sorted(
        [row for row in cash_detail if row["Scenario"] == "Base"],
        key=lambda x: x["Week_Start"],
    )
    downside_rows = [row for row in cash_detail if row["Scenario"] == "Downside"]
    upside_rows = [row for row in cash_detail if row["Scenario"] == "Upside"]
    base_inflows = sum((dec(row["Inflows_ZAR"], "Inflows_ZAR") for row in base_rows), Decimal("0"))
    base_outflows = sum((dec(row["Outflows_ZAR"], "Outflows_ZAR") for row in base_rows), Decimal("0"))
    cash_roll_errors = 0
    for scenario in ("Base", "Downside", "Upside"):
        scenario_rows = sorted(
            [row for row in cash_detail if row["Scenario"] == scenario],
            key=lambda x: x["Week_Start"],
        )
        for index, row in enumerate(scenario_rows):
            opening = dec(row["Opening_Cash_ZAR"], "Opening_Cash_ZAR")
            inflows = dec(row["Inflows_ZAR"], "Inflows_ZAR")
            outflows = dec(row["Outflows_ZAR"], "Outflows_ZAR")
            closing = dec(row["Closing_Cash_ZAR"], "Closing_Cash_ZAR")
            if not close_enough(opening + inflows - outflows, closing):
                cash_roll_errors += 1
            if index and not close_enough(
                opening, dec(scenario_rows[index - 1]["Closing_Cash_ZAR"], "prior Closing_Cash_ZAR")
            ):
                cash_roll_errors += 1

    checks.append(Check(
        f"Cash forecast contains {forecast_weeks} weeks for each scenario",
        f"Base={len(base_rows)}, Downside={len(downside_rows)}, Upside={len(upside_rows)}",
        f"{forecast_weeks} weeks per scenario",
        len(base_rows) == len(downside_rows) == len(upside_rows) == forecast_weeks,
    ))
    checks.append(Check(
        "Base cash roll-forward reconciles",
        f"{cash_roll_errors} weekly arithmetic/roll-forward errors",
        "0 errors",
        cash_roll_errors == 0,
    ))

    # Payment and collection amounts: compare only unsettled rows inside forecast horizon.
    payment_open_all = [
        row for row in payment_detail if is_true(row.get("Unsettled_Flag", ""))
    ]
    payment_open_in_horizon = [
        row for row in payment_open_all
        if forecast_start.isoformat() <= row["Due_Date"] <= forecast_end.isoformat()
    ]
    collection_open_in_horizon = [
        row for row in collections
        if row.get("Payment_Status", "").strip().upper() != "PAID"
        and forecast_start.isoformat() <= row["Due_Date"] <= forecast_end.isoformat()
    ]
    payment_open_total = sum((dec(row["Amount_ZAR"], "payment Amount_ZAR") for row in payment_open_in_horizon), Decimal("0"))
    all_open_payment_total = sum((dec(row["Amount_ZAR"], "open payment Amount_ZAR") for row in payment_open_all), Decimal("0"))
    collection_open_total = sum((dec(row["Amount_ZAR"], "collection Amount_ZAR") for row in collection_open_in_horizon), Decimal("0"))
    calendar_total = sum((dec(row["Total_Open_Payments_ZAR"], "Total_Open_Payments_ZAR") for row in due_calendar), Decimal("0"))
    category_total = sum((dec(row["Outstanding_Amount_ZAR"], "Outstanding_Amount_ZAR") for row in category_summary), Decimal("0"))

    checks.append(Check(
        "Unsettled payment value matches Base forecast outflows",
        money(payment_open_total), money(base_outflows), close_enough(payment_open_total, base_outflows),
    ))
    checks.append(Check(
        "Unsettled collections value matches Base forecast inflows",
        money(collection_open_total), money(base_inflows), close_enough(collection_open_total, base_inflows),
    ))
    checks.append(Check(
        "Payment detail reconciles to weekly due calendar",
        money(all_open_payment_total), money(calendar_total), close_enough(all_open_payment_total, calendar_total),
    ))
    checks.append(Check(
        "Payment detail reconciles to category summary",
        money(all_open_payment_total), money(category_total), close_enough(all_open_payment_total, category_total),
    ))
    exception_ids = {row["Transaction_ID"] for row in exceptions}
    checks.append(Check(
        "Payment exceptions are a subset of payment detail",
        f"{len(exception_ids - payment_ids)} unexpected exception IDs",
        "0 unexpected exception IDs",
        exception_ids.issubset(payment_ids),
    ))

    # FX transaction detail and weekly aggregation checks.
    source_fx_ids = {
        row["Transaction_ID"] for row in source
        if row["Currency"].upper() != "ZAR"
        and row["Payment_Status"].strip().upper() != "PAID"
        and forecast_start.isoformat() <= row["Due_Date"] <= forecast_end.isoformat()
    }
    fx_ids = {row["Transaction_ID"] for row in fx_detail}
    fx_detail_payables = sum((
        dec(row["Amount_ZAR_Base"], "Amount_ZAR_Base")
        for row in fx_detail if row["Direction"] == "Outflow"
    ), Decimal("0"))
    fx_weekly_payables = sum((dec(row["Gross_Payables_ZAR"], "Gross_Payables_ZAR") for row in fx_weekly), Decimal("0"))
    fx_detail_receivables = sum((
        dec(row["Amount_ZAR_Base"], "Amount_ZAR_Base")
        for row in fx_detail if row["Direction"] == "Inflow"
    ), Decimal("0"))
    fx_weekly_receivables = sum((dec(row["Gross_Receivables_ZAR"], "Gross_Receivables_ZAR") for row in fx_weekly), Decimal("0"))

    checks.append(Check(
        "Foreign-currency transaction IDs reconcile",
        f"{len(source_fx_ids)} expected; {len(fx_ids)} produced",
        "Exact ID match",
        source_fx_ids == fx_ids,
    ))
    checks.append(Check(
        "FX weekly payables reconcile to transaction detail",
        money(fx_weekly_payables), money(fx_detail_payables), close_enough(fx_weekly_payables, fx_detail_payables),
    ))
    checks.append(Check(
        "FX weekly receivables reconcile to transaction detail",
        money(fx_weekly_receivables), money(fx_detail_receivables), close_enough(fx_weekly_receivables, fx_detail_receivables),
    ))

    # FX bridge checks: 13 weeks, cumulative impact, and cash bridge formula.
    bridge_errors = 0
    prior_cumulative = Decimal("0")
    total_fx_cost = Decimal("0")
    for row in sorted(bridge, key=lambda x: x["Week_Start"]):
        base_cash = dec(row["Base_Closing_Cash_ZAR"], "Base_Closing_Cash_ZAR")
        weekly_cost = dec(row["Weekly_Net_FX_Cost_ZAR"], "Weekly_Net_FX_Cost_ZAR")
        cumulative = dec(row["Cumulative_Net_FX_Cost_ZAR"], "Cumulative_Net_FX_Cost_ZAR")
        adjusted = dec(row["FX_Adjusted_Closing_Cash_ZAR"], "FX_Adjusted_Closing_Cash_ZAR")
        if not close_enough(prior_cumulative + weekly_cost, cumulative):
            bridge_errors += 1
        if not close_enough(base_cash - cumulative, adjusted):
            bridge_errors += 1
        prior_cumulative = cumulative

    # Use the final cumulative bridge value as the reported total.
    # This avoids summing individually rounded weekly display values.
    total_fx_cost = prior_cumulative

    # Apply the same explicit cent-rounding convention to the aggregate check.
    expected_net_fx_cost = (
        (fx_weekly_payables - fx_weekly_receivables) * fx_depreciation_shock
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    checks.append(Check(
        f"FX/liquidity bridge contains {forecast_weeks} weeks",
        str(len(bridge)), str(forecast_weeks), len(bridge) == forecast_weeks,
    ))
    checks.append(Check(
        "FX/liquidity bridge cumulative arithmetic reconciles",
        f"{bridge_errors} errors", "0 errors", bridge_errors == 0,
    ))
    checks.append(Check(
        "FX shock impact reconciles to weekly net exposure",
        money(total_fx_cost), money(expected_net_fx_cost),
        total_fx_cost == expected_net_fx_cost,
        note=(
            "Final cumulative bridge compared with aggregate net FX exposure; "
            "both rounded to cents using ROUND_HALF_UP."
        ),
    ))

    # Revolving facility roll-forward and facility-limit controls.
    rcf_summary = rcf_summary_rows[0] if rcf_summary_rows else {}
    facility_limit = dec(rcf_summary.get("Facility_Limit_ZAR", "0"), "Facility_Limit_ZAR")
    minimum_liquidity = dec(rcf_summary.get("Minimum_Liquidity_ZAR", "0"), "Minimum_Liquidity_ZAR")
    rcf_rows = sorted(rcf_detail, key=lambda x: x["Week_Start"])
    rcf_errors = 0
    liquidity_breach_weeks = 0
    observed_max_unfunded = Decimal("0.00")
    for index, row in enumerate(rcf_rows):
        opening_debt = dec(row["Opening_Facility_Balance_ZAR"], "Opening_Facility_Balance_ZAR")
        draw = dec(row["Facility_Draw_ZAR"], "Facility_Draw_ZAR")
        repayment = dec(row["Facility_Repayment_ZAR"], "Facility_Repayment_ZAR")
        closing_debt = dec(row["Closing_Facility_Balance_ZAR"], "Closing_Facility_Balance_ZAR")
        available = dec(row["Available_Facility_ZAR"], "Available_Facility_ZAR")
        opening_cash = dec(row["Opening_Cash_ZAR"], "Opening_Cash_ZAR")
        inflows = dec(row["Inflows_ZAR"], "Inflows_ZAR")
        outflows = dec(row["Outflows_ZAR"], "Outflows_ZAR")
        interest = dec(row["Interest_Expense_ZAR"], "Interest_Expense_ZAR")
        cash_before_financing = dec(row["Cash_Before_Financing_ZAR"], "Cash_Before_Financing_ZAR")
        closing_cash = dec(row["Closing_Cash_ZAR"], "Closing_Cash_ZAR")
        unfunded = dec(row["Unfunded_Liquidity_Shortfall_ZAR"], "Unfunded_Liquidity_Shortfall_ZAR")
        if not close_enough(opening_debt + draw - repayment, closing_debt):
            rcf_errors += 1
        if not close_enough(closing_debt + available, facility_limit):
            rcf_errors += 1
        if not close_enough(opening_cash + inflows - outflows - interest, cash_before_financing):
            rcf_errors += 1
        if not close_enough(cash_before_financing + draw - repayment, closing_cash):
            rcf_errors += 1
        if closing_debt > facility_limit:
            rcf_errors += 1

        expected_unfunded = max(
            Decimal("0.00"),
            minimum_liquidity - closing_cash
        )

        if not close_enough(unfunded, expected_unfunded):
            rcf_errors += 1

        if closing_cash < minimum_liquidity:
            liquidity_breach_weeks += 1

        observed_max_unfunded = max(
            observed_max_unfunded,
            unfunded
        )
        if index:
            prior = rcf_rows[index - 1]
            if not close_enough(
                opening_debt, dec(prior["Closing_Facility_Balance_ZAR"], "prior debt")
            ):
                rcf_errors += 1
            if not close_enough(
                opening_cash, dec(prior["Closing_Cash_ZAR"], "prior cash")
            ):
                rcf_errors += 1

    checks.append(Check(
        f"Revolving facility contains {forecast_weeks} weekly records",
        str(len(rcf_rows)), str(forecast_weeks), len(rcf_rows) == forecast_weeks,
    ))
    checks.append(Check(
        "Revolving facility debt, availability and cash arithmetic integrity",
        f"{rcf_errors} technical errors",
        "0 technical errors",
        rcf_errors == 0,
    ))

    summary_breach_weeks = int(
        dec(
            rcf_summary.get("Weeks_Below_Minimum", "0"),
            "Weeks_Below_Minimum",
        )
    )

    summary_max_unfunded = dec(
        rcf_summary.get("Maximum_Unfunded_Shortfall_ZAR", "0"),
        "Maximum_Unfunded_Shortfall_ZAR",
    )

    liquidity_metrics_match = (
        summary_breach_weeks == liquidity_breach_weeks
        and close_enough(
            summary_max_unfunded,
            observed_max_unfunded,
        )
    )

    checks.append(Check(
        "Facility liquidity-risk metrics reconcile to weekly schedule",
        (
            f"{liquidity_breach_weeks} breach weeks; "
            f"maximum unfunded {money(observed_max_unfunded)}"
        ),
        (
            f"{summary_breach_weeks} breach weeks; "
            f"maximum unfunded {money(summary_max_unfunded)}"
        ),
        liquidity_metrics_match,
        note=(
            "Liquidity breaches are reported as treasury risk outcomes, "
            "not technical model calculation failures."
        ),
    ))

    # Persist reconciliation report.
    reconciliation_rows = [
        {
            "Check": check.name,
            "Actual": check.actual,
            "Expected": check.expected,
            "Status": "PASS" if check.passed else "FAIL",
            "Note": check.note,
        }
        for check in checks
    ]
    write_csv(
        processed_dir / "model_reconciliation.csv",
        reconciliation_rows,
        ["Check", "Actual", "Expected", "Status", "Note"],
    )

    # Consolidated KPI table for Excel/dashboard integration.
    cash_summary = read_csv(processed_dir / "cash_forecast_summary.csv")
    cash_by_scenario = {row["Scenario"]: row for row in cash_summary}
    rcf = rcf_summary
    currency_summary = read_csv(processed_dir / "fx_exposure_by_currency.csv")
    fx_payables_by_currency = {
        row["Currency"]: dec(row["Gross_Payables_ZAR"], "Gross_Payables_ZAR")
        for row in currency_summary
    }
    payment_summary_rows = read_csv(processed_dir / "payment_monitoring_summary.csv")
    payment_metrics = {row["Metric"]: row["Value"] for row in payment_summary_rows}

    bridge_sorted = sorted(bridge, key=lambda x: x["Week_Start"])
    lowest_bridge_cash = min(dec(row["FX_Adjusted_Closing_Cash_ZAR"], "FX_Adjusted_Closing_Cash_ZAR") for row in bridge_sorted)
    bridge_breaches = sum(1 for row in bridge_sorted if is_true(row["Below_Minimum"]))

    kpis: list[dict[str, str]] = []
    def add_kpi(area: str, name: str, value: object, unit: str, definition: str) -> None:
        kpis.append({"Area": area, "KPI": name, "Value": str(value), "Unit": unit, "Definition": definition})

    for scenario in ("Base", "Downside", "Upside"):
        row = cash_by_scenario[scenario]
        add_kpi("Cash Forecast", f"{scenario} Week 13 Closing Cash", row["Week_13_Closing_Cash_ZAR"], "ZAR", "Forecast closing cash in week 13.")
        add_kpi("Cash Forecast", f"{scenario} Weeks Below Minimum", row["Weeks_Below_Minimum"], "weeks", "Number of forecast weeks below the minimum liquidity threshold.")
    add_kpi("Liquidity", "RCF Peak Facility Balance", rcf.get("Peak_Facility_Balance_ZAR", ""), "ZAR", "Maximum outstanding revolving facility balance in the downside simulation.")
    add_kpi("Liquidity", "RCF Total Interest Expense", rcf.get("Total_Interest_Expense_ZAR", ""), "ZAR", "Illustrative weekly interest expense over the forecast horizon.")
    add_kpi("Liquidity", "RCF Ending Available Facility", rcf.get("Ending_Available_Facility_ZAR", ""), "ZAR", "Facility limit less ending drawn balance.")
    add_kpi("FX Risk", "USD Gross Payables", f"{fx_payables_by_currency.get('USD', Decimal('0')):.2f}", "ZAR", "USD payables translated at the illustrative USD/ZAR rate.")
    add_kpi("FX Risk", "EUR Gross Payables", f"{fx_payables_by_currency.get('EUR', Decimal('0')):.2f}", "ZAR", "EUR payables translated at the illustrative EUR/ZAR rate.")
    add_kpi("FX Risk", f"{fx_depreciation_shock:.0%} Net FX Cash Impact", f"{total_fx_cost:.2f}", "ZAR", f"Cumulative additional rand cost from a parallel {fx_depreciation_shock:.0%} depreciation, based on weekly net FX exposure.")
    add_kpi("Integrated Liquidity", "Lowest FX Adjusted Closing Cash", f"{lowest_bridge_cash:.2f}", "ZAR", "Lowest Base-scenario weekly closing cash after cumulative FX shock impact.")
    add_kpi("Integrated Liquidity", "FX Adjusted Weeks Below Minimum", bridge_breaches, "weeks", "Number of FX-adjusted Base forecast weeks below the minimum liquidity threshold.")
    add_kpi("Payments", "Outstanding Payment Value", payment_metrics.get("Outstanding_Payment_Amount_ZAR", ""), "ZAR", "Unsettled payment obligations in the payment monitoring report.")
    add_kpi("Payments", "Pending Approval Value", payment_metrics.get("Pending_Approval_Amount_ZAR", ""), "ZAR", "Unsettled payments awaiting authorisation.")
    add_kpi("Payments", "Payment Exception Count", payment_metrics.get("Exception_Payment_Count", ""), "payments", "Unique unsettled payments with one or more exception flags.")
    write_csv(
        processed_dir / "integrated_treasury_kpis.csv",
        kpis,
        ["Area", "KPI", "Value", "Unit", "Definition"],
    )

    return checks, kpis


def main() -> int:
    args = parse_args()

    try:
        as_of_date = date.fromisoformat(args.as_of_date)
    except ValueError as exc:
        raise ValueError("--as-of-date must use YYYY-MM-DD format.") from exc

    try:
        forecast_start = date.fromisoformat(args.forecast_start)
    except ValueError as exc:
        raise ValueError("--forecast-start must use YYYY-MM-DD format.") from exc

    if forecast_start.weekday() != 0:
        raise ValueError("--forecast-start must be a Monday.")

    company_context = None
    config_path = None

    if args.config:
        company_context = load_company_config(args.config)

        config_path = Path(args.config)
        if not config_path.is_absolute():
            config_path = PROJECT_ROOT / config_path
        config_path = config_path.resolve()

        config = company_context["config"]
        company = config["company"]
        treasury = config["treasury"]
        fx_config = config["fx"]
        facility = config["credit_facility"]

        if company["base_currency"] != "ZAR":
            raise ValueError(
                "The current integrated output and reconciliation layer "
                "supports ZAR reporting currency only."
            )

        if not facility["enabled"]:
            raise ValueError(
                "The integrated runner requires an enabled credit facility. "
                "A no-facility operating mode has not yet been implemented."
            )

        forecast_weeks = int(treasury["forecast_horizon_weeks"])
        minimum_liquidity = Decimal(str(treasury["minimum_liquidity"]))
        fx_depreciation_shock = Decimal(str(fx_config["depreciation_stress_pct"]))

        source_path = company_context["transaction_path"]
        processed_dir = company_context["processed_dir"]
        dashboard_dir = company_context["dashboard_dir"]

        company_name = company["legal_name"]
        company_id = company["company_id"]
        industry = company["industry"]

        common_config_args = ["--config", str(config_path)]

    else:
        forecast_weeks = FORECAST_WEEKS
        minimum_liquidity = MINIMUM_LIQUIDITY
        fx_depreciation_shock = FX_DEPRECIATION_SHOCK

        source_path = SOURCE_DIR / "synthetic_transactions.csv"
        processed_dir = PROCESSED_DIR
        dashboard_dir = DASHBOARD_DIR

        company_name = "Legacy default configuration"
        company_id = "legacy_default"
        industry = "legacy"

        common_config_args = []

    forecast_end = (
        forecast_start + timedelta(weeks=forecast_weeks) - timedelta(days=1)
    )

    if not source_path.exists():
        raise FileNotFoundError(f"Transaction file not found: {source_path}")

    processed_dir.mkdir(parents=True, exist_ok=True)
    dashboard_dir.mkdir(parents=True, exist_ok=True)

    print("TREASURY INTELLIGENCE SYSTEM - INTEGRATED RUNNER")
    print("=" * 76)
    print(f"Company: {company_name}")
    print(f"Company ID: {company_id}")
    print(f"Industry: {industry}")
    print(f"Project root: {PROJECT_ROOT}")
    print(f"Python interpreter: {sys.executable}")
    print(f"Transaction input: {source_path}")
    print(f"Output directory: {processed_dir}")
    print(f"Payment monitoring as-of date: {as_of_date.isoformat()}")
    print(f"Forecast window: {forecast_start} to {forecast_end}")
    print(f"Forecast horizon: {forecast_weeks} weeks")
    print(f"Minimum liquidity: {money(minimum_liquidity)}")
    print(f"FX depreciation stress: {fx_depreciation_shock:.1%}")
    print(
        "Run order: validation -> cash forecast -> FX -> RCF "
        "-> payments -> bridge -> reconciliation"
    )

    validator = PYTHON_DIR / "validate_transactions.py"
    if validator.exists():
        run_python_module(
            "Transaction validation",
            "validate_transactions.py",
            common_config_args,
        )
    else:
        print(
            "\nWARNING: validate_transactions.py not found; "
            "running the analytical modules' own input checks."
        )

    forecast_args = common_config_args + [
        "--forecast-start", forecast_start.isoformat()
    ]

    run_python_module(
        "13-week cash forecast",
        "cash_forecast.py",
        forecast_args,
    )
    run_python_module(
        "FX exposure and sensitivity",
        "fx_risk_analysis.py",
        forecast_args,
    )
    run_python_module(
        "Revolving credit facility",
        "revolving_credit_facility.py",
        common_config_args,
    )
    run_python_module(
        "Payment monitoring",
        "payment_monitoring.py",
        common_config_args + [
            "--as-of-date", as_of_date.isoformat(),
            "--forecast-start", forecast_start.isoformat(),
        ],
    )

    print(
        f"\n{'=' * 76}\nSTEP: FX/liquidity integration bridge\n{'=' * 76}",
        flush=True,
    )

    build_fx_liquidity_bridge(
        forecast_path=processed_dir / "cash_forecast_detail.csv",
        fx_weekly_path=processed_dir / "fx_exposure_weekly.csv",
        output_path=processed_dir / "fx_liquidity_bridge.csv",
        forecast_weeks=forecast_weeks,
        fx_depreciation_shock=fx_depreciation_shock,
        minimum_liquidity=minimum_liquidity,
    )

    print(
        f"\n{'=' * 76}\nSTEP: Cross-module reconciliation\n{'=' * 76}",
        flush=True,
    )

    checks, kpis = reconcile_and_write(
        source_path=source_path,
        processed_dir=processed_dir,
        forecast_start=forecast_start,
        forecast_weeks=forecast_weeks,
        fx_depreciation_shock=fx_depreciation_shock,
    )

    passed = sum(1 for check in checks if check.passed)
    failed = len(checks) - passed

    print("\nINTEGRATED RECONCILIATION RESULTS")
    print("-" * 76)

    for check in checks:
        status = "PASS" if check.passed else "FAIL"
        print(f"[{status}] {check.name}: {check.actual} (expected: {check.expected})")
        if check.note:
            print(f"       {check.note}")

    print("-" * 76)
    print(f"Passed: {passed}")
    print(f"Failed: {failed}")
    print(f"KPIs written: {len(kpis)}")
    print(f"Reconciliation report: {processed_dir / 'model_reconciliation.csv'}")
    print(f"Integrated KPI report: {processed_dir / 'integrated_treasury_kpis.csv'}")

    if failed:
        print(
            "\nRESULT: One or more controls failed. "
            "Review model_reconciliation.csv before using outputs."
        )
        return 2

    print("\nRESULT: All integrated controls passed.")
    print("Outputs are ready for dashboard integration.")
    print(
        "MODELLING NOTE: Synthetic data and illustrative assumptions only; "
        "this is not a live treasury platform."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(f"\nERROR: Module failed: {exc.cmd} (exit code {exc.returncode})", file=sys.stderr)
        raise SystemExit(exc.returncode or 1)
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
