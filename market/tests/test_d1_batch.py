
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

payload = [
    {
        "sql": """
            UPDATE data_sources
            SET description = description
            WHERE source_key = ?
        """,
        "params": ["usaspending"]
    },
    {
        "sql": """
            SELECT COUNT(*) AS companies
            FROM companies
        """,
        "params": []
    },
    {
        "sql": """
            SELECT COUNT(*) AS awards
            FROM awards
        """,
        "params": []
    },
    {
        "sql": """
            SELECT COUNT(*) AS transactions
            FROM transactions
        """,
        "params": []
    }
]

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

    if len(results) != len(payload):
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
