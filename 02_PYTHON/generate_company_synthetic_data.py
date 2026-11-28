import argparse
import csv
import hashlib
import json
import random
import shutil
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP_DIR = ROOT / "03_DATA" / "backups"

FIELDS = [
    "Transaction_ID",
    "Direction",
    "Category",
    "Counterparty",
    "Description",
    "Currency",
    "Amount_FC",
    "Due_Date",
    "Payment_Status",
]

PROFILES = {
    "demo_retail_za": {
        "inflows": 48,
        "outflows": 52,
        "inflow_target_zar": Decimal("15000000.00"),
        "outflow_target_zar": Decimal("12400000.00"),
        "seed": 28112026,
    },
    "demo_manufacturing_za": {
        "inflows": 40,
        "outflows": 48,
        "inflow_target_zar": Decimal("16200000.00"),
        "outflow_target_zar": Decimal("14000000.00"),
        "seed": 28112027,
    },
}


def cents(value):
    return Decimal(str(value)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def make_template(industry, direction, index, rng):
    suffix = rng.randint(1, 12)

    if industry == "retail":
        if direction == "Inflow":
            templates = [
                ("Card Settlement", "Acquiring Bank", "Daily card settlement", "ZAR", 140000, 360000),
                ("Store Sales", "Retail Store Cluster", "Store sales receipts", "ZAR", 160000, 420000),
                ("Wholesale Receipt", "Wholesale Customer", "Wholesale account settlement", "ZAR", 220000, 560000),
                ("E-commerce Settlement", "Marketplace Platform", "Online sales settlement", "ZAR", 80000, 240000),
                ("Franchise Receipt", "Franchise Partner", "Franchise remittance", "ZAR", 80000, 250000),
            ]
            item = rng.choice(templates)

        elif index % 5 == 0:
            currency = "USD" if (index // 5) % 2 == 0 else "EUR"
            if currency == "USD":
                item = ("Imported Merchandise", "Global Apparel Supplier", "Foreign merchandise settlement", "USD", 180000, 430000)
            else:
                item = ("Imported Merchandise", "European Brand Supplier", "Foreign merchandise settlement", "EUR", 180000, 430000)
        else:
            templates = [
                ("Inventory Procurement", "Local Merchandise Supplier", "Retail inventory purchase", "ZAR", 150000, 390000),
                ("Distribution", "Regional Logistics Provider", "Distribution and warehousing", "ZAR", 80000, 240000),
                ("Salaries and Wages", "Retail Payroll", "Employee payroll", "ZAR", 90000, 260000),
                ("Rent", "Property Management", "Store rental payment", "ZAR", 70000, 220000),
                ("Utilities", "Utilities Provider", "Store utilities payment", "ZAR", 35000, 140000),
                ("Marketing", "Retail Marketing Agency", "Marketing services", "ZAR", 40000, 160000),
                ("Tax", "South African Revenue Service", "Tax payment", "ZAR", 80000, 300000),
            ]
            item = rng.choice(templates)

    elif industry == "manufacturing":
        if direction == "Inflow" and index % 6 == 0:
            currency = "USD" if (index // 6) % 2 == 0 else "EUR"
            if currency == "USD":
                item = ("Export Customer Receipt", "International Distributor", "Export sales settlement", "USD", 300000, 800000)
            else:
                item = ("Export Customer Receipt", "European Industrial Buyer", "Export sales settlement", "EUR", 300000, 800000)

        elif direction == "Inflow":
            templates = [
                ("Domestic Distributor Receipt", "Industrial Distributor", "Domestic product settlement", "ZAR", 250000, 650000),
                ("Manufacturing Contract", "Contract Customer", "Contract manufacturing receipt", "ZAR", 250000, 700000),
                ("Commercial Customer Receipt", "Commercial Buyer", "Industrial goods settlement", "ZAR", 180000, 550000),
            ]
            item = rng.choice(templates)

        elif index % 4 == 0:
            currency = "USD" if (index // 4) % 2 == 0 else "EUR"
            if currency == "USD":
                item = ("Imported Components", "Global Components Supplier", "Imported production components", "USD", 220000, 580000)
            else:
                item = ("Imported Components", "European Machinery Supplier", "Imported production components", "EUR", 220000, 580000)

        else:
            templates = [
                ("Raw Materials", "Local Raw Materials Supplier", "Production raw materials", "ZAR", 200000, 550000),
                ("Freight and Logistics", "Industrial Freight Company", "Inbound freight and logistics", "ZAR", 70000, 260000),
                ("Salaries and Wages", "Manufacturing Payroll", "Employee payroll", "ZAR", 120000, 420000),
                ("Electricity and Utilities", "Industrial Utilities Provider", "Factory electricity and utilities", "ZAR", 100000, 380000),
                ("Maintenance", "Plant Maintenance Contractor", "Plant maintenance services", "ZAR", 60000, 240000),
                ("Tax", "South African Revenue Service", "Tax payment", "ZAR", 90000, 320000),
            ]
            item = rng.choice(templates)

    else:
        raise ValueError(f"Unsupported industry: {industry}")

    category, prefix, description, currency, low, high = item

    return {
        "Category": category,
        "Counterparty": f"{prefix} {suffix:02d}",
        "Description": f"{description} - synthetic demonstration",
        "Currency": currency,
        "Raw_ZAR": rng.uniform(low, high),
    }


def generate_direction(
    industry,
    direction,
    count,
    target_zar,
    rates,
    start_date,
    weeks,
    rng,
    id_prefix,
    sequence_start,
):
    generated = []
    templates = []

    for index in range(count):
        template = make_template(industry, direction, index, rng)

        if index < weeks:
            week_index = index
        else:
            week_index = rng.randrange(weeks)

        due_date = start_date + timedelta(
            days=(week_index * 7) + rng.randrange(7)
        )

        template["Due_Date"] = due_date
        template["Payment_Status"] = rng.choices(
            ["Expected", "Pending", "Approved"],
            weights=[48, 16, 36],
            k=1,
        )[0]

        templates.append(template)

    raw_total = sum(Decimal(str(t["Raw_ZAR"])) for t in templates)

    if raw_total <= 0:
        raise ValueError("Generated raw transaction total must be positive.")

    scale = target_zar / raw_total

    for index, template in enumerate(templates):
        amount_zar = cents(Decimal(str(template["Raw_ZAR"])) * scale)
        currency = template["Currency"]

        if currency not in rates:
            raise ValueError(f"No configured FX rate for {currency}.")

        rate = Decimal(str(rates[currency]))
        amount_fc = cents(amount_zar / rate)

        sequence = sequence_start + index

        generated.append({
            "Transaction_ID": f"{id_prefix}{sequence:04d}",
            "Direction": direction,
            "Category": template["Category"],
            "Counterparty": template["Counterparty"],
            "Description": template["Description"],
            "Currency": currency,
            "Amount_FC": f"{amount_fc:.2f}",
            "Due_Date": template["Due_Date"].isoformat(),
            "Payment_Status": template["Payment_Status"],
        })

    return generated


def generate_company(company_id, start_date, weeks, stamp):
    if company_id not in PROFILES:
        raise ValueError(f"Unknown company profile: {company_id}")

    config_path = ROOT / "config" / "companies" / f"{company_id}.json"

    with config_path.open("r", encoding="utf-8-sig") as handle:
        config = json.load(handle)

    company = config["company"]
    industry = company["industry"]
    rates = config["fx"]["rates_to_base"]
    profile = PROFILES[company_id]

    rng = random.Random(profile["seed"])

    inflows = generate_direction(
        industry=industry,
        direction="Inflow",
        count=profile["inflows"],
        target_zar=profile["inflow_target_zar"],
        rates=rates,
        start_date=start_date,
        weeks=weeks,
        rng=rng,
        id_prefix="RTL" if industry == "retail" else "MFG",
        sequence_start=1,
    )

    outflows = generate_direction(
        industry=industry,
        direction="Outflow",
        count=profile["outflows"],
        target_zar=profile["outflow_target_zar"],
        rates=rates,
        start_date=start_date,
        weeks=weeks,
        rng=rng,
        id_prefix="RTL" if industry == "retail" else "MFG",
        sequence_start=profile["inflows"] + 1,
    )

    rows = inflows + outflows
    rows.sort(key=lambda row: (row["Due_Date"], row["Direction"], row["Transaction_ID"]))

    company_root = ROOT / "03_DATA" / "companies" / company_id
    raw_dir = company_root / "raw"
    imports_dir = company_root / "imports"
    output_path = raw_dir / "transactions.csv"

    raw_dir.mkdir(parents=True, exist_ok=True)
    imports_dir.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    if output_path.exists():
        backup_path = BACKUP_DIR / f"{company_id}_transactions_before_industry_generation_{stamp}.csv"
        shutil.copy2(output_path, backup_path)

    with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    digest = hashlib.sha256(output_path.read_bytes()).hexdigest()

    translated_totals = defaultdict(Decimal)
    currency_counts = Counter()
    direction_counts = Counter()

    for row in rows:
        currency = row["Currency"]
        direction = row["Direction"]
        amount_fc = Decimal(row["Amount_FC"])
        rate = Decimal(str(rates[currency]))

        translated_totals[direction] += amount_fc * rate
        currency_counts[currency] += 1
        direction_counts[direction] += 1

    translated_totals = {
        key: cents(value)
        for key, value in translated_totals.items()
    }

    manifest = {
        "company_id": company_id,
        "industry": industry,
        "generator_version": "1.0",
        "data_classification": "synthetic_demo",
        "assumptions_status": "illustrative",
        "forecast_start": start_date.isoformat(),
        "forecast_horizon_weeks": weeks,
        "record_count": len(rows),
        "direction_counts": dict(direction_counts),
        "currency_counts": dict(currency_counts),
        "translated_totals_zar": {
            key: str(value)
            for key, value in translated_totals.items()
        },
        "sha256": digest,
        "file": str(output_path.relative_to(ROOT)),
    }

    manifest_path = imports_dir / f"synthetic_dataset_manifest_{stamp}.json"

    with manifest_path.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)

    print("\n" + "=" * 65)
    print(f"GENERATED DATASET: {company['legal_name']}")
    print("=" * 65)
    print(f"Industry: {industry}")
    print(f"Records: {len(rows)}")
    print(f"Inflows: {direction_counts['Inflow']}")
    print(f"Outflows: {direction_counts['Outflow']}")
    print(f"Currency distribution: {dict(currency_counts)}")
    print(f"Translated inflows: R{translated_totals['Inflow']:,.2f}")
    print(f"Translated outflows: R{translated_totals['Outflow']:,.2f}")
    print(f"SHA-256: {digest}")
    print(f"Dataset: {output_path}")
    print(f"Manifest: {manifest_path}")

    return output_path, digest


def main():
    parser = argparse.ArgumentParser(
        description="Generate deterministic, industry-specific synthetic treasury data."
    )
    parser.add_argument("--forecast-start", default="2026-11-30")
    parser.add_argument("--weeks", type=int, default=13)
    args = parser.parse_args()

    start_date = date.fromisoformat(args.forecast_start)

    if start_date.weekday() != 0:
        raise ValueError("Forecast start must be a Monday.")

    if not 1 <= args.weeks <= 52:
        raise ValueError("Forecast horizon must be between 1 and 52 weeks.")

    stamp = date.today().strftime("%Y%m%d") + "_" + str(
        __import__("datetime").datetime.now().strftime("%H%M%S")
    )

    results = []

    for company_id in PROFILES:
        results.append(
            generate_company(
                company_id=company_id,
                start_date=start_date,
                weeks=args.weeks,
                stamp=stamp,
            )
        )

    if results[0][1] == results[1][1]:
        raise RuntimeError("Company datasets unexpectedly have identical hashes.")

    print("\n" + "=" * 65)
    print("INDUSTRY DATA GENERATION: PASSED")
    print("Company datasets have different SHA-256 hashes.")
    print("Original master synthetic dataset was not modified.")
    print("=" * 65)


if __name__ == "__main__":
    main()
