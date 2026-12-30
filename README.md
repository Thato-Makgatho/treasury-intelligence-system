# Treasury Intelligence System

A Python-based treasury analytics prototype with a read-only Streamlit dashboard. It demonstrates how a finance team could bring short-term cash forecasting, foreign-exchange (FX) exposure analysis, payment monitoring, and revolving-credit-facility (RCF) scenarios into one workflow.

## Live demonstration

[Open the Treasury Intelligence dashboard](https://treasuryintelligence.streamlit.app/)

> **Demonstration only:** The two example companies, transaction records, exchange rates, balances, facility terms, and scenario assumptions are fictional and synthetic. This project is not connected to a bank, payment rail, live market feed, or production treasury-management system. It does not initiate or approve payments, execute hedges, or provide professional financial advice.

## What it demonstrates

- **13-week cash forecasting:** weekly cash projections and base, downside, and upside scenarios.
- **FX exposure and sensitivity:** currency-level exposure summaries, exchange-rate shock analysis, and illustrative hedge-ratio sensitivity.
- **Payment monitoring:** due-date views, payment status monitoring, and exception reporting.
- **Liquidity and RCF analysis:** minimum-liquidity monitoring and illustrative revolving-credit-facility utilisation scenarios.
- **Multi-company configuration:** separate JSON configurations and synthetic input datasets for a demonstration retail company and a demonstration manufacturing company.
- **Interactive dashboard:** a read-only Streamlit interface that presents the generated company-level outputs.
- **Excel model:** a supplementary reviewed workbook snapshot is included in `01_EXCEL_MODEL/`.

## Repository structure

```text
01_EXCEL_MODEL/     Reviewed Excel model snapshot
02_PYTHON/          Forecasting, FX, payment, RCF, validation, and orchestration modules
03_DATA/            Synthetic company inputs and generated company-level CSV outputs
04_DASHBOARD/       Streamlit dashboard
config/             Company configurations and transaction mapping template
requirements.txt    Pinned Python dependencies
```

## Technology

Python 3.12, pandas, NumPy, Matplotlib, openpyxl, Streamlit, and Plotly. The integrated workflow also includes a PowerShell FX-liquidity bridge.

## Run locally (Windows PowerShell)

Run these commands from the repository root. Python 3.12 and Git should be installed.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The following example uses the demonstration forecast start date of Monday, 30 November 2026, and an as-of date of 28 November 2026. Change these dates when running the model for a different period; the forecast start must be a Monday.

```powershell
.\.venv\Scripts\python.exe 02_PYTHON\run_treasury_system.py --config config\companies\demo_retail_za.json --as-of-date 2026-11-28 --forecast-start 2026-11-30
.\.venv\Scripts\python.exe 02_PYTHON\run_treasury_system.py --config config\companies\demo_manufacturing_za.json --as-of-date 2026-11-28 --forecast-start 2026-11-30
```

Launch the dashboard:

```powershell
.\.venv\Scripts\python.exe -m streamlit run 04_DASHBOARD\treasury_dashboard.py
```

The dashboard reads the generated CSV outputs under `03_DATA/companies/`. The sample outputs are included so the dashboard can be explored immediately after installing the dependencies; rerun the model commands to regenerate them.

## Validation notes

The development checks recorded for this prototype include integrated regression runs for both demonstration company configurations, dashboard compile/AppTest checks, and six FX sensitivity interpretation checks covering positive, negative, and zero exposure/shock cases. The latest recorded FX interpretation regression completed for both company configurations.

**Validation limitation:** the eligible FX exposure universe has not yet been independently reconstructed from raw transactions as a separate cross-check. FX outputs should therefore be treated as prototype calculations against synthetic inputs, not as independently certified treasury results.

This public repository snapshot does not currently include a dedicated standalone `tests/` directory or a GitHub Actions test-CI workflow. The recorded development checks above should not be interpreted as a continuously verified CI test suite. Adding repeatable automated tests and a CI workflow is a planned quality improvement.

## Scope and limitations

- All company and transaction data is synthetic; no real customer, supplier, employee, bank-account, or payment data is intended to be present.
- FX conversion rates and stress assumptions are configured illustrative inputs, not live or historical market quotations.
- The dashboard is read-only; generated outputs are not equivalent to a production treasury control environment.
- Import, staging, rollback, and QA work files are intentionally excluded from this public-facing project snapshot.

## Current status

Portfolio prototype under active development. Planned improvements include the independent raw-transaction FX exposure cross-check, repeatable automated tests, deployment validation, and further documentation of model assumptions and controls.
