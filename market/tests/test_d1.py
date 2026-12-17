
import os
import json
import urllib.request
import urllib.error

account_id = os.environ["CF_MARKET_ACCOUNT_ID"]
database_id = os.environ["CF_MARKET_DATABASE_ID"]
api_token = os.environ["CF_MARKET_API_TOKEN"]

url = (
    f"https://api.cloudflare.com/client/v4/accounts/"
    f"{account_id}/d1/database/{database_id}/query"
)

sql = """
SELECT
    (SELECT COUNT(*) FROM mission_areas) AS mission_areas,
    (SELECT COUNT(*) FROM capabilities) AS capabilities,
    (SELECT COUNT(*) FROM mission_capabilities) AS relationships,
    (SELECT COUNT(*) FROM data_sources) AS data_sources,
    (SELECT COUNT(*) FROM companies) AS companies,
    (SELECT COUNT(*) FROM awards) AS awards,
    (SELECT COUNT(*) FROM transactions) AS transactions;
"""

request = urllib.request.Request(
    url,
    data=json.dumps({"sql": sql}).encode("utf-8"),
    headers={
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json"
    },
    method="POST"
)

print("Testing Cloudflare D1 connection...")

try:
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data.get("success"):
        raise RuntimeError(data.get("errors"))

    result = data["result"][0]

    if not result.get("success"):
        raise RuntimeError("D1 query failed")

    print("Cloudflare D1 connection successful!")
    print(json.dumps(result["results"], indent=2))

    print("Testing Cloudflare D1 write access...")

    write_sql = """
    UPDATE data_sources
    SET last_attempt_at = CURRENT_TIMESTAMP
    WHERE source_key = 'usaspending';
    """

    write_request = urllib.request.Request(
        url,
        data=json.dumps({"sql": write_sql}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json"
        },
        method="POST"
    )

    with urllib.request.urlopen(write_request, timeout=30) as response:
        write_data = json.loads(response.read().decode("utf-8"))

    if not write_data.get("success"):
        raise RuntimeError(write_data.get("errors"))

    write_result = write_data["result"][0]

    if not write_result.get("success"):
        raise RuntimeError("D1 write test failed")

    changes = write_result.get("meta", {}).get("changes", 0)

    if changes != 1:
        raise RuntimeError(f"Expected 1 updated row, got {changes}")

    print("Cloudflare D1 write access successful!")
    print(f"Rows updated: {changes}")


except urllib.error.HTTPError as error:
    print(f"HTTP error: {error.code}")
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
