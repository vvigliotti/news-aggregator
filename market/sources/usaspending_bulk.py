
import os
import csv
import io
import json
import time
import zipfile
import urllib.request

from datetime import date
from decimal import Decimal

USA_BASE = "https://api.usaspending.gov/api/v2"

START_DATE = os.environ["IMPORT_START_DATE"]
END_DATE = os.environ["IMPORT_END_DATE"]

DRY_RUN = os.environ.get(
    "IMPORT_DRY_RUN", "true"
).lower() != "false"


def request_json(url, payload=None):
    data = None

    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
    )

    with urllib.request.urlopen(
        request, timeout=60
    ) as response:
        return json.load(response)


def to_cents(value):
    if value is None or str(value).strip() == "":
        return None

    amount = Decimal(str(value)) * 100

    if amount != amount.to_integral_value():
        raise ValueError(f"Invalid monetary precision: {value}")

    return int(amount)


def fiscal_period(value):
    action = date.fromisoformat(value)

    year = action.year + int(action.month >= 10)
    quarter = ((action.month - 10) % 12) // 3 + 1

    return year, quarter


def clean(value):
    return str(value or "").strip() or None


def download_transactions():
    payload = {
        "filters": {
            "prime_award_types": ["A", "B", "C", "D"],
            "date_type": "action_date",
            "date_range": {
                "start_date": START_DATE,
                "end_date": END_DATE
            },
            "agencies": [
                {
                    "type": "awarding",
                    "tier": "toptier",
                    "name": (
                        "National Aeronautics and "
                        "Space Administration"
                    )
                }
            ]
        },
        "file_format": "csv"
    }

    print("Requesting USAspending bulk download...")

    job = request_json(
        f"{USA_BASE}/bulk_download/awards/",
        payload
    )

    status_url = job["status_url"]
    file_url = job["file_url"]

    for attempt in range(60):
        status = request_json(status_url)
        state = status.get("status")

        print(f"Download status: {state}")

        if state == "finished":
            break

        if state in ("failed", "error"):
            raise RuntimeError(status)

        time.sleep(5)

    else:
        raise RuntimeError("Bulk download timed out")

    with urllib.request.urlopen(
        file_url, timeout=120
    ) as response:
        archive = response.read()

    print(f"Downloaded {len(archive):,} bytes")

    rows = []

    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        for filename in zipped.namelist():

            if not filename.lower().endswith(".csv"):
                continue

            print(f"Reading {filename}")

            with zipped.open(filename) as raw:
                reader = csv.DictReader(
                    io.TextIOWrapper(
                        raw, encoding="utf-8-sig"
                    )
                )

                rows.extend(reader)

    return rows


def normalize_transaction(row):
    transaction_id = clean(
        row.get("contract_transaction_unique_key")
    )

    award_id = clean(
        row.get("contract_award_unique_key")
    )

    action_date = clean(row.get("action_date"))

    if not transaction_id or not award_id or not action_date:
        raise ValueError("Missing required transaction fields")

    if not transaction_id.startswith("CONT_TX_"):
        transaction_id = "CONT_TX_" + transaction_id

    if not START_DATE <= action_date <= END_DATE:
        raise ValueError("Transaction outside requested dates")

    fiscal_year, fiscal_quarter = fiscal_period(action_date)

    obligation = to_cents(
        row.get("federal_action_obligation")
    )

    if obligation is None:
        raise ValueError("Missing transaction obligation")

    return {
        "source": "usaspending",
        "source_transaction_id": transaction_id,
        "source_award_id": award_id,
        "award_number": clean(row.get("award_id_piid")),
        "modification_number": clean(
            row.get("modification_number")
        ),
        "action_date": action_date,
        "fiscal_year": fiscal_year,
        "fiscal_quarter": fiscal_quarter,
        "obligation_cents": obligation,
        "description": clean(
            row.get("transaction_description")
        ),
        "award_description": clean(
            row.get("prime_award_base_transaction_description")
        ),
        "recipient_uei": clean(row.get("recipient_uei")),
        "recipient_name": clean(row.get("recipient_name")),
        "recipient_parent_uei": clean(
            row.get("recipient_parent_uei")
        ),
        "recipient_parent_name": clean(
            row.get("recipient_parent_name")
        ),
        "recipient_city": clean(
            row.get("recipient_city_name")
        ),
        "recipient_state": clean(
            row.get("recipient_state_code")
        ),
        "recipient_country": clean(
            row.get("recipient_country_code")
        ),
        "awarding_agency": clean(
            row.get("awarding_agency_name")
        ),
        "awarding_subagency": clean(
            row.get("awarding_sub_agency_name")
        ),
        "funding_agency": clean(
            row.get("funding_agency_name")
        ),
        "funding_subagency": clean(
            row.get("funding_sub_agency_name")
        ),
        "naics_code": clean(row.get("naics_code")),
        "naics_description": clean(
            row.get("naics_description")
        ),
        "psc_code": clean(
            row.get("product_or_service_code")
        ),
        "psc_description": clean(
            row.get("product_or_service_code_description")
        ),
        "start_date": clean(
            row.get("period_of_performance_start_date")
        ),
        "end_date": clean(
            row.get("period_of_performance_current_end_date")
        ),
        "total_obligated_cents": to_cents(
            row.get("total_dollars_obligated")
        ),
        "potential_value_cents": to_cents(
            row.get("potential_total_value_of_award")
        ),
        "performance_city": clean(
            row.get("primary_place_of_performance_city_name")
        ),
        "performance_state": clean(
            row.get("primary_place_of_performance_state_code")
        ),
        "performance_country": clean(
            row.get("primary_place_of_performance_country_code")
        ),
        "source_last_modified_at": clean(
            row.get("last_modified_date")
        )
    }


def dollars(cents):
    return f"${Decimal(cents) / 100:,.2f}"


def main():
    start = date.fromisoformat(START_DATE)
    end = date.fromisoformat(END_DATE)

    if start > end:
        raise ValueError("Invalid date range")

    print("=" * 60)
    print("SPACEHEADLINES MARKET INTELLIGENCE")
    print("USAspending Bulk Importer")
    print(f"Date range: {START_DATE} to {END_DATE}")
    print(f"Dry run: {DRY_RUN}")
    print("=" * 60)

    if not DRY_RUN:
        raise RuntimeError(
            "Database writes are not enabled yet"
        )

    raw_rows = download_transactions()

    transactions = {}
    duplicates = 0
    errors = 0

    for row in raw_rows:
        try:
            record = normalize_transaction(row)

            key = record["source_transaction_id"]

            if key in transactions:
                if transactions[key] != record:
                    raise ValueError(
                        f"Conflicting duplicate: {key}"
                    )

                duplicates += 1
                continue

            transactions[key] = record

        except Exception as error:
            errors += 1
            print(f"VALIDATION ERROR: {error}")

    records = list(transactions.values())

    companies = {
        r["recipient_uei"]
        for r in records
        if r["recipient_uei"]
    }

    awards = {
        r["source_award_id"]
        for r in records
    }

    positive = sum(
        r["obligation_cents"]
        for r in records
        if r["obligation_cents"] > 0
    )

    negative = sum(
        r["obligation_cents"]
        for r in records
        if r["obligation_cents"] < 0
    )

    zero_count = sum(
        r["obligation_cents"] == 0
        for r in records
    )

    missing_uei = sum(
        not r["recipient_uei"]
        for r in records
    )

    print("\n" + "=" * 60)
    print("VALIDATION REPORT")
    print("=" * 60)
    print(f"CSV records: {len(raw_rows):,}")
    print(f"Unique transactions: {len(records):,}")
    print(f"Unique companies by UEI: {len(companies):,}")
    print(f"Unique awards: {len(awards):,}")
    print(f"Duplicate transactions: {duplicates:,}")
    print(f"Validation errors: {errors:,}")
    print(f"Missing recipient UEI: {missing_uei:,}")
    print(f"Zero-dollar transactions: {zero_count:,}")
    print(f"Positive obligations: {dollars(positive)}")
    print(f"Deobligations: {dollars(negative)}")
    print(f"Net obligations: {dollars(positive + negative)}")

    if errors:
        raise RuntimeError("Dataset failed validation")

    if not records:
        raise RuntimeError("No transactions returned")

    print("\nDRY RUN COMPLETE")
    print("No database records were modified.")


if __name__ == "__main__":
    main()
