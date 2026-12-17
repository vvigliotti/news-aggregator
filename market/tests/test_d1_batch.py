
import os
import json
import urllib.request
import urllib.error

account = os.environ["CF_MARKET_ACCOUNT_ID"]
database = os.environ["CF_MARKET_DATABASE_ID"]
token = os.environ["CF_MARKET_API_TOKEN"]

url = (
    f"https://api.cloudflare.com/client/v4/accounts/"
    f"{account}/d1/database/{database}/query"
)



payload = {
    "sql": """
        INSERT INTO transactions (
            source,
            source_transaction_id,
            award_id,
            modification_number,
            action_date,
            fiscal_year,
            fiscal_quarter,
            obligation_cents,
            description
        )
        SELECT
            source,
            source_transaction_id,
            award_id,
            modification_number,
            action_date,
            fiscal_year,
            fiscal_quarter,
            obligation_cents,
            description
        FROM transactions
        WHERE source = ?
        ORDER BY id
        LIMIT 5
        ON CONFLICT(source, source_transaction_id)
        DO UPDATE SET
            obligation_cents = excluded.obligation_cents
        RETURNING id, source_transaction_id, obligation_cents
    """,
    "params": ["usaspending"]
}



request = urllib.request.Request(
    url,
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    },
    method="POST"
)

print("Testing Cloudflare D1 batch execution...")

try:
    with urllib.request.urlopen(
        request, timeout=60
    ) as response:
        data = json.load(response)

    if not data.get("success"):
        raise RuntimeError(data.get("errors"))

    results = data.get("result", [])

    if len(results) != 1:        
        raise RuntimeError("Unexpected result count")

    for index, result in enumerate(results, 1):
        if not result.get("success"):
            raise RuntimeError(result)

        print(f"Statement {index}: SUCCESS")
        print(json.dumps(result.get("results"), indent=2))

    print("\nD1 batch execution successful!")

except urllib.error.HTTPError as error:
    print(f"HTTP error: {error.code}")
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
