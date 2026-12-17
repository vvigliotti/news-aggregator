
import json
import urllib.request
import urllib.error
from datetime import date
from decimal import Decimal

URL = "https://api.usaspending.gov/api/v2/transactions/"

payload = {
    "award_id": "CONT_AWD_NAS1510000_8000_-NONE-_-NONE-",
    "page": 1,
    "limit": 10,
    "sort": "action_date",
    "order": "desc"
}

request = urllib.request.Request(
    URL,
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST"
)

print("Testing USAspending transaction retrieval...")

try:
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(
            response.read().decode("utf-8"),
            parse_float=Decimal
        )

    transactions = data.get("results", [])

    print(f"Transactions retrieved: {len(transactions)}")
    print("Pagination:")
    print(json.dumps(data.get("page_metadata"), indent=2))

    if not transactions:
        raise RuntimeError("No transactions returned")

    print("\nRaw transaction sample:")
    print(json.dumps(transactions[0], indent=2, default=str))

    print("\nNormalized transactions:")

    for transaction in transactions:
        action_date = date.fromisoformat(
            transaction["action_date"]
        )

        fiscal_year = action_date.year + (
            1 if action_date.month >= 10 else 0
        )

        fiscal_quarter = (
            (action_date.month - 10) % 12
        ) // 3 + 1

        amount = transaction.get(
            "federal_action_obligation"
        )

        cents = (
            int(Decimal(str(amount)) * 100)
            if amount is not None else None
        )

        normalized = {
            "source_transaction_id": transaction["id"],
            "modification_number": transaction.get(
                "modification_number"
            ),
            "action_date": action_date.isoformat(),
            "fiscal_year": fiscal_year,
            "fiscal_quarter": fiscal_quarter,
            "obligation_cents": cents,
            "description": transaction.get("description")
        }

        print(json.dumps(normalized, indent=2))

    print("\nTransaction retrieval successful!")

except urllib.error.HTTPError as error:
    print(f"HTTP error: {error.code}")
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
