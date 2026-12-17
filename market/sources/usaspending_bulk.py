
import os
import csv
import io
import json
import time
import zipfile
import urllib.request
import urllib.error

from datetime import date, datetime, timezone
from decimal import Decimal

USA_BASE = "https://api.usaspending.gov/api/v2"

START_DATE = os.environ["IMPORT_START_DATE"]
END_DATE = os.environ["IMPORT_END_DATE"]

DRY_RUN = os.environ.get(
    "IMPORT_DRY_RUN", "true"
).lower() != "false"

D1_USAGE = {
    "queries": 0,
    "rows_read": 0,
    "rows_written": 0,
    "duration_ms": 0.0,
    "database_size_bytes": 0
}

# Conservative per-import resource limits.
MAX_IMPORT_TRANSACTIONS = 5_000
MAX_D1_ROWS_READ = 1_000_000
MAX_D1_ROWS_WRITTEN = 30_000
MAX_D1_QUERIES = 500
MAX_D1_DATABASE_BYTES = 400_000_000
MAX_D1_ATTEMPTS = 3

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
def enforce_d1_limits():
    limits = (
        ("rows_read", MAX_D1_ROWS_READ),
        ("rows_written", MAX_D1_ROWS_WRITTEN),
        ("queries", MAX_D1_QUERIES),
        ("database_size_bytes", MAX_D1_DATABASE_BYTES)
    )

    for resource, limit in limits:
        current = D1_USAGE[resource]

        if current >= limit:
            raise RuntimeError(
                f"RESOURCE SAFEGUARD ACTIVATED: "
                f"{resource} reached {current:,} "
                f"(limit: {limit:,}). "
                f"Import stopped to protect usage budget."
            )

    D1_USAGE["database_size_bytes"] = int(
        meta.get("size_after")
        or D1_USAGE["database_size_bytes"]
    )

    enforce_d1_limits()

    return result
    database = os.environ["CF_MARKET_DATABASE_ID"]
    token = os.environ["CF_MARKET_API_TOKEN"]

    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{account}/d1/database/{database}/query"
    )

    request = urllib.request.Request(
        url,
        data=json.dumps({
            "sql": sql,
            "params": params or []
        }).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        },
        method="POST"
    )


    for attempt in range(MAX_D1_ATTEMPTS):
        try:
            time.sleep(1)

            with urllib.request.urlopen(
                request, timeout=60
            ) as response:
                data = json.load(response)

            break

        except urllib.error.HTTPError as error:
            if (
                error.code != 429
                or attempt == MAX_D1_ATTEMPTS - 1
            ):
                print(
                    error.read().decode(
                        "utf-8", errors="replace"
                    )
                )
                raise

            retry_after = error.headers.get(
                "Retry-After", ""
            )

            delay = min(120, 5 * (2 ** attempt))

            if retry_after.isdigit():
                delay = max(delay, int(retry_after))

            print(
                f"D1 HTTP {error.code}. "
                f"Retrying in {delay} seconds "
                f"(attempt {attempt + 1}/{MAX_D1_ATTEMPTS})...",
                flush=True
            )

            time.sleep(delay)


    if not data.get("success"):
        raise RuntimeError(data.get("errors"))

    result = data["result"][0]

    if not result.get("success"):
        raise RuntimeError(result)

    meta = result.get("meta") or {}

    if (
        "rows_read" not in meta
        or "rows_written" not in meta
    ):
        raise RuntimeError(
            "D1 usage metrics unavailable. "
            "Stopping import for cost protection."
        )

    D1_USAGE["queries"] += 1
    D1_USAGE["rows_read"] += int(meta["rows_read"])
    D1_USAGE["rows_written"] += int(meta["rows_written"])

    D1_USAGE["duration_ms"] += float(
        meta.get("duration") or 0
    )

    D1_USAGE["database_size_bytes"] = int(
        meta.get("size_after")
        or D1_USAGE["database_size_bytes"]
    )

    return result


def batches(records, size=50):
    for index in range(0, len(records), size):
        yield records[index:index + size]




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


def normalize_timestamp(value):
    value = clean(value)

    if not value:
        return None

    if value.endswith("+00"):
        value += ":00"

    timestamp = datetime.fromisoformat(value)

    if timestamp.tzinfo is None:
        raise ValueError(
            f"Missing timestamp timezone: {value}"
        )

    return timestamp.astimezone(
        timezone.utc
    ).isoformat()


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
        "source_last_modified_at": normalize_timestamp(
            row.get("last_modified_date")
        )
    }


def save_companies(records):
    companies = {}

    for record in sorted(
        records,
        key=lambda r: (
            r["source_last_modified_at"] or "",
            r["action_date"]
        )
    ):
        uei = record["recipient_uei"]
        name = record["recipient_name"]

        if not uei or not name:
            raise ValueError(
                "Missing recipient identifier or name"
            )

        companies[uei] = {
            "uei": uei,
            "name": name,
            "normalized_name": " ".join(
                name.lower().split()
            ),
            "city": record["recipient_city"],
            "state": record["recipient_state"],
            "country": record["recipient_country"]
        }

    sql = """
        INSERT INTO companies (
            uei,
            name,
            normalized_name,
            city,
            state,
            country
        )
        SELECT
            json_extract(value, '$.uei'),
            json_extract(value, '$.name'),
            json_extract(value, '$.normalized_name'),
            json_extract(value, '$.city'),
            json_extract(value, '$.state'),
            json_extract(value, '$.country')
        FROM json_each(?)
        WHERE 1 = 1
        ON CONFLICT(uei) DO NOTHING
    """

    identifiers_sql = """
        INSERT INTO company_identifiers (
            company_id,
            identifier_type,
            identifier_value,
            source,
            verified
        )
        SELECT
            companies.id,
            'UEI',
            companies.uei,
            'usaspending',
            1
        FROM json_each(?) AS records
        CROSS JOIN companies
            ON companies.uei =
                json_extract(records.value, '$.uei')
        WHERE 1 = 1
        ON CONFLICT(
            identifier_type,
            identifier_value
        ) DO NOTHING
    """

    company_records = list(companies.values())

    for batch in batches(company_records):
        payload = json.dumps(batch)

        d1_query(sql, [payload])
        d1_query(identifiers_sql, [payload])

    print(
        f"Company records processed: "
        f"{len(company_records):,}"
    )


def save_awards(records):
    awards = {}

    for record in sorted(
        records,
        key=lambda r: (
            r["source_last_modified_at"] or "",
            r["action_date"]
        )
    ):
        awards[record["source_award_id"]] = record

    sql = """
        INSERT INTO awards (
            source,
            source_award_id,
            award_number,
            company_id,
            description,
            awarding_agency,
            awarding_subagency,
            funding_agency,
            funding_subagency,
            naics_code,
            naics_description,
            psc_code,
            psc_description,
            start_date,
            end_date,
            total_obligated_cents,
            potential_value_cents,
            source_url
        )
        SELECT
            'usaspending',
            json_extract(r.value, '$.source_award_id'),
            json_extract(r.value, '$.award_number'),
            c.id,
            json_extract(r.value, '$.award_description'),
            json_extract(r.value, '$.awarding_agency'),
            json_extract(r.value, '$.awarding_subagency'),
            json_extract(r.value, '$.funding_agency'),
            json_extract(r.value, '$.funding_subagency'),
            json_extract(r.value, '$.naics_code'),
            json_extract(r.value, '$.naics_description'),
            json_extract(r.value, '$.psc_code'),
            json_extract(r.value, '$.psc_description'),
            json_extract(r.value, '$.start_date'),
            json_extract(r.value, '$.end_date'),
            json_extract(r.value, '$.total_obligated_cents'),
            json_extract(r.value, '$.potential_value_cents'),
            'https://www.usaspending.gov/award/' ||
                json_extract(r.value, '$.source_award_id')
        FROM json_each(?) AS r
        CROSS JOIN companies AS c
            ON c.uei =
                json_extract(r.value, '$.recipient_uei')
        WHERE 1 = 1
        ON CONFLICT(source, source_award_id)
        DO NOTHING
    """

    award_records = list(awards.values())

    for batch in batches(award_records):
        d1_query(sql, [json.dumps(batch)])

    print(
        f"Award records processed: "
        f"{len(award_records):,}"
    )

def save_transactions(records):
    sql = """
        INSERT INTO transactions (
            source,
            source_transaction_id,
            award_id,
            modification_number,
            action_date,
            fiscal_year,
            fiscal_quarter,
            obligation_cents,
            description,
            awarding_agency,
            awarding_subagency,
            funding_agency,
            funding_subagency,
            performance_city,
            performance_state,
            performance_country,
            source_last_modified_at
        )
        SELECT
            'usaspending',
            json_extract(r.value, '$.source_transaction_id'),
            a.id,
            json_extract(r.value, '$.modification_number'),
            json_extract(r.value, '$.action_date'),
            json_extract(r.value, '$.fiscal_year'),
            json_extract(r.value, '$.fiscal_quarter'),
            json_extract(r.value, '$.obligation_cents'),
            json_extract(r.value, '$.description'),
            json_extract(r.value, '$.awarding_agency'),
            json_extract(r.value, '$.awarding_subagency'),
            json_extract(r.value, '$.funding_agency'),
            json_extract(r.value, '$.funding_subagency'),
            json_extract(r.value, '$.performance_city'),
            json_extract(r.value, '$.performance_state'),
            json_extract(r.value, '$.performance_country'),
            json_extract(r.value, '$.source_last_modified_at')
        FROM json_each(?) AS r
        CROSS JOIN awards AS a
            ON a.source = 'usaspending'
            AND a.source_award_id =
                json_extract(r.value, '$.source_award_id')
        WHERE 1 = 1
        ON CONFLICT(source, source_transaction_id)
        DO UPDATE SET
            award_id = excluded.award_id,
            modification_number = excluded.modification_number,
            action_date = excluded.action_date,
            fiscal_year = excluded.fiscal_year,
            fiscal_quarter = excluded.fiscal_quarter,
            obligation_cents = excluded.obligation_cents,
            description = excluded.description,
            awarding_agency = excluded.awarding_agency,
            awarding_subagency = excluded.awarding_subagency,
            funding_agency = excluded.funding_agency,
            funding_subagency = excluded.funding_subagency,
            performance_city = excluded.performance_city,
            performance_state = excluded.performance_state,
            performance_country = excluded.performance_country,
            source_last_modified_at =
                excluded.source_last_modified_at,
            updated_at = CURRENT_TIMESTAMP
        WHERE
            (
                transactions.source_last_modified_at IS NULL
                OR (
                    excluded.source_last_modified_at IS NOT NULL
                    AND julianday(excluded.source_last_modified_at)
                        >= julianday(
                            transactions.source_last_modified_at
                        )
                )
            )
            AND (
                transactions.award_id IS NOT excluded.award_id
                OR transactions.modification_number IS NOT excluded.modification_number
                OR transactions.action_date IS NOT excluded.action_date
                OR transactions.fiscal_year IS NOT excluded.fiscal_year
                OR transactions.fiscal_quarter IS NOT excluded.fiscal_quarter
                OR transactions.obligation_cents IS NOT excluded.obligation_cents
                OR transactions.description IS NOT excluded.description
                OR transactions.awarding_agency IS NOT excluded.awarding_agency
                OR transactions.awarding_subagency IS NOT excluded.awarding_subagency
                OR transactions.funding_agency IS NOT excluded.funding_agency
                OR transactions.funding_subagency IS NOT excluded.funding_subagency
                OR transactions.performance_city IS NOT excluded.performance_city
                OR transactions.performance_state IS NOT excluded.performance_state
                OR transactions.performance_country IS NOT excluded.performance_country
                OR transactions.source_last_modified_at IS NOT excluded.source_last_modified_at
            )
    """

    processed = 0

    for batch in batches(records):
        d1_query(sql, [json.dumps(batch)])

        processed += len(batch)

        print(
            f"Transactions processed: "
            f"{processed:,}/{len(records):,}"
        )


def reconcile_transactions(records):
    sql = """
        SELECT
            json_extract(r.value, '$.source_transaction_id')
                AS source_transaction_id,
            t.id AS database_id,
            t.obligation_cents AS stored_cents,
            t.action_date AS stored_date,
            a.source_award_id AS stored_award_id
        FROM json_each(?) AS r
        LEFT JOIN transactions AS t
            ON t.source = 'usaspending'
            AND t.source_transaction_id =
                json_extract(r.value, '$.source_transaction_id')
        LEFT JOIN awards AS a
            ON a.id = t.award_id
    """

    matched = 0
    missing = 0
    mismatched = 0
    stored_total = 0

    for batch in batches(records):
        expected = {
            r["source_transaction_id"]: r
            for r in batch
        }

        result = d1_query(sql, [json.dumps(batch)])

        for row in result["results"]:
            record = expected[row["source_transaction_id"]]

            if row["database_id"] is None:
                missing += 1
                print(
                    "MISSING:",
                    row["source_transaction_id"]
                )
                continue

            stored_total += row["stored_cents"]

            if (
                row["stored_cents"] != record["obligation_cents"]
                or row["stored_date"] != record["action_date"]
                or row["stored_award_id"] != record["source_award_id"]
            ):
                mismatched += 1
                print(
                    "MISMATCH:",
                    row["source_transaction_id"]
                )
            else:
                matched += 1

    expected_total = sum(
        r["obligation_cents"] for r in records
    )

    print("\n" + "=" * 60)
    print("DATABASE RECONCILIATION REPORT")
    print("=" * 60)
    print(f"Expected transactions: {len(records):,}")
    print(f"Matched transactions: {matched:,}")
    print(f"Missing transactions: {missing:,}")
    print(f"Mismatched transactions: {mismatched:,}")
    print(f"Expected obligations: {dollars(expected_total)}")
    print(f"Stored obligations: {dollars(stored_total)}")
    print(
        f"Financial difference: "
        f"{dollars(stored_total - expected_total)}"
    )

    if (
        missing
        or mismatched
        or matched != len(records)
        or stored_total != expected_total
    ):
        raise RuntimeError("Database reconciliation failed")

    print("RECONCILIATION SUCCESSFUL")
def print_d1_usage():
    print("\n" + "=" * 60)
    print("CLOUDFLARE D1 RESOURCE USAGE")
    print("=" * 60)

    reads = D1_USAGE["rows_read"]
    writes = D1_USAGE["rows_written"]
    size = D1_USAGE["database_size_bytes"]

    print(f"Successful queries: {D1_USAGE['queries']:,}")
    print(f"Rows read: {reads:,}")
    print(f"Rows written: {writes:,}")

    print(
        f"Database execution time: "
        f"{D1_USAGE['duration_ms']:,.2f} ms"
    )

    print(f"Database size: {size / 1_000_000:,.2f} MB")

    print(
        f"Free daily read allowance used by import: "
        f"{reads / 5_000_000 * 100:.2f}%"
    )

    print(
        f"Free daily write allowance used by import: "
        f"{writes / 100_000 * 100:.2f}%"
    )

    print("=" * 60)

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


    if DRY_RUN:
        print("\nDRY RUN COMPLETE")
        print("No database records were modified.")
        return
    
    if len(records) > MAX_IMPORT_TRANSACTIONS:
        raise RuntimeError(
            f"IMPORT SIZE SAFEGUARD ACTIVATED: "
            f"{len(records):,} transactions exceed "
            f"the {MAX_IMPORT_TRANSACTIONS:,} "
            f"transaction limit. "
            f"Reduce the requested date range."
        )
        
    if any(
        not r["recipient_uei"] or not r["recipient_name"]
        for r in records
    ):
        raise RuntimeError(
            "Missing required company information"
        )

    print("\nSTARTING DATABASE INGESTION")

    save_companies(records)
    save_awards(records)
    save_transactions(records)

    reconcile_transactions(records)

    print("\nBULK IMPORT COMPLETE")


    if __name__ == "__main__":
        try:
            main()
        finally:
            print_d1_usage()
