"""Stage and safely activate company transaction imports for the Treasury Intelligence System.

Version 1 accepts CSV and Excel (.xlsx/.xlsm) sources, maps them to the system's
canonical nine-column schema, validates all rows, and stages the result. Staging
never changes the active company transaction file. Activation is a separate,
explicit command and creates a backup before replacement.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd

from company_config import load_company_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CANONICAL_COLUMNS = [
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

# Deliberately conservative aliases. Ambiguous source columns must be mapped
# explicitly using --mapping rather than guessed.
ALIASES = {
    "Transaction_ID": [
        "transaction_id", "transaction id", "transaction reference",
        "reference number", "reference", "transaction number", "id",
    ],
    "Direction": [
        "direction", "flow", "cash flow direction", "flow direction",
        "transaction direction", "transaction type",
    ],
    "Category": ["category", "transaction category", "payment category", "type category"],
    "Counterparty": [
        "counterparty", "supplier", "customer", "vendor", "beneficiary",
        "payer", "payee", "business partner",
    ],
    "Description": ["description", "details", "narration", "memo", "transaction description"],
    "Currency": ["currency", "currency code", "transaction currency", "ccy"],
    "Amount_FC": [
        "amount_fc", "amount fc", "amount", "transaction amount",
        "foreign currency amount", "value", "gross amount",
    ],
    "Due_Date": [
        "due_date", "due date", "payment due date", "expected payment date",
        "value date", "settlement date",
    ],
    "Payment_Status": ["payment_status", "payment status", "status", "settlement status"],
}

DIRECTION_MAP = {
    "inflow": "Inflow",
    "incoming": "Inflow",
    "receipt": "Inflow",
    "receipts": "Inflow",
    "outflow": "Outflow",
    "outgoing": "Outflow",
    "payment": "Outflow",
    "payments": "Outflow",
}
STATUS_MAP = {
    "expected": "Expected",
    "pending": "Pending",
    "approved": "Approved",
    "paid": "Paid",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def normalise_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).strip().lower())


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    return str(value).strip()


def read_source(source: Path, sheet_name: str | None) -> pd.DataFrame:
    suffix = source.suffix.lower()
    if suffix == ".csv":
        try:
            frame = pd.read_csv(
                source,
                dtype=object,
                keep_default_na=False,
                encoding="utf-8-sig",
                sep=None,
                engine="python",
            )
        except UnicodeDecodeError:
            frame = pd.read_csv(
                source,
                dtype=object,
                keep_default_na=False,
                encoding="cp1252",
                sep=None,
                engine="python",
            )
    elif suffix in {".xlsx", ".xlsm"}:
        frame = pd.read_excel(
            source,
            sheet_name=sheet_name if sheet_name else 0,
            dtype=object,
            keep_default_na=False,
            engine="openpyxl",
        )
    else:
        raise ValueError("Unsupported source format. Use .csv, .xlsx or .xlsm.")

    if not isinstance(frame, pd.DataFrame):
        raise ValueError("The selected Excel sheet did not produce a worksheet table.")
    if frame.empty:
        raise ValueError("The source file contains no transaction rows.")

    frame.columns = [str(column).strip() for column in frame.columns]
    if any(not column for column in frame.columns):
        raise ValueError("The source contains a blank column heading.")

    normalized_headers = [normalise_header(column) for column in frame.columns]
    duplicates = sorted({header for header in normalized_headers if normalized_headers.count(header) > 1})
    if duplicates:
        raise ValueError(
            "The source contains duplicate or indistinguishable column headings after normalisation: "
            + ", ".join(duplicates)
        )
    return frame


def resolve_mapping(
    columns: list[str],
    mapping_file: Path | None,
) -> dict[str, str]:
    explicit: dict[str, str] = {}
    if mapping_file:
        if not mapping_file.is_file():
            raise FileNotFoundError(f"Mapping file not found: {mapping_file}")
        raw_mapping = json.loads(mapping_file.read_text(encoding="utf-8-sig"))
        if not isinstance(raw_mapping, dict):
            raise ValueError("Mapping JSON must be an object of canonical field to source heading.")
        unknown_targets = sorted(set(raw_mapping) - set(CANONICAL_COLUMNS))
        if unknown_targets:
            raise ValueError(f"Mapping contains unsupported canonical fields: {unknown_targets}")
        explicit = raw_mapping

    resolved: dict[str, str] = {}
    used_sources: set[str] = set()
    normalized_lookup = {normalise_header(column): column for column in columns}

    for target in CANONICAL_COLUMNS:
        if target in explicit:
            source_heading = str(explicit[target]).strip()
            if source_heading not in columns:
                raise ValueError(
                    f"Mapping for {target} refers to missing source heading: {source_heading!r}"
                )
        else:
            candidate_names = {normalise_header(target)}
            candidate_names.update(normalise_header(alias) for alias in ALIASES[target])
            matches = [normalized_lookup[name] for name in candidate_names if name in normalized_lookup]
            if len(matches) == 0:
                raise ValueError(
                    f"Could not map required field {target}. Supply a JSON mapping with --mapping."
                )
            if len(matches) > 1:
                raise ValueError(
                    f"Ambiguous source headings for {target}: {matches}. Supply --mapping."
                )
            source_heading = matches[0]

        if source_heading in used_sources:
            raise ValueError(
                f"Source heading {source_heading!r} is mapped to more than one canonical field."
            )
        resolved[target] = source_heading
        used_sources.add(source_heading)

    return resolved


def parse_amount(value: Any) -> tuple[str, str | None]:
    text = clean_text(value)
    if not text:
        return "", "Amount_FC is missing."

    # Permit common currency prefixes and thousands separators, but do not
    # guess comma-decimal conventions such as 1.234,56.
    text = re.sub(r"^(?:ZAR|USD|EUR|R|\$|€|£)\s*", "", text, flags=re.IGNORECASE)
    text = text.replace(" ", "")
    if "," in text:
        if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
            text = text.replace(",", "")
        else:
            return "", "Amount_FC has an ambiguous comma format; use a period for decimals."

    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return "", "Amount_FC is not a valid number."

    if not amount.is_finite():
        return "", "Amount_FC must be finite."
    if amount <= 0:
        return "", "Amount_FC must be greater than zero."
    return format(amount, "f"), None


def parse_due_date(value: Any) -> tuple[str, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "", "Due_Date is missing."
    if isinstance(value, (datetime, date, pd.Timestamp)):
        try:
            return pd.Timestamp(value).strftime("%Y-%m-%d"), None
        except (TypeError, ValueError, OverflowError):
            return "", "Due_Date is invalid."

    text = clean_text(value)

    # ISO dates must be parsed year-first explicitly. Passing dayfirst=True for
    # an ISO string such as 2026-12-02 can silently reinterpret it as 12 February.
    if re.match(r"^\d{4}-\d{1,2}-\d{1,2}(?:[T ].*)?$", text):
        parsed = pd.to_datetime(text, errors="coerce", yearfirst=True, dayfirst=False)
    else:
        # South African source exports commonly use DD/MM/YYYY.
        parsed = pd.to_datetime(text, errors="coerce", dayfirst=True)

    if pd.isna(parsed):
        return "", "Due_Date is invalid; use a recognisable date, preferably YYYY-MM-DD."
    return pd.Timestamp(parsed).strftime("%Y-%m-%d"), None


def spreadsheet_safe(value: Any) -> Any:
    """Prevent formula interpretation when a validation CSV is opened in Excel."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def stage_import(
    config_path: Path,
    loaded: dict[str, Any],
    source: Path,
    mapping_file: Path | None,
    sheet_name: str | None,
) -> int:
    source = source.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Source file not found: {source}")
    if source.stat().st_size == 0:
        raise ValueError("Source file is empty.")

    config = loaded["config"]
    company = config["company"]
    company_id = company["company_id"]
    company_name = company["legal_name"]
    allowed_currencies = {str(code).upper() for code in config["fx"]["rates_to_base"]}

    source_frame = read_source(source, sheet_name)
    mapping = resolve_mapping(list(source_frame.columns), mapping_file)

    canonical = pd.DataFrame()
    for target, source_heading in mapping.items():
        canonical[target] = source_frame[source_heading].map(clean_text)

    row_issues: list[list[str]] = [[] for _ in range(len(canonical))]

    for column in ["Transaction_ID", "Category", "Counterparty", "Description"]:
        for index, value in enumerate(canonical[column]):
            if not value:
                row_issues[index].append(f"{column} is missing.")
            elif value.startswith(("=", "+", "-", "@")):
                row_issues[index].append(
                    f"{column} begins with a spreadsheet formula marker and requires manual review."
                )

    for index, value in enumerate(canonical["Direction"]):
        normalized = value.strip().lower()
        canonical.at[index, "Direction"] = DIRECTION_MAP.get(normalized, value)
        if canonical.at[index, "Direction"] not in {"Inflow", "Outflow"}:
            row_issues[index].append("Direction must be Inflow or Outflow.")

    for index, value in enumerate(canonical["Currency"]):
        currency = value.strip().upper()
        canonical.at[index, "Currency"] = currency
        if not currency:
            row_issues[index].append("Currency is missing.")
        elif currency not in allowed_currencies:
            row_issues[index].append(
                f"Currency {currency!r} is not configured for this company."
            )

    for index, value in enumerate(canonical["Payment_Status"]):
        status = value.strip().lower()
        canonical.at[index, "Payment_Status"] = STATUS_MAP.get(status, value)
        if canonical.at[index, "Payment_Status"] not in {
            "Expected", "Pending", "Approved", "Paid"
        }:
            row_issues[index].append(
                "Payment_Status must be Expected, Pending, Approved or Paid."
            )

    normalized_amounts: list[str] = []
    normalized_dates: list[str] = []
    for index, value in enumerate(source_frame[mapping["Amount_FC"]].tolist()):
        amount, error = parse_amount(value)
        normalized_amounts.append(amount)
        if error:
            row_issues[index].append(error)
    for index, value in enumerate(source_frame[mapping["Due_Date"]].tolist()):
        due_date, error = parse_due_date(value)
        normalized_dates.append(due_date)
        if error:
            row_issues[index].append(error)

    canonical["Amount_FC"] = normalized_amounts
    canonical["Due_Date"] = normalized_dates

    transaction_keys = canonical["Transaction_ID"].map(lambda value: value.strip().casefold())
    duplicate_mask = transaction_keys.ne("") & transaction_keys.duplicated(keep=False)
    for index, duplicate in enumerate(duplicate_mask.tolist()):
        if duplicate:
            row_issues[index].append("Duplicate_Transaction_ID within the imported dataset.")

    issues_text = [" | ".join(items) for items in row_issues]
    flags = ["REVIEW" if items else "PASS" for items in row_issues]

    report = canonical.copy()
    report.insert(0, "Source_Row", range(2, len(report) + 2))
    report["Validation_Issues"] = issues_text
    report["Overall_Flag"] = flags
    report = report.apply(lambda column: column.map(spreadsheet_safe))

    now = datetime.now().astimezone()
    batch_id = now.strftime("import_%Y%m%d_%H%M%S_%f")
    company_imports = (
        PROJECT_ROOT / "03_DATA" / "companies" / company_id / "imports"
    )
    batch_dir = company_imports / "staging" / batch_id
    batch_dir.mkdir(parents=True, exist_ok=False)

    staged_source = batch_dir / ("source_original" + source.suffix.lower())
    shutil.copy2(source, staged_source)

    report_path = batch_dir / "validation_report.csv"
    report.to_csv(report_path, index=False, encoding="utf-8-sig")

    passed = int(sum(flag == "PASS" for flag in flags))
    rejected = len(flags) - passed
    status = "VALIDATED" if rejected == 0 else "REJECTED"

    if status == "VALIDATED":
        normalized_path = batch_dir / "normalized_transactions.csv"
        canonical.to_csv(
            normalized_path,
            index=False,
            columns=CANONICAL_COLUMNS,
            encoding="utf-8-sig",
        )
        normalized_hash = sha256_file(normalized_path)
    else:
        normalized_hash = None

    metadata = {
        "batch_id": batch_id,
        "status": status,
        "company_id": company_id,
        "company_name": company_name,
        "created_at": now.isoformat(),
        "source_filename": source.name,
        "source_format": source.suffix.lower().lstrip("."),
        "source_sha256": sha256_file(staged_source),
        "source_rows": len(canonical),
        "passed_rows": passed,
        "rejected_rows": rejected,
        "canonical_columns": CANONICAL_COLUMNS,
        "column_mapping": mapping,
        "allowed_currencies": sorted(allowed_currencies),
        "date_interpretation": "day-first for ambiguous date strings; ISO YYYY-MM-DD recommended",
        "normalized_sha256": normalized_hash,
        "activation_mode": "full_dataset_replacement",
    }
    write_json_atomic(batch_dir / "metadata.json", metadata)

    print("\nTREASURY TRANSACTION IMPORT - STAGING RESULT")
    print("--------------------------------------------")
    print(f"Company: {company_name}")
    print(f"Batch ID: {batch_id}")
    print(f"Source format: {source.suffix.lower().lstrip('.')}")
    print(f"Rows received: {len(canonical)}")
    print(f"Rows passed: {passed}")
    print(f"Rows requiring review: {rejected}")
    print(f"Status: {status}")
    print(f"Validation report: {report_path}")
    if status == "VALIDATED":
        print(f"Staged normalized dataset: {batch_dir / 'normalized_transactions.csv'}")
        print("The active company dataset has NOT been changed.")
        print("Activation requires a separate --activate-batch command.")
    else:
        print("Activation is blocked. Correct the source and submit a new import batch.")
    print(f"Staging directory: {batch_dir}")
    return 0 if status == "VALIDATED" else 2


def activate_batch(
    config_path: Path,
    loaded: dict[str, Any],
    batch_id: str,
) -> int:
    if not re.fullmatch(r"import_\d{8}_\d{6}_\d{6}", batch_id):
        raise ValueError("Invalid batch ID format.")

    config = loaded["config"]
    company = config["company"]
    company_id = company["company_id"]

    imports_dir = PROJECT_ROOT / "03_DATA" / "companies" / company_id / "imports"
    staging_root = (imports_dir / "staging").resolve()
    batch_dir = (staging_root / batch_id).resolve()

    if not batch_dir.is_relative_to(staging_root) or not batch_dir.is_dir():
        raise FileNotFoundError(
            "The requested staging batch was not found for this company."
        )

    metadata_path = batch_dir / "metadata.json"
    original_metadata_bytes = metadata_path.read_bytes()
    metadata = json.loads(original_metadata_bytes.decode("utf-8-sig"))

    if metadata.get("batch_id") != batch_id:
        raise ValueError("Batch metadata ID does not match the requested batch.")

    if metadata.get("company_id") != company_id:
        raise ValueError("Staged batch belongs to a different company.")

    if metadata.get("status") != "VALIDATED":
        raise ValueError("Only VALIDATED batches can be activated.")

    if metadata.get("activation_mode") != "full_dataset_replacement":
        raise ValueError("Unsupported activation mode.")

    staged_file = batch_dir / "normalized_transactions.csv"

    if not staged_file.is_file():
        raise FileNotFoundError("Validated staged transaction file is missing.")

    expected_hash = metadata.get("normalized_sha256")

    if not isinstance(expected_hash, str) or not re.fullmatch(
        r"[a-fA-F0-9]{64}", expected_hash
    ):
        raise ValueError("Staged batch has an invalid SHA-256 value.")

    if sha256_file(staged_file) != expected_hash:
        raise ValueError(
            "Staged file integrity check failed; its SHA-256 does not match metadata."
        )

    active_file: Path = loaded["transaction_path"]

    if not active_file.is_file():
        raise FileNotFoundError(
            "Current active transaction file is missing; activation stopped."
        )

    active_file.parent.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")

    backup_dir = imports_dir / "activation_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    backup_file = backup_dir / f"transactions_before_{timestamp}.csv"

    temporary_file = active_file.with_name(
        active_file.name + f".{batch_id}.tmp"
    )

    rollback_active_file = active_file.with_name(
        active_file.name + f".{batch_id}.{os.getpid()}.rollback.tmp"
    )

    validation_report = (
        loaded["processed_dir"] / "transaction_validation_report.csv"
    )

    original_report_bytes = (
        validation_report.read_bytes()
        if validation_report.is_file()
        else None
    )

    rollback_report_file = validation_report.with_name(
        validation_report.name + f".{batch_id}.{os.getpid()}.rollback.tmp"
    )

    rollback_metadata_file = metadata_path.with_name(
        metadata_path.name + f".{batch_id}.{os.getpid()}.rollback.tmp"
    )

    active_hash_before = sha256_file(active_file)

    if temporary_file.exists():
        raise FileExistsError(
            f"Temporary activation file already exists: {temporary_file}"
        )

    if rollback_active_file.exists() or rollback_report_file.exists():
        raise FileExistsError("A rollback temporary file already exists.")

    if rollback_metadata_file.exists():
        raise FileExistsError("A metadata rollback temporary file already exists.")

    shutil.copy2(active_file, backup_file)

    if sha256_file(backup_file) != active_hash_before:
        raise ValueError("Activation backup failed its SHA-256 verification.")

    try:
        shutil.copy2(staged_file, temporary_file)

        if sha256_file(temporary_file) != expected_hash:
            raise ValueError(
                "Temporary activation file failed its SHA-256 check."
            )

        os.replace(temporary_file, active_file)

        validator = PROJECT_ROOT / "02_PYTHON" / "validate_transactions.py"

        result = subprocess.run(
            [
                sys.executable,
                str(validator),
                "--config",
                str(config_path.resolve()),
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        validator_output = (
            (result.stdout or "") + "\n" + (result.stderr or "")
        )

        flagged_match = re.search(
            r"Flagged for review:\s*(\d+)",
            validator_output
        )

        if (
            result.returncode != 0
            or flagged_match is None
            or int(flagged_match.group(1)) != 0
        ):
            raise RuntimeError(
                "Existing transaction validator did not confirm zero flagged rows. "
                "Activation will be rolled back.\n"
                + validator_output[-4000:]
            )

        metadata["status"] = "ACTIVATED"
        metadata["activated_at"] = datetime.now().astimezone().isoformat()
        metadata["active_file"] = active_file.relative_to(
            PROJECT_ROOT
        ).as_posix()
        metadata["backup_file"] = backup_file.relative_to(
            PROJECT_ROOT
        ).as_posix()
        metadata["active_sha256"] = sha256_file(active_file)

        write_json_atomic(metadata_path, metadata)

    except Exception as activation_error:
        rollback_errors = []

        try:
            if sha256_file(backup_file) != active_hash_before:
                raise ValueError("Backup integrity check failed during rollback.")

            shutil.copy2(backup_file, rollback_active_file)

            if sha256_file(rollback_active_file) != active_hash_before:
                raise ValueError(
                    "Prepared restoration file failed its SHA-256 check."
                )

            os.replace(rollback_active_file, active_file)

        except Exception as error:
            rollback_errors.append(
                f"Active dataset restoration failed: {error}"
            )

        try:
            if original_report_bytes is None:
                if validation_report.exists():
                    validation_report.unlink()
            else:
                validation_report.parent.mkdir(parents=True, exist_ok=True)
                rollback_report_file.write_bytes(original_report_bytes)
                os.replace(rollback_report_file, validation_report)

        except Exception as error:
            rollback_errors.append(
                f"Validation report restoration failed: {error}"
            )

        try:
            rollback_metadata_file.write_bytes(original_metadata_bytes)
            os.replace(rollback_metadata_file, metadata_path)

        except Exception as error:
            rollback_errors.append(
                f"Metadata restoration failed: {error}"
            )

        for temporary in (
            temporary_file,
            metadata_path.with_name(metadata_path.name + ".tmp"),
        ):
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError as error:
                rollback_errors.append(
                    f"Temporary-file cleanup failed for {temporary}: {error}"
                )

        if rollback_errors:
            raise RuntimeError(
                f"Activation failed: {activation_error}. "
                "One or more rollback operations also failed: "
                + " | ".join(rollback_errors)
                + f". Recovery backup: {backup_file}"
            ) from activation_error

        raise

    print("\nTREASURY TRANSACTION IMPORT - ACTIVATION RESULT")
    print("------------------------------------------------")
    print(f"Company: {company['legal_name']}")
    print(f"Batch ID: {batch_id}")
    print(f"Activated rows: {metadata['source_rows']}")
    print("Existing transaction validator: PASSED (0 flagged rows)")
    print(f"Active dataset: {active_file}")
    print(f"Previous dataset backup: {backup_file}")
    print("Activation mode: FULL DATASET REPLACEMENT")
    print("Activation: SUCCESS")

    return 0

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stage and safely activate company transaction imports."
    )
    parser.add_argument("--config", required=True, help="Company JSON configuration.")
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--source", help="Incoming .csv, .xlsx or .xlsm transaction file to stage.")
    operation.add_argument("--activate-batch", help="Previously validated staging batch ID to activate.")
    parser.add_argument("--mapping", help="Optional JSON mapping: canonical field -> source column heading.")
    parser.add_argument("--sheet-name", help="Excel worksheet name; defaults to the first worksheet.")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config_path = Path(args.config).expanduser().resolve()

    try:
        loaded = load_company_config(config_path)
        if args.source:
            return stage_import(
                config_path=config_path,
                loaded=loaded,
                source=Path(args.source),
                mapping_file=Path(args.mapping).expanduser().resolve() if args.mapping else None,
                sheet_name=args.sheet_name,
            )
        return activate_batch(config_path, loaded, args.activate_batch)
    except Exception as error:  # CLI boundary: report actionable errors without a traceback.
        print(f"IMPORT OPERATION FAILED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
