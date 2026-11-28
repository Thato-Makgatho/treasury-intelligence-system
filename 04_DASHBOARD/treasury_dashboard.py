from pathlib import Path
import math
import pandas as pd
import plotly.express as px
import streamlit as st


# ============================================================
# TREASURY INTELLIGENCE SYSTEM - READ-ONLY DASHBOARD
# Synthetic demonstration data; illustrative assumptions only.
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPANIES_DIR = PROJECT_ROOT / "03_DATA" / "companies"

COMPANY_LABELS = {
    "demo_retail_za": "Demo Retail Company",
    "demo_manufacturing_za": "Demo Manufacturing Company",
}

st.set_page_config(
    page_title="Treasury Intelligence System",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
        :root {
            --treasury-navy: #102A43;
            --treasury-blue: #163B52;
            --treasury-teal: #0F766E;
            --treasury-muted: #5B7083;
            --treasury-border: #DCE5ED;
            --treasury-background: #F5F8FB;
        }

        .stApp {
            background-color: var(--treasury-background);
        }

        .block-container {
            max-width: 1540px;
            padding-top: 1.2rem;
            padding-bottom: 2.5rem;
        }

        [data-testid="stSidebar"] {
            background: linear-gradient(
                180deg,
                #102A43 0%,
                #163B52 100%
            );
        }

        [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
        [data-testid="stSidebar"] [data-testid="stCaptionContainer"],
        [data-testid="stSidebar"] label,
        [data-testid="stSidebar"] [data-testid="stWidgetLabel"] p {
            color: #EAF2F8;
        }

        [data-testid="stMetric"] {
            background: #FFFFFF;
            border: 1px solid var(--treasury-border);
            border-left: 4px solid var(--treasury-teal);
            padding: 15px 17px;
            border-radius: 12px;
            box-shadow: 0 2px 8px rgba(16, 42, 67, 0.045);
        }

        [data-testid="stMetricLabel"] {
            color: var(--treasury-muted);
            font-size: 0.80rem;
            font-weight: 600;
        }

        [data-testid="stMetricValue"] {
            color: var(--treasury-navy);
            font-weight: 700;
        }

        .hero-panel {
            background: linear-gradient(
                112deg,
                #102A43 0%,
                #163B52 65%,
                #0F5B61 100%
            );
            padding: 1.55rem 1.75rem;
            border-radius: 16px;
            margin: 0.1rem 0 1.1rem 0;
            box-shadow: 0 6px 18px rgba(16, 42, 67, 0.12);
        }

        .hero-kicker {
            color: #83DED0;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.13em;
            text-transform: uppercase;
            margin-bottom: 0.35rem;
        }

        .hero-title {
            color: #FFFFFF;
            font-size: 2.05rem;
            font-weight: 750;
            letter-spacing: -0.035em;
            line-height: 1.2;
            margin-bottom: 0.4rem;
        }

        .hero-subtitle {
            color: #D7E5EF;
            font-size: 0.92rem;
        }

        .stTabs [data-baseweb="tab-list"] {
            gap: 0.4rem;
            border-bottom: 1px solid var(--treasury-border);
        }

        .stTabs [data-baseweb="tab"] {
            padding: 0.65rem 0.95rem;
            border-radius: 9px 9px 0 0;
            font-weight: 600;
        }

        [data-testid="stPlotlyChart"] {
            background: #FFFFFF;
            border: 1px solid var(--treasury-border);
            border-radius: 12px;
            padding: 0.35rem;
        }

        [data-testid="stDataFrame"] {
            border: 1px solid var(--treasury-border);
            border-radius: 10px;
            overflow: hidden;
        }

        .stButton > button {
            border-radius: 8px;
            font-weight: 600;
        }
    </style>
    """,
    unsafe_allow_html=True,
)


# ----------------------------
# Data loading and utilities
# ----------------------------

@st.cache_data(ttl=30, show_spinner=False)
def load_csv(company_id: str, filename: str) -> pd.DataFrame:
    path = (
        COMPANIES_DIR
        / company_id
        / "processed"
        / filename
    )

    if not path.exists():
        return pd.DataFrame()

    return pd.read_csv(path)


def get_kpi(kpis: pd.DataFrame, fragment: str, default=None):
    if kpis.empty or "KPI" not in kpis.columns:
        return default

    matches = kpis[
        kpis["KPI"]
        .astype(str)
        .str.contains(fragment, case=False, regex=False, na=False)
    ]

    if matches.empty:
        return default

    value = pd.to_numeric(matches.iloc[0]["Value"], errors="coerce")

    if pd.isna(value):
        return default

    return float(value)


def money(value) -> str:
    if value is None or pd.isna(value):
        return "Not available"

    return f"R {float(value):,.2f}"


def number(value, decimals=0) -> str:
    if value is None or pd.isna(value):
        return "Not available"

    return f"{float(value):,.{decimals}f}"


def as_numeric(frame: pd.DataFrame, columns: list) -> pd.DataFrame:
    result = frame.copy()

    for column in columns:
        if column in result.columns:
            result[column] = pd.to_numeric(
                result[column],
                errors="coerce",
            )

    return result


def set_week_dates(frame: pd.DataFrame, column="Week_Start"):
    result = frame.copy()

    if column in result.columns:
        result[column] = pd.to_datetime(
            result[column],
            errors="coerce",
        )

    return result


def show_table(frame: pd.DataFrame, height=320):
    if frame.empty:
        st.info("No records are available in this report.")
    else:
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            height=height,
        )


def metric_row(items):
    columns = st.columns(len(items))

    for column, (label, value, help_text) in zip(columns, items):
        column.metric(
            label=label,
            value=value,
            help=help_text,
        )


def company_folders():
    if not COMPANIES_DIR.exists():
        return []

    return sorted(
        folder.name
        for folder in COMPANIES_DIR.iterdir()
        if folder.is_dir()
        and (
            folder / "processed" / "integrated_treasury_kpis.csv"
        ).exists()
    )


# ----------------------------
# Company selection
# ----------------------------

companies = company_folders()

if not companies:
    st.error(
        "No company output folders were found. "
        "Run the integrated treasury model first."
    )
    st.stop()

st.sidebar.title("Treasury Intelligence")
st.sidebar.caption("Company-level analytics prototype")

selected_company = st.sidebar.selectbox(
    "Select company",
    options=companies,
    format_func=lambda company_id: COMPANY_LABELS.get(
        company_id,
        company_id,
    ),
)

st.sidebar.divider()
st.sidebar.markdown("**Model information**")
st.sidebar.caption("Reporting currency: ZAR")
st.sidebar.caption("Forecast horizon: 13 weeks")
st.sidebar.caption("Data source: synthetic transactions")
st.sidebar.caption("Mode: read-only dashboard")

if st.sidebar.button("Refresh dashboard data", width="stretch"):
    st.cache_data.clear()
    st.rerun()


# ----------------------------
# Load company reports
# ----------------------------

REPORT_FILES = [
    "integrated_treasury_kpis.csv",
    "cash_forecast_detail.csv",
    "cash_forecast_summary.csv",
    "fx_exposure_by_currency.csv",
    "fx_hedge_sensitivity.csv",
    "revolving_credit_facility_detail.csv",
    "payment_monitoring_detail.csv",
    "payment_exceptions.csv",
    "collections_monitoring.csv",
    "fx_liquidity_bridge.csv",
    "model_reconciliation.csv",
    "transaction_validation_report.csv",
    "cash_forecast_run_audit.csv",
]

reports = {
    filename: load_csv(selected_company, filename)
    for filename in REPORT_FILES
}

kpis = reports["integrated_treasury_kpis.csv"]
cash_detail = reports["cash_forecast_detail.csv"]
cash_summary = reports["cash_forecast_summary.csv"]
fx_exposure = reports["fx_exposure_by_currency.csv"]
hedge_sensitivity = reports["fx_hedge_sensitivity.csv"]
rcf_detail = reports["revolving_credit_facility_detail.csv"]
payment_detail = reports["payment_monitoring_detail.csv"]
payment_exceptions = reports["payment_exceptions.csv"]
collections = reports["collections_monitoring.csv"]
fx_bridge = reports["fx_liquidity_bridge.csv"]
reconciliation = reports["model_reconciliation.csv"]
validation = reports["transaction_validation_report.csv"]

if kpis.empty or cash_detail.empty:
    st.error(
        "Essential dashboard reports are missing. "
        "Run the integrated treasury system for this company."
    )
    st.stop()


# ----------------------------
# Prepare numeric fields
# ----------------------------

cash_detail = as_numeric(
    cash_detail,
    [
        "Closing_Cash_ZAR",
        "Opening_Cash_ZAR",
        "Inflows_ZAR",
        "Outflows_ZAR",
        "Minimum_Liquidity_ZAR",
        "Liquidity_Shortfall_ZAR",
    ],
)
cash_detail = set_week_dates(cash_detail)

cash_summary = as_numeric(
    cash_summary,
    [
        "Week_13_Closing_Cash_ZAR",
        "Lowest_Closing_Cash_ZAR",
        "Weeks_Below_Minimum",
        "Maximum_Liquidity_Shortfall_ZAR",
        "Total_Inflows_ZAR",
        "Total_Outflows_ZAR",
    ],
)

fx_exposure = as_numeric(
    fx_exposure,
    [
        "Gross_Receivables_ZAR",
        "Gross_Payables_ZAR",
        "Sum_Weekly_Net_Exposure_ZAR",
        "Illustrative_Rate_ZAR",
    ],
)

hedge_sensitivity = as_numeric(
    hedge_sensitivity,
    [
        "Hedge_Ratio",
        "Configured_Depreciation_Stress",
        "Pnl_Impact_Under_Configured_Depreciation_ZAR",
    ],
)

rcf_detail = as_numeric(
    rcf_detail,
    [
        "Closing_Cash_ZAR",
        "Minimum_Liquidity_ZAR",
        "Closing_Facility_Balance_ZAR",
        "Available_Facility_ZAR",
        "Facility_Draw_ZAR",
        "Facility_Repayment_ZAR",
        "Interest_Expense_ZAR",
        "Unfunded_Liquidity_Shortfall_ZAR",
    ],
)
rcf_detail = set_week_dates(rcf_detail)

fx_bridge = as_numeric(
    fx_bridge,
    [
        "Base_Closing_Cash_ZAR",
        "Cumulative_Net_FX_Cost_ZAR",
        "FX_Adjusted_Closing_Cash_ZAR",
        "Liquidity_Shortfall_ZAR",
    ],
)
fx_bridge = set_week_dates(fx_bridge)

payment_detail = as_numeric(
    payment_detail,
    ["Amount_ZAR", "Days_To_Due"],
)
payment_exceptions = as_numeric(
    payment_exceptions,
    ["Amount_ZAR", "Days_To_Due"],
)
collections = as_numeric(
    collections,
    ["Amount_ZAR", "Days_To_Due"],
)


# ----------------------------
# Main dashboard heading
# ----------------------------

company_name = COMPANY_LABELS.get(
    selected_company,
    selected_company,
)

minimum_liquidity = None

if (
    "Minimum_Liquidity_ZAR" in cash_detail.columns
    and cash_detail["Minimum_Liquidity_ZAR"].notna().any()
):
    minimum_liquidity = float(
        cash_detail["Minimum_Liquidity_ZAR"].dropna().iloc[0]
    )

base_week13 = get_kpi(kpis, "Base Week 13 Closing Cash")
downside_week13 = get_kpi(kpis, "Downside Week 13 Closing Cash")
upside_week13 = get_kpi(kpis, "Upside Week 13 Closing Cash")
fx_impact = get_kpi(kpis, "Net FX Cash Impact")
rcf_peak = get_kpi(kpis, "RCF Peak Facility Balance")
payment_exception_count = get_kpi(kpis, "Payment Exception Count")

as_of_date = None

if (
    not payment_detail.empty
    and "As_Of_Date" in payment_detail.columns
):
    dates = payment_detail["As_Of_Date"].dropna()

    if not dates.empty:
        as_of_date = str(dates.iloc[0])

st.markdown(
    f"""
    <div class="hero-panel">
        <div class="hero-kicker">Treasury analytics | 13-week forward view</div>
        <div class="hero-title">Treasury Intelligence System</div>
        <div class="hero-subtitle">
            {company_name} &nbsp; | &nbsp;
            Company ID: {selected_company} &nbsp; | &nbsp;
            Reporting currency: ZAR
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

st.info(
    "Synthetic demonstration only. Retail and Manufacturing have separate "
    "synthetic transaction datasets, company configurations and processed outputs. "
    "Figures use illustrative assumptions and are not live financial data. "
    "This read-only dashboard is not connected to bank accounts or payment rails."
)

if as_of_date:
    st.caption(f"Payment monitoring as-of date: {as_of_date}")
else:
    st.caption("Payment monitoring date: Not available")

st.caption(
    "All monetary values are in South African rand (ZAR), unless indicated otherwise."
)


# ----------------------------
# Top-level indicators
# ----------------------------

metric_row(
    [
        (
            "Base forecast — Week 13",
            money(base_week13),
            "Base-scenario forecast closing cash in week 13.",
        ),
        (
            "Downside forecast — Week 13",
            money(downside_week13),
            "Downside-scenario forecast closing cash in week 13.",
        ),
        (
            "Configured FX stress impact",
            money(fx_impact),
            "Net FX cash impact under the configured depreciation stress.",
        ),
    ]
)

metric_row(
    [
        (
            "RCF peak balance",
            money(rcf_peak),
            "Peak revolving credit facility balance in the downside simulation.",
        ),
        (
            "Payment exceptions",
            number(payment_exception_count),
            "Number of unsettled payments with one or more exception flags.",
        ),
    ]
)

st.divider()


# ----------------------------
# Dashboard tabs
# ----------------------------

overview_tab, cash_tab, fx_tab, rcf_tab, payments_tab, controls_tab = st.tabs(
    [
        "Overview",
        "Cash & Liquidity",
        "FX Risk",
        "Credit Facility",
        "Payments & Collections",
        "Controls & Data",
    ]
)


# ============================================================
# TAB 1 - OVERVIEW
# ============================================================

with overview_tab:
    st.subheader("Treasury overview")

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("**13-week cash forecast**")

        if (
            {"Scenario", "Week_Start", "Closing_Cash_ZAR"}
            .issubset(cash_detail.columns)
        ):
            chart_data = cash_detail.dropna(
                subset=["Week_Start", "Closing_Cash_ZAR"]
            )

            fig = px.line(
                chart_data,
                x="Week_Start",
                y="Closing_Cash_ZAR",
                color="Scenario",
                markers=True,
                labels={
                    "Week_Start": "Week commencing",
                    "Closing_Cash_ZAR": "Closing cash (ZAR)",
                    "Scenario": "Scenario",
                },
            )

            if minimum_liquidity is not None:
                fig.add_hline(
                    y=minimum_liquidity,
                    line_dash="dash",
                    annotation_text="Minimum liquidity",
                )

            fig.update_layout(
                hovermode="x unified",
                legend_title_text="",
            )
            st.plotly_chart(
                fig,
                width="stretch",
                config={"displayModeBar": False},
            )
        else:
            st.info("Cash forecast chart fields are unavailable.")

    with col2:
        st.markdown("**Integrated control status**")

        if not reconciliation.empty and "Status" in reconciliation.columns:
            total_checks = len(reconciliation)
            passed_checks = int(
                reconciliation["Status"]
                .astype(str)
                .str.upper()
                .eq("PASS")
                .sum()
            )
            failed_checks = total_checks - passed_checks

            metric_row(
                [
                    (
                        "Controls passed",
                        f"{passed_checks}/{total_checks}",
                        "Integrated cross-module reconciliation controls.",
                    ),
                    (
                        "Controls failed",
                        str(failed_checks),
                        "Any non-passing reconciliation controls.",
                    ),
                ]
            )

            if failed_checks == 0 and total_checks > 0:
                st.success("All integrated reconciliation controls passed.")
            else:
                st.error(
                    "One or more reconciliation controls require investigation."
                )
        else:
            st.warning("Reconciliation report is unavailable.")

        st.markdown("**Scenario summary**")
        show_table(cash_summary, height=220)

    st.markdown("**Liquidity and FX-adjusted cash position**")

    if (
        not fx_bridge.empty
        and {
            "Week_Start",
            "Base_Closing_Cash_ZAR",
            "FX_Adjusted_Closing_Cash_ZAR",
        }.issubset(fx_bridge.columns)
    ):
        bridge_plot = fx_bridge.melt(
            id_vars=["Week_Start"],
            value_vars=[
                "Base_Closing_Cash_ZAR",
                "FX_Adjusted_Closing_Cash_ZAR",
            ],
            var_name="Cash measure",
            value_name="Cash balance (ZAR)",
        )

        bridge_plot["Cash measure"] = bridge_plot["Cash measure"].replace(
            {
                "Base_Closing_Cash_ZAR": "Base closing cash",
                "FX_Adjusted_Closing_Cash_ZAR": "FX-adjusted closing cash",
            }
        )

        fig = px.line(
            bridge_plot,
            x="Week_Start",
            y="Cash balance (ZAR)",
            color="Cash measure",
            markers=True,
        )

        if minimum_liquidity is not None:
            fig.add_hline(
                y=minimum_liquidity,
                line_dash="dash",
                annotation_text="Minimum liquidity",
            )

        fig.update_layout(
            hovermode="x unified",
            legend_title_text="",
        )
        st.plotly_chart(
            fig,
            width="stretch",
            config={"displayModeBar": False},
        )
    else:
        st.info("FX/liquidity bridge is unavailable.")


# ============================================================
# TAB 2 - CASH AND LIQUIDITY
# ============================================================

with cash_tab:
    st.subheader("13-week cash-flow forecast")
    st.caption(
        "The forecast compares Base, Downside and Upside scenarios. "
        "The configured minimum liquidity threshold is shown as a reference line."
    )

    if (
        {"Scenario", "Week_Start", "Closing_Cash_ZAR"}
        .issubset(cash_detail.columns)
    ):
        fig = px.line(
            cash_detail.dropna(
                subset=["Week_Start", "Closing_Cash_ZAR"]
            ),
            x="Week_Start",
            y="Closing_Cash_ZAR",
            color="Scenario",
            markers=True,
            labels={
                "Week_Start": "Week commencing",
                "Closing_Cash_ZAR": "Closing cash (ZAR)",
            },
        )

        if minimum_liquidity is not None:
            fig.add_hline(
                y=minimum_liquidity,
                line_dash="dash",
                annotation_text=f"Minimum: {money(minimum_liquidity)}",
            )

        fig.update_layout(
            hovermode="x unified",
            legend_title_text="",
        )
        st.plotly_chart(
            fig,
            width="stretch",
            config={"displayModeBar": False},
        )

    if not cash_summary.empty:
        st.markdown("**Scenario results**")
        show_table(cash_summary, height=220)

    if not fx_bridge.empty:
        st.markdown("**FX-adjusted liquidity bridge**")
        show_table(fx_bridge, height=300)

    if minimum_liquidity is not None:
        st.caption(
            f"Configured minimum liquidity threshold: {money(minimum_liquidity)}"
        )


# ============================================================
# TAB 3 - FOREIGN EXCHANGE RISK
# ============================================================

with fx_tab:
    st.subheader("Foreign-currency exposure")
    st.caption(
        "FX rates and depreciation shocks are illustrative configuration inputs, "
        "not live market prices or exchange-rate forecasts."
    )

    if not fx_exposure.empty:
        exposure_columns = [
            column
            for column in [
                "Currency",
                "Illustrative_Rate_ZAR",
                "Gross_Receivables_ZAR",
                "Gross_Payables_ZAR",
                "Sum_Weekly_Net_Exposure_ZAR",
                "Weeks_With_Exposure",
            ]
            if column in fx_exposure.columns
        ]

        show_table(fx_exposure[exposure_columns], height=180)

        if {
            "Currency",
            "Gross_Payables_ZAR",
            "Gross_Receivables_ZAR",
        }.issubset(fx_exposure.columns):
            fig = px.bar(
                fx_exposure,
                x="Currency",
                y=[
                    "Gross_Payables_ZAR",
                    "Gross_Receivables_ZAR",
                ],
                barmode="group",
                labels={
                    "value": "Exposure (ZAR)",
                    "variable": "Exposure type",
                },
            )
            st.plotly_chart(
                fig,
                width="stretch",
                config={"displayModeBar": False},
            )
    else:
        st.info("FX exposure report is unavailable.")

    st.markdown("**Hypothetical hedge sensitivity**")

    if (
        not hedge_sensitivity.empty
        and {
            "Currency",
            "Hedge_Ratio",
            "Pnl_Impact_Under_Configured_Depreciation_ZAR",
        }.issubset(hedge_sensitivity.columns)
    ):
        hedge_plot = hedge_sensitivity.copy()
        hedge_plot["Stress_Loss_Magnitude_ZAR"] = (
            hedge_plot[
                "Pnl_Impact_Under_Configured_Depreciation_ZAR"
            ].abs()
        )
        hedge_plot["Hedge_Percentage"] = (
            hedge_plot["Hedge_Ratio"] * 100
        )

        stress_percentage = None

        if (
            "Configured_Depreciation_Stress" in hedge_plot.columns
            and hedge_plot["Configured_Depreciation_Stress"].notna().any()
        ):
            stress_percentage = (
                float(
                    hedge_plot[
                        "Configured_Depreciation_Stress"
                    ].dropna().iloc[0]
                )
                * 100
            )

        title = "Remaining FX stress-loss magnitude by hedge ratio"

        if stress_percentage is not None:
            title += f" ({stress_percentage:.0f}% ZAR depreciation)"

        fig = px.line(
            hedge_plot,
            x="Hedge_Percentage",
            y="Stress_Loss_Magnitude_ZAR",
            color="Currency",
            markers=True,
            title=title,
            labels={
                "Hedge_Percentage": "Hypothetical hedge ratio (%)",
                "Stress_Loss_Magnitude_ZAR": "Stress-loss magnitude (ZAR)",
            },
        )
        fig.update_layout(legend_title_text="")
        st.plotly_chart(
            fig,
            width="stretch",
            config={"displayModeBar": False},
        )

        show_table(hedge_sensitivity, height=260)
    else:
        st.info("Hedge sensitivity report is unavailable.")

    st.warning(
        "Hedge ratios are scenario assumptions only. The model does not "
        "price actual derivative contracts or include hedge costs, "
        "forward points, basis risk or hedge-accounting treatment."
    )


# ============================================================
# TAB 4 - REVOLVING CREDIT FACILITY
# ============================================================

with rcf_tab:
    st.subheader("Revolving credit facility simulation")

    if not rcf_detail.empty:
        peak_balance = (
            rcf_detail["Closing_Facility_Balance_ZAR"].max()
            if "Closing_Facility_Balance_ZAR" in rcf_detail.columns
            else None
        )
        total_draws = (
            rcf_detail["Facility_Draw_ZAR"].sum()
            if "Facility_Draw_ZAR" in rcf_detail.columns
            else None
        )
        total_repayments = (
            rcf_detail["Facility_Repayment_ZAR"].sum()
            if "Facility_Repayment_ZAR" in rcf_detail.columns
            else None
        )
        total_interest = (
            rcf_detail["Interest_Expense_ZAR"].sum()
            if "Interest_Expense_ZAR" in rcf_detail.columns
            else None
        )
        ending_available = (
            rcf_detail["Available_Facility_ZAR"].iloc[-1]
            if "Available_Facility_ZAR" in rcf_detail.columns
            else None
        )
        maximum_unfunded = (
            rcf_detail["Unfunded_Liquidity_Shortfall_ZAR"].max()
            if "Unfunded_Liquidity_Shortfall_ZAR" in rcf_detail.columns
            else None
        )

        metric_row(
            [
                ("Peak drawn balance", money(peak_balance), "Maximum outstanding facility balance."),
                ("Total drawings", money(total_draws), "Total simulated facility drawings over the forecast."),
                ("Total repayments", money(total_repayments), "Total simulated facility repayments over the forecast."),
                ("Interest expense", money(total_interest), "Illustrative interest expense over the forecast."),
            ]
        )

        metric_row(
            [
                ("Ending available facility", money(ending_available), "Unused facility limit at the end of the forecast."),
                ("Maximum unfunded shortfall", money(maximum_unfunded), "Any liquidity shortfall not funded by the simulated facility."),
            ]
        )

        if {
            "Week_Start",
            "Closing_Cash_ZAR",
        }.issubset(rcf_detail.columns):
            fig = px.line(
                rcf_detail,
                x="Week_Start",
                y="Closing_Cash_ZAR",
                markers=True,
                title="Closing cash after facility financing",
                labels={
                    "Week_Start": "Week commencing",
                    "Closing_Cash_ZAR": "Closing cash (ZAR)",
                },
            )

            if minimum_liquidity is not None:
                fig.add_hline(
                    y=minimum_liquidity,
                    line_dash="dash",
                    annotation_text="Minimum liquidity",
                )

            st.plotly_chart(
                fig,
                width="stretch",
                config={"displayModeBar": False},
            )

        if {
            "Week_Start",
            "Closing_Facility_Balance_ZAR",
            "Available_Facility_ZAR",
        }.issubset(rcf_detail.columns):
            facility_plot = rcf_detail.melt(
                id_vars=["Week_Start"],
                value_vars=[
                    "Closing_Facility_Balance_ZAR",
                    "Available_Facility_ZAR",
                ],
                var_name="Facility measure",
                value_name="Facility value (ZAR)",
            )

            facility_plot["Facility measure"] = (
                facility_plot["Facility measure"].replace(
                    {
                        "Closing_Facility_Balance_ZAR": "Drawn balance",
                        "Available_Facility_ZAR": "Available facility",
                    }
                )
            )

            fig = px.line(
                facility_plot,
                x="Week_Start",
                y="Facility value (ZAR)",
                color="Facility measure",
                markers=True,
            )
            fig.update_layout(legend_title_text="")
            st.plotly_chart(
                fig,
                width="stretch",
                config={"displayModeBar": False},
            )

        st.markdown("**Weekly facility schedule**")
        show_table(rcf_detail, height=320)

    else:
        st.warning("The revolving credit facility detail report is missing.")

    st.caption(
        "The facility simulation uses illustrative terms and weekly interest "
        "on opening drawn balances. It does not model every bank fee, covenant "
        "or facility agreement condition."
    )


# ============================================================
# TAB 5 - PAYMENTS AND COLLECTIONS
# ============================================================

with payments_tab:
    st.subheader("Payment monitoring")

    outstanding_value = get_kpi(kpis, "Outstanding Payment Value")
    approval_value = get_kpi(kpis, "Pending Approval Value")

    metric_row(
        [
            (
                "Outstanding payment value",
                money(outstanding_value),
                "Total unsettled payment obligations.",
            ),
            (
                "Awaiting approval",
                money(approval_value),
                "Unsettled payment value awaiting authorisation.",
            ),
            (
                "Flagged payments",
                number(payment_exception_count),
                "Unsettled payments with one or more exception flags.",
            ),
        ]
    )

    if not payment_detail.empty:
        st.markdown("**Outstanding payment records**")

        if {
            "Due_Status",
            "Amount_ZAR",
        }.issubset(payment_detail.columns):
            due_summary = (
                payment_detail.groupby("Due_Status", dropna=False)
                .agg(
                    Payment_Count=("Transaction_ID", "count")
                    if "Transaction_ID" in payment_detail.columns
                    else ("Amount_ZAR", "count"),
                    Amount_ZAR=("Amount_ZAR", "sum"),
                )
                .reset_index()
            )

            fig = px.bar(
                due_summary,
                x="Due_Status",
                y="Amount_ZAR",
                text_auto=".2s",
                title="Unsettled payment value by due status",
                labels={
                    "Due_Status": "Due status",
                    "Amount_ZAR": "Payment value (ZAR)",
                },
            )
            st.plotly_chart(
                fig,
                width="stretch",
                config={"displayModeBar": False},
            )

        st.markdown("**Priority payment exceptions**")

        if not payment_exceptions.empty:
            exception_columns = [
                column
                for column in [
                    "Transaction_ID",
                    "Due_Date",
                    "Counterparty",
                    "Currency",
                    "Amount_ZAR",
                    "Payment_Status",
                    "Exception_Severity",
                    "Exception_Flags",
                    "Recommended_Action",
                ]
                if column in payment_exceptions.columns
            ]

            display_exceptions = payment_exceptions[exception_columns].copy()

            if "Amount_ZAR" in display_exceptions.columns:
                display_exceptions = display_exceptions.sort_values(
                    "Amount_ZAR",
                    ascending=False,
                )

            show_table(display_exceptions, height=360)
        else:
            st.success("No payment exceptions are recorded.")

        with st.expander("View full payment monitoring detail"):
            show_table(payment_detail, height=420)

    else:
        st.info("Payment monitoring detail is unavailable.")

    st.divider()
    st.subheader("Collections monitoring")

    if not collections.empty:
        collection_total = (
            collections["Amount_ZAR"].sum()
            if "Amount_ZAR" in collections.columns
            else None
        )
        collection_count = len(collections)

        metric_row(
            [
                (
                    "Monitored collection value",
                    money(collection_total),
                    "Total value in the collections monitoring file.",
                ),
                (
                    "Collection records",
                    number(collection_count),
                    "Number of collection records monitored separately from payments.",
                ),
            ]
        )

        if {
            "Due_Status",
            "Amount_ZAR",
        }.issubset(collections.columns):
            collection_summary = (
                collections.groupby("Due_Status", dropna=False)
                .agg(
                    Collection_Count=("Amount_ZAR", "count"),
                    Amount_ZAR=("Amount_ZAR", "sum"),
                )
                .reset_index()
            )

            fig = px.bar(
                collection_summary,
                x="Due_Status",
                y="Amount_ZAR",
                title="Expected collections by due status",
                labels={
                    "Due_Status": "Due status",
                    "Amount_ZAR": "Collection value (ZAR)",
                },
            )
            st.plotly_chart(
                fig,
                width="stretch",
                config={"displayModeBar": False},
            )

        with st.expander("View collections detail"):
            show_table(collections, height=360)

    else:
        st.info("Collections monitoring report is unavailable.")

    st.warning(
        "Payment monitoring identifies exceptions for review. "
        "It does not approve, release or initiate payments."
    )


# ============================================================
# TAB 6 - CONTROLS AND DATA
# ============================================================

with controls_tab:
    st.subheader("Integrated reconciliation")

    if not reconciliation.empty and "Status" in reconciliation.columns:
        status = reconciliation["Status"].astype(str).str.upper()
        total_checks = len(reconciliation)
        passed_checks = int(status.eq("PASS").sum())
        failed_checks = total_checks - passed_checks

        metric_row(
            [
                ("Total controls", str(total_checks), "Number of integrated reconciliation checks."),
                ("Passed", str(passed_checks), "Controls with PASS status."),
                ("Not passed", str(failed_checks), "Controls requiring investigation."),
            ]
        )

        if failed_checks == 0 and total_checks > 0:
            st.success("All integrated reconciliation controls passed.")
        else:
            st.error("Review the reconciliation report below.")

        show_table(reconciliation, height=520)

    else:
        st.warning("Reconciliation report is missing or incomplete.")

    st.divider()
    st.subheader("Transaction validation")

    if not validation.empty:
        show_table(validation, height=280)
    else:
        st.info("Transaction validation report is unavailable.")

    st.divider()
    st.subheader("Output file availability")

    file_status = []

    for filename in REPORT_FILES:
        path = (
            COMPANIES_DIR
            / selected_company
            / "processed"
            / filename
        )

        if path.exists():
            file_status.append(
                {
                    "Report": filename,
                    "Available": "Yes",
                    "Size (KB)": round(path.stat().st_size / 1024, 2),
                    "Last modified": pd.Timestamp(
                        path.stat().st_mtime,
                        unit="s",
                    ).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        else:
            file_status.append(
                {
                    "Report": filename,
                    "Available": "No",
                    "Size (KB)": None,
                    "Last modified": "Not available",
                }
            )

    show_table(pd.DataFrame(file_status), height=420)


# ----------------------------
# Footer
# ----------------------------

st.divider()
st.caption(
    "Treasury Intelligence System | Independent financial modelling "
    "and analytics prototype | Synthetic data only | ZAR reporting"
)
