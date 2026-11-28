"""Load and validate company-specific treasury configuration."""

import argparse
import json
import math
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{2,49}$")
CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


def require_object(parent, key, section):
    value = parent.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{section}.{key} must be a JSON object.")
    return value


def require_number(value, name, minimum=0.0):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < minimum
    ):
        raise ValueError(f"{name} must be a finite number >= {minimum}.")
    return float(value)


def load_company_config(config_path):
    path = Path(config_path)

    if not path.is_absolute():
        path = PROJECT_ROOT / path

    path = path.resolve()

    if not path.is_file():
        raise FileNotFoundError(f"Configuration not found: {path}")

    with path.open("r", encoding="utf-8-sig") as file:
        config = json.load(file)

    if config.get("schema_version") != "1.0":
        raise ValueError("Unsupported configuration schema version.")

    company = require_object(config, "company", "root")
    treasury = require_object(config, "treasury", "root")
    fx = require_object(config, "fx", "root")
    facility = require_object(config, "credit_facility", "root")
    data = require_object(config, "data", "root")

    company_id = company.get("company_id")

    if not isinstance(company_id, str) or not ID_PATTERN.fullmatch(company_id):
        raise ValueError("Invalid company_id.")

    for field in ("legal_name", "industry", "timezone"):
        if not isinstance(company.get(field), str) or not company[field].strip():
            raise ValueError(f"company.{field} is required.")

    base_currency = company.get("base_currency")

    if not isinstance(base_currency, str) or not CURRENCY_PATTERN.fullmatch(base_currency):
        raise ValueError("Invalid base currency.")

    horizon = treasury.get("forecast_horizon_weeks")

    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 52:
        raise ValueError("Forecast horizon must be an integer from 1 to 52.")

    require_number(treasury.get("opening_cash"), "opening_cash")
    require_number(treasury.get("minimum_liquidity"), "minimum_liquidity")

    rates = fx.get("rates_to_base")

    if not isinstance(rates, dict) or not rates:
        raise ValueError("FX rates must be a non-empty object.")

    for currency, rate in rates.items():
        if not isinstance(currency, str) or not CURRENCY_PATTERN.fullmatch(currency):
            raise ValueError(f"Invalid currency code: {currency}")

        if require_number(rate, f"FX rate for {currency}") <= 0:
            raise ValueError(f"FX rate for {currency} must be greater than zero.")

    if base_currency not in rates or float(rates[base_currency]) != 1.0:
        raise ValueError("Base currency must have an FX rate of 1.0.")

    require_number(fx.get("depreciation_stress_pct"), "depreciation_stress_pct")

    if not isinstance(facility.get("enabled"), bool):
        raise ValueError("credit_facility.enabled must be a boolean.")

    require_number(facility.get("facility_limit"), "facility_limit")

    interest = require_number(
        facility.get("annual_interest_rate"),
        "annual_interest_rate"
    )

    if interest > 1:
        raise ValueError("Interest rate must be expressed as a decimal from 0 to 1.")

    if data.get("input_format") != "csv":
        raise ValueError("Currently supported input format: csv.")

    transaction_file = data.get("transactions_file")

    if not isinstance(transaction_file, str) or not transaction_file.strip():
        raise ValueError("transactions_file is required.")

    transaction_path = (PROJECT_ROOT / transaction_file).resolve()

    try:
        transaction_path.relative_to(PROJECT_ROOT)
    except ValueError:
        raise ValueError("Transaction file must be inside the project directory.")

    if not transaction_path.is_file():
        raise FileNotFoundError(f"Transaction file not found: {transaction_path}")

    return {
        "config": config,
        "transaction_path": transaction_path,
        "processed_dir": PROJECT_ROOT / "03_DATA" / "companies" / company_id / "processed",
        "dashboard_dir": PROJECT_ROOT / "04_DASHBOARD" / "companies" / company_id
    }


def main():
    parser = argparse.ArgumentParser(
        description="Validate a company treasury configuration."
    )

    parser.add_argument("--config", required=True)
    parser.add_argument("--create-directories", action="store_true")
    args = parser.parse_args()

    try:
        result = load_company_config(args.config)
        config = result["config"]

        if args.create_directories:
            result["processed_dir"].mkdir(parents=True, exist_ok=True)
            result["dashboard_dir"].mkdir(parents=True, exist_ok=True)

        company = config["company"]
        treasury = config["treasury"]
        facility = config["credit_facility"]

        print("\nCOMPANY CONFIGURATION VALIDATED")
        print("--------------------------------")
        print(f"Company: {company['legal_name']}")
        print(f"Company ID: {company['company_id']}")
        print(f"Industry: {company['industry']}")
        print(f"Currency: {company['base_currency']}")
        print(f"Forecast horizon: {treasury['forecast_horizon_weeks']} weeks")
        print(f"Opening cash: {treasury['opening_cash']:,.2f}")
        print(f"Minimum liquidity: {treasury['minimum_liquidity']:,.2f}")
        print(f"Facility limit: {facility['facility_limit']:,.2f}")
        print(f"Transaction file: {result['transaction_path']}")
        print(f"Company output directory: {result['processed_dir']}")
        print("\nCONFIGURATION VALIDATION: PASSED")
        return 0

    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"CONFIGURATION VALIDATION FAILED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
