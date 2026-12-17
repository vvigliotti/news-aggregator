
import os
import json
import urllib.request
from datetime import date
from decimal import Decimal

USA_BASE = "https://api.usaspending.gov/api/v2"

CF_ACCOUNT = os.environ["CF_MARKET_ACCOUNT_ID"]
CF_DATABASE = os.environ["CF_MARKET_DATABASE_ID"]
CF_TOKEN = os.environ["CF_MARKET_API_TOKEN"]

D1_URL = (
    f"https://api.cloudflare.com/client/v4/accounts/"
    f"{CF_ACCOUNT}/d1/database/{CF_DATABASE}/query"
)

PILOT_AWARD = "CONT_AWD_NAS1510000_8000_-NONE-_-NONE-"


def request_json(url, payload=None, headers=None):
    request_headers = {
        "Accept": "application/json"
    }

    if headers:
        request_headers.update(headers)

    body = None

    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        url,
        data=body,
        headers=request_headers
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(
            response.read().decode("utf-8"),
            parse_float=Decimal
        )


def d1_query(sql, params=None):
    data = request_json(
        D1_URL,
        {
            "sql": sql,
            "params": params or []
        },
        {
            "Authorization": f"Bearer {CF_TOKEN}"
        }
    )

    if not data.get("success"):
        raise RuntimeError(data.get("errors"))

    result = data["result"][0]

    if not result.get("success"):
        raise RuntimeError("D1 query failed")

    return result


def to_cents(value):
    if value is None:
        return None

    return int(Decimal(str(value)) * 100)


def fiscal_period(action_date):
    action = date.fromisoformat(action_date)

    year = action.year + (1 if action.month >= 10 else 0)
    quarter = ((action.month - 10) % 12) // 3 + 1

    return year, quarter


def fetch_award(award_id):
    return request_json(
        f"{USA_BASE}/awards/{award_id}/"
    )


def fetch_transactions(award_id, limit=10):
    data = request_json(
        f"{USA_BASE}/transactions/",
        {
            "award_id": award_id,
            "page": 1,
            "limit": limit,
            "sort": "action_date",
            "order": "desc"
        }
    )

    return data["results"]


def save_company(recipient):
    name = recipient["recipient_name"]
    uei = recipient["recipient_uei"]
    location = recipient.get("location") or {}

    if not uei:
        raise RuntimeError("Recipient UEI is missing")

    d1_query(
        """
        INSERT INTO companies
        (uei, name, normalized_name, city, state, country)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(uei) DO UPDATE SET
            name = excluded.name,
            normalized_name = excluded.normalized_name,
            city = excluded.city,
            state = excluded.state,
            country = excluded.country,
            updated_at = CURRENT_TIMESTAMP
        """,
        [
            uei,
            name,
            " ".join(name.lower().split()),
            location.get("city_name"),
            location.get("state_code"),
            location.get("location_country_code")
        ]
    )

    result = d1_query(
        "SELECT id FROM companies WHERE uei = ?",
        [uei]
    )

    company_id = result["results"][0]["id"]

    d1_query(
        """
        INSERT OR IGNORE INTO company_identifiers
        (company_id, identifier_type, identifier_value,
         source, verified)
        VALUES (?, 'UEI', ?, 'usaspending', 1)
        """,
        [company_id, uei]
    )

    return company_id


def agency_name(award, field, level):
    agency = award.get(field) or {}
    tier = agency.get(level) or {}

    return tier.get("name")


def save_award(award, company_id):
    source_id = award["generated_unique_award_id"]

    naics = (
        (award.get("naics_hierarchy") or {})
        .get("base_code") or {}
    )

    psc = (
        (award.get("psc_hierarchy") or {})
        .get("base_code") or {}
    )

    period = award.get("period_of_performance") or {}

    d1_query(
        """
        INSERT INTO awards (
            source, source_award_id, award_number,
            company_id, description, award_type,
            awarding_agency, awarding_subagency,
            funding_agency, funding_subagency,
            naics_code, naics_description,
            psc_code, psc_description,
            start_date, end_date,
            total_obligated_cents, potential_value_cents,
            source_url
        )
        VALUES (
            'usaspending', ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        ON CONFLICT(source, source_award_id) DO UPDATE SET
            company_id = excluded.company_id,
            description = excluded.description,
            award_type = excluded.award_type,
            awarding_agency = excluded.awarding_agency,
            awarding_subagency = excluded.awarding_subagency,
            funding_agency = excluded.funding_agency,
            funding_subagency = excluded.funding_subagency,
            naics_code = excluded.naics_code,
            naics_description = excluded.naics_description,
            psc_code = excluded.psc_code,
            psc_description = excluded.psc_description,
            start_date = excluded.start_date,
            end_date = excluded.end_date,
            total_obligated_cents = excluded.total_obligated_cents,
            potential_value_cents = excluded.potential_value_cents,
            updated_at = CURRENT_TIMESTAMP
        """,
        [
            source_id,
            award.get("piid"),
            company_id,
            award.get("description"),
            award.get("type"),
            agency_name(award, "awarding_agency", "toptier_agency"),
            agency_name(award, "awarding_agency", "subtier_agency"),
            agency_name(award, "funding_agency", "toptier_agency"),
            agency_name(award, "funding_agency", "subtier_agency"),
            naics.get("code"),
            naics.get("description"),
            psc.get("code"),
            psc.get("description"),
            period.get("start_date"),
            period.get("end_date"),
            to_cents(award.get("total_obligation")),
            to_cents(award.get("base_and_all_options")),
            f"https://www.usaspending.gov/award/{source_id}"
        ]
    )

    result = d1_query(
        """
        SELECT id FROM awards
        WHERE source = 'usaspending'
        AND source_award_id = ?
        """,
        [source_id]
    )

    return result["results"][0]["id"]


def save_transaction(transaction, award_id):
    action_date = transaction["action_date"]
    year, quarter = fiscal_period(action_date)

    cents = to_cents(
        transaction.get("federal_action_obligation")
    )

    if cents is None:
        raise RuntimeError("Missing transaction obligation")

    d1_query(
        """
        INSERT INTO transactions (
            source, source_transaction_id, award_id,
            modification_number, action_date,
            fiscal_year, fiscal_quarter,
            obligation_cents, description
        )
        VALUES ('usaspending', ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source, source_transaction_id)
        DO UPDATE SET
            award_id = excluded.award_id,
            modification_number = excluded.modification_number,
            action_date = excluded.action_date,
            fiscal_year = excluded.fiscal_year,
            fiscal_quarter = excluded.fiscal_quarter,
            obligation_cents = excluded.obligation_cents,
            description = excluded.description,
            updated_at = CURRENT_TIMESTAMP
        """,
        [
            transaction["id"],
            award_id,
            transaction.get("modification_number"),
            action_date,
            year,
            quarter,
            cents,
            transaction.get("description")
        ]
    )


def run_pilot():
    print("Starting USAspending pilot import...")

    award = fetch_award(PILOT_AWARD)
    transactions = fetch_transactions(PILOT_AWARD, limit=100)

    if not transactions:
        raise RuntimeError("No transactions returned")

    company_id = save_company(award["recipient"])
    print(f"Company saved: {company_id}")

    award_id = save_award(award, company_id)
    print(f"Award saved: {award_id}")

    for transaction in transactions:
        save_transaction(transaction, award_id)

    print(f"Transactions processed: {len(transactions)}")

    result = d1_query(
        """
        SELECT
            (SELECT COUNT(*) FROM companies) AS companies,
            (SELECT COUNT(*) FROM awards) AS awards,
            (SELECT COUNT(*) FROM transactions) AS transactions,
            (SELECT SUM(obligation_cents)
             FROM transactions) AS net_obligation_cents
        """
    )

    print(json.dumps(result["results"], indent=2))
    print("Pilot import successful!")


if __name__ == "__main__":
    run_pilot()
