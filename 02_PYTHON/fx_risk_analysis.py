#!/usr/bin/env python3
"""FX exposure and sensitivity analysis for the Treasury Intelligence System.

Uses synthetic transaction records. FX rates and shocks are illustrative inputs,
not live market quotes or forecasts. Exposure is bucketed by currency and week;
only same-week exposures in the same currency are naturally netted.
"""
from __future__ import annotations

from pathlib import Path
import argparse
import sys

from company_config import load_company_config

import pandas as pd
import matplotlib.pyplot as plt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
INPUT_FILE = PROJECT_ROOT / "03_DATA" / "synthetic" / "synthetic_transactions.csv"
OUTPUT_DIR = PROJECT_ROOT / "03_DATA" / "processed"
DASHBOARD_DIR = PROJECT_ROOT / "04_DASHBOARD"

FORECAST_START = pd.Timestamp("2026-11-30")
FORECAST_WEEKS = 13
FORECAST_END = FORECAST_START + pd.Timedelta(weeks=FORECAST_WEEKS) - pd.Timedelta(days=1)

# Illustrative ZAR per 1 unit of foreign currency. Replace with dated market rates
# before using this model for a real treasury decision.
FX_RATES_ZAR = {
    "ZAR": 1.00,
    "USD": 17.50,
    "EUR": 20.00,
}

ELIGIBLE_STATUSES = {"PENDING", "EXPECTED", "APPROVED"}
EXCLUDED_STATUSES = {"PAID"}
SHOCKS = [-0.15, -0.10, -0.05, 0.00, 0.05, 0.10, 0.15, 0.20]
HEDGE_RATIOS = [0.00, 0.25, 0.50, 0.75, 1.00]


def money(value: float) -> str:
    return f"R{value:,.2f}"



def load_transactions(
    input_file: Path,
    fx_rates: dict[str, float],
    forecast_start: pd.Timestamp,
    forecast_end: pd.Timestamp,
    base_currency: str,
) -> pd.DataFrame:
    """Load and validate transactions using the selected company's settings."""

    if not input_file.exists():
        raise FileNotFoundError(
            f"Input transaction file not found: {input_file}"
        )

    df = pd.read_csv(input_file)

    required = {
        "Transaction_ID", "Direction", "Category", "Counterparty", "Currency",
        "Amount_FC", "Due_Date", "Payment_Status",
    }

    missing = required.difference(df.columns)
    if missing:
        raise ValueError(
            f"Missing required column(s): {', '.join(sorted(missing))}"
        )

    df["Direction"] = df["Direction"].astype(str).str.strip().str.title()
    df["Currency"] = df["Currency"].astype(str).str.strip().str.upper()
    df["Payment_Status_Normalised"] = (
        df["Payment_Status"].astype(str).str.strip().str.upper()
    )
    df["Due_Date"] = pd.to_datetime(
        df["Due_Date"], format="%Y-%m-%d", errors="raise"
    )
    df["Amount_FC"] = pd.to_numeric(df["Amount_FC"], errors="raise")

    if (df["Amount_FC"] < 0).any():
        raise ValueError(
            "Negative Amount_FC found. Review source transactions; "
            "direction should carry the sign."
        )

    if not set(df["Direction"].unique()).issubset({"Inflow", "Outflow"}):
        bad = sorted(set(df["Direction"].unique()) - {"Inflow", "Outflow"})
        raise ValueError(f"Unrecognised Direction value(s): {bad}")

    statuses = set(df["Payment_Status_Normalised"].unique())
    unknown = statuses - ELIGIBLE_STATUSES - EXCLUDED_STATUSES
    if unknown:
        raise ValueError(
            f"Unrecognised Payment_Status value(s): {sorted(unknown)}"
        )

    unknown_fx = set(df["Currency"].unique()) - set(fx_rates)
    if unknown_fx:
        raise ValueError(
            f"No configured FX rate for: {sorted(unknown_fx)}. "
            "Check the company configuration."
        )

    df["Week_Start"] = (
        df["Due_Date"]
        - pd.to_timedelta(df["Due_Date"].dt.day_of_week, unit="D")
    )

    # The current reporting and output schema is ZAR-specific.
    df["FX_Rate_ZAR"] = df["Currency"].map(fx_rates)
    df["Amount_ZAR_Base"] = df["Amount_FC"] * df["FX_Rate_ZAR"]

    in_horizon = df["Due_Date"].between(
        forecast_start, forecast_end, inclusive="both"
    )
    eligible = df["Payment_Status_Normalised"].isin(ELIGIBLE_STATUSES)

    df["Included_In_Exposure"] = (
        in_horizon & eligible & (df["Currency"] != base_currency)
    )

    return df


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the Treasury Intelligence System FX risk analysis."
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

    # Original standalone defaults remain available.
    company_id = "legacy_default"
    company_name = "Legacy default configuration"
    industry = "unspecified"
    base_currency = "ZAR"

    input_file = INPUT_FILE
    output_dir = OUTPUT_DIR
    dashboard_dir = DASHBOARD_DIR
    forecast_weeks = FORECAST_WEEKS
    fx_rates = FX_RATES_ZAR
    depreciation_stress = 0.15

    if args.config:
        company_context = load_company_config(args.config)
        config = company_context["config"]

        company = config["company"]
        treasury = config["treasury"]
        fx_config = config["fx"]

        company_id = company["company_id"]
        company_name = company["legal_name"]
        industry = company["industry"]
        base_currency = company["base_currency"]

        # Current output fields and chart formats are denominated in ZAR.
        if base_currency != "ZAR":
            raise ValueError(
                "This FX module currently supports ZAR reporting only. "
                "Other reporting currencies require a separate output-schema upgrade."
            )

        input_file = company_context["transaction_path"]
        output_dir = company_context["processed_dir"]
        dashboard_dir = company_context["dashboard_dir"]

        forecast_weeks = int(treasury["forecast_horizon_weeks"])
        fx_rates = {
            currency: float(rate)
            for currency, rate in fx_config["rates_to_base"].items()
        }
        depreciation_stress = float(
            fx_config["depreciation_stress_pct"]
        )

    forecast_end = (
        forecast_start
        + pd.Timedelta(weeks=forecast_weeks)
        - pd.Timedelta(days=1)
    )

    # Retain the original shock grid and add each company's configured
    # positive and negative depreciation scenario.
    shocks = sorted(
        set(SHOCKS + [-depreciation_stress, depreciation_stress])
    )
    adverse_shock = depreciation_stress

    print("TREASURY INTELLIGENCE SYSTEM - FX EXPOSURE & RISK ANALYSIS")
    print("=" * 72)
    print(f"Company: {company_name}")
    print(f"Company ID: {company_id}")
    print(f"Industry: {industry}")
    print(f"Reporting currency: {base_currency}")
    print(f"Input file: {input_file}")
    print(
        f"Forecast window: {forecast_start.date()} to "
        f"{forecast_end.date()} ({forecast_weeks} weeks)"
    )
    print(
        "Illustrative FX rates (ZAR per FC unit): "
        + ", ".join(
            f"{ccy}={rate:.4f}"
            for ccy, rate in fx_rates.items()
            if ccy != base_currency
        )
    )
    print(f"Configured depreciation stress: {adverse_shock:.1%}")

    df = load_transactions(
        input_file,
        fx_rates,
        forecast_start,
        forecast_end,
        base_currency,
    )

    scope = df[
        df["Due_Date"].between(
            forecast_start, forecast_end, inclusive="both"
        )
    ].copy()

    eligible_scope = scope[
        scope["Payment_Status_Normalised"].isin(ELIGIBLE_STATUSES)
    ].copy()

    fx = eligible_scope[
        eligible_scope["Currency"] != base_currency
    ].copy()

    print("\nTRANSACTION SCOPE")
    print(f"Source records: {len(df)}")
    print(f"Records due inside forecast horizon: {len(scope)}")
    print(f"Eligible unsettled records inside horizon: {len(eligible_scope)}")
    print(f"Foreign-currency records included: {len(fx)}")
    print(
        "Paid records excluded inside horizon: "
        f"{(scope['Payment_Status_Normalised'] == 'PAID').sum()}"
    )

    if fx.empty:
        print("\nNo eligible foreign-currency transactions found in this forecast window.")
        print("No FX exposure files were produced.")
        return 0

    # Natural netting is restricted to the same currency and same week.
    fx["Receivable_FC"] = fx["Amount_FC"].where(
        fx["Direction"] == "Inflow", 0.0
    )
    fx["Payable_FC"] = fx["Amount_FC"].where(
        fx["Direction"] == "Outflow", 0.0
    )

    weekly = (
        fx.groupby(
            ["Week_Start", "Currency", "FX_Rate_ZAR"],
            as_index=False,
        )
        .agg(
            Transaction_Count=("Transaction_ID", "count"),
            Gross_Receivables_FC=("Receivable_FC", "sum"),
            Gross_Payables_FC=("Payable_FC", "sum"),
        )
    )

    weekly["Net_Exposure_FC"] = (
        weekly["Gross_Receivables_FC"]
        - weekly["Gross_Payables_FC"]
    )
    weekly["Gross_Receivables_ZAR"] = (
        weekly["Gross_Receivables_FC"] * weekly["FX_Rate_ZAR"]
    )
    weekly["Gross_Payables_ZAR"] = (
        weekly["Gross_Payables_FC"] * weekly["FX_Rate_ZAR"]
    )
    weekly["Net_Exposure_ZAR"] = (
        weekly["Net_Exposure_FC"] * weekly["FX_Rate_ZAR"]
    )
    weekly["Position_Type"] = weekly["Net_Exposure_FC"].apply(
        lambda x: (
            "Net receivable" if x > 0
            else ("Net payable" if x < 0 else "Matched")
        )
    )
    weekly = weekly.sort_values(["Week_Start", "Currency"])

    # Currency totals preserve gross flows and weekly net exposure.
    currency_rows = []

    for currency, grp in weekly.groupby("Currency"):
        currency_rows.append({
            "Currency": currency,
            "Illustrative_Rate_ZAR": float(grp["FX_Rate_ZAR"].iloc[0]),
            "Weeks_With_Exposure": int(grp["Week_Start"].nunique()),
            "Gross_Receivables_FC": float(grp["Gross_Receivables_FC"].sum()),
            "Gross_Payables_FC": float(grp["Gross_Payables_FC"].sum()),
            "Gross_Receivables_ZAR": float(grp["Gross_Receivables_ZAR"].sum()),
            "Gross_Payables_ZAR": float(grp["Gross_Payables_ZAR"].sum()),
            "Sum_Weekly_Net_Exposure_FC": float(grp["Net_Exposure_FC"].sum()),
            "Sum_Weekly_Net_Exposure_ZAR": float(grp["Net_Exposure_ZAR"].sum()),
        })

    currency_summary = (
        pd.DataFrame(currency_rows).sort_values("Currency")
    )

    # Each currency is shocked independently before ZAR impacts are aggregated.
    currency_net_zar = (
        weekly.groupby("Currency")["Net_Exposure_ZAR"].sum().to_dict()
    )

    shock_rows = []

    for currency, exposure_zar in sorted(currency_net_zar.items()):
        for shock in shocks:
            impact = float(exposure_zar) * shock
            shock_rows.append({
                "Currency": currency,
                "ZAR_Shock": shock,
                "Shock_Label": f"{'+' if shock > 0 else ''}{shock:.0%}",
                "Weekly_Net_Exposure_Sum_ZAR": float(exposure_zar),
                "Change_In_ZAR_Value_ZAR": impact,
                "Interpretation": (
                    "No FX exposure" if exposure_zar == 0
                    else (
                        "No change" if shock == 0
                        else (
                            "Gain on net receivable from ZAR depreciation"
                            if exposure_zar > 0 and shock > 0
                            else (
                                "Loss on net receivable from ZAR appreciation"
                                if exposure_zar > 0 and shock < 0
                                else (
                                    "Higher ZAR cost on net payable from ZAR depreciation"
                                    if exposure_zar < 0 and shock > 0
                                    else "Lower ZAR cost on net payable from ZAR appreciation"
                                )
                            )
                        )
                    )
                ),
            })

    for shock in shocks:
        portfolio_impact = sum(
            float(value) * shock
            for value in currency_net_zar.values()
        )
        shock_rows.append({
            "Currency": "PORTFOLIO_PARALLEL_SHOCK",
            "ZAR_Shock": shock,
            "Shock_Label": f"{'+' if shock > 0 else ''}{shock:.0%}",
            "Weekly_Net_Exposure_Sum_ZAR": None,
            "Change_In_ZAR_Value_ZAR": portfolio_impact,
            "Interpretation": (
                "Sum of currency-specific ZAR impacts; "
                "not a cross-currency net position"
            ),
        })

    sensitivity = pd.DataFrame(shock_rows)

    # Keep the historic 15% field, but add a separate configured-stress result.
    hedge_rows = []

    for currency, exposure_zar in sorted(currency_net_zar.items()):
        for ratio in HEDGE_RATIOS:
            residual_ratio = 1.0 - ratio
            residual_exposure = float(exposure_zar) * residual_ratio

            impact_15pct = residual_exposure * 0.15
            configured_impact = residual_exposure * adverse_shock

            hedge_rows.append({
                "Currency": currency,
                "Hedge_Ratio": ratio,
                "Residual_Open_Ratio": residual_ratio,
                "Residual_Open_Exposure_ZAR": residual_exposure,
                "Configured_Depreciation_Stress": adverse_shock,
                "Pnl_Impact_Under_15pct_ZAR_Depreciation": impact_15pct,
                "Pnl_Impact_Under_Configured_Depreciation_ZAR": configured_impact,
                "Note": (
                    "Illustrative hedge locks the hedged share at the base rate; "
                    "hedge costs and basis risk excluded."
                ),
            })

    for ratio in HEDGE_RATIOS:
        residual_ratio = 1.0 - ratio

        portfolio_impact_15pct = sum(
            float(value) * 0.15 * residual_ratio
            for value in currency_net_zar.values()
        )
        configured_portfolio_impact = sum(
            float(value) * adverse_shock * residual_ratio
            for value in currency_net_zar.values()
        )

        hedge_rows.append({
            "Currency": "PORTFOLIO_PARALLEL_SHOCK",
            "Hedge_Ratio": ratio,
            "Residual_Open_Ratio": residual_ratio,
            "Residual_Open_Exposure_ZAR": None,
            "Configured_Depreciation_Stress": adverse_shock,
            "Pnl_Impact_Under_15pct_ZAR_Depreciation": portfolio_impact_15pct,
            "Pnl_Impact_Under_Configured_Depreciation_ZAR": configured_portfolio_impact,
            "Note": (
                "Aggregate of currency-specific impacts; "
                "not a cross-currency net exposure."
            ),
        })

    hedge_sensitivity = pd.DataFrame(hedge_rows)

    portfolio_shock = sensitivity[
        sensitivity["Currency"] == "PORTFOLIO_PARALLEL_SHOCK"
    ]
    portfolio_hedge = hedge_sensitivity[
        hedge_sensitivity["Currency"] == "PORTFOLIO_PARALLEL_SHOCK"
    ]

    transaction_detail = fx[[
        "Transaction_ID", "Due_Date", "Week_Start", "Direction", "Category",
        "Counterparty", "Currency", "Amount_FC", "FX_Rate_ZAR",
        "Amount_ZAR_Base", "Payment_Status",
    ]].sort_values(["Due_Date", "Currency", "Transaction_ID"])

    output_dir.mkdir(parents=True, exist_ok=True)
    dashboard_dir.mkdir(parents=True, exist_ok=True)

    transaction_detail.to_csv(
        output_dir / "fx_exposure_transaction_detail.csv", index=False
    )
    weekly.to_csv(
        output_dir / "fx_exposure_weekly.csv", index=False
    )
    currency_summary.to_csv(
        output_dir / "fx_exposure_by_currency.csv", index=False
    )
    sensitivity.to_csv(
        output_dir / "fx_sensitivity.csv", index=False
    )
    hedge_sensitivity.to_csv(
        output_dir / "fx_hedge_sensitivity.csv", index=False
    )

    # Plot aggregate ZAR impacts after calculating each currency separately.
    fig, ax = plt.subplots(figsize=(10, 6))
    shocks_pct = [value * 100 for value in shocks]

    total_currency_impacts = [
        sum(
            float(exposure) * shock
            for exposure in currency_net_zar.values()
        )
        for shock in shocks
    ]

    for ratio in (0.0, 0.5, 1.0):
        impacts = [
            impact * (1.0 - ratio)
            for impact in total_currency_impacts
        ]
        ax.plot(
            shocks_pct,
            impacts,
            marker="o",
            linewidth=2,
            label=f"{ratio:.0%} hedged",
        )

    ax.axhline(0, linewidth=0.8)
    ax.axvline(0, linewidth=0.8)
    ax.set_title(
        "FX Sensitivity: Change in ZAR Value of Weekly Net Exposures"
    )
    ax.set_xlabel("ZAR exchange-rate shock (positive = depreciation)")
    ax.set_ylabel("Change in exposure value (ZAR)")
    ax.xaxis.set_major_formatter(lambda x, pos: f"{x:.0f}%")
    ax.grid(True, alpha=0.25)
    ax.legend()
    fig.tight_layout()

    chart_path = dashboard_dir / "fx_risk_sensitivity.png"
    fig.savefig(chart_path, dpi=160)
    plt.close(fig)

    print("\nFX EXPOSURE BY CURRENCY (ILLUSTRATIVE ZAR VALUES)")

    display_cols = [
        "Currency", "Weeks_With_Exposure", "Gross_Receivables_FC",
        "Gross_Payables_FC", "Gross_Receivables_ZAR",
        "Gross_Payables_ZAR", "Sum_Weekly_Net_Exposure_ZAR",
    ]

    print(currency_summary[display_cols].to_string(
        index=False,
        formatters={
            "Gross_Receivables_FC": "{:,.2f}".format,
            "Gross_Payables_FC": "{:,.2f}".format,
            "Gross_Receivables_ZAR": money,
            "Gross_Payables_ZAR": money,
            "Sum_Weekly_Net_Exposure_ZAR": money,
        },
    ))

    print(
        f"\n{adverse_shock:.0%} ZAR DEPRECIATION - "
        "CONFIGURED HEDGE SENSITIVITY BY CURRENCY"
    )

    adverse = hedge_sensitivity[
        hedge_sensitivity["Hedge_Ratio"].isin(HEDGE_RATIOS)
    ].copy()
    adverse = adverse[
        adverse["Currency"] != "PORTFOLIO_PARALLEL_SHOCK"
    ].copy()

    adverse["Residual_Exposure_Formatted"] = (
        adverse["Residual_Open_Exposure_ZAR"].map(money)
    )
    adverse["Value_Change_Formatted"] = (
        adverse["Pnl_Impact_Under_Configured_Depreciation_ZAR"].map(money)
    )

    print(
        adverse[[
            "Currency", "Hedge_Ratio",
            "Residual_Exposure_Formatted", "Value_Change_Formatted",
        ]]
        .rename(columns={
            "Residual_Exposure_Formatted": "Residual_Open_Exposure_ZAR",
            "Value_Change_Formatted": "Configured_Stress_Impact_ZAR",
        })
        .to_string(index=False)
    )

    configured_portfolio = portfolio_shock[
        portfolio_shock["ZAR_Shock"] == adverse_shock
    ].iloc[0]

    print(
        f"\nPORTFOLIO IMPACT UNDER "
        f"{adverse_shock:.0%} ZAR DEPRECIATION"
    )
    print(
        "Aggregate currency-specific ZAR impact, unhedged: "
        f"{money(float(configured_portfolio['Change_In_ZAR_Value_ZAR']))}"
    )

    portfolio_hedge_view = portfolio_hedge.copy()
    portfolio_hedge_view["Impact"] = (
        portfolio_hedge_view[
            "Pnl_Impact_Under_Configured_Depreciation_ZAR"
        ].map(money)
    )

    print(
        portfolio_hedge_view[["Hedge_Ratio", "Impact"]].to_string(index=False)
    )

    print("\nOUTPUT FILES")

    for filename in [
        "fx_exposure_transaction_detail.csv",
        "fx_exposure_weekly.csv",
        "fx_exposure_by_currency.csv",
        "fx_sensitivity.csv",
        "fx_hedge_sensitivity.csv",
    ]:
        print(f"{filename}: {output_dir / filename}")

    print(f"fx_risk_sensitivity.png: {chart_path}")

    print("\nMODELLING LIMITATIONS")
    print("- Synthetic transactions and illustrative spot rates only; no live FX feed.")
    print("- Exposure is bucketed by week; only same-week, same-currency flows are netted.")
    print("- Positive shock means ZAR depreciation; negative shock means appreciation.")
    print("- Hedge ratios are hypothetical; hedge costs, forward points, basis risk and hedge accounting are excluded.")
    print("- The 15% hedge sensitivity column is retained for compatibility; the configured-stress column reflects this company's actual shock.")
    print("- This is exposure sensitivity, not a valuation of actual derivative contracts or a forecast of exchange rates.")

    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # Report actionable error to terminal.
        print(f"\nERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
