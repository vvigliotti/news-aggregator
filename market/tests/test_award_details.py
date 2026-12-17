
import json
import urllib.request
import urllib.error

AWARD_ID = "CONT_AWD_NAS1510000_8000_-NONE-_-NONE-"

url = (
    "https://api.usaspending.gov/api/v2/awards/"
    f"{AWARD_ID}/"
)

print("Retrieving USAspending award details...")

request = urllib.request.Request(
    url,
    headers={"Accept": "application/json"}
)

try:
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))
    
    print("RECIPIENT DETAILS:")
    print(json.dumps(data.get("recipient"), indent=2))
    raise SystemExit(0)

    print("Available top-level fields:")
    print(json.dumps(list(data.keys()), indent=2))

    fields = [
        "recipient",
        "awarding_agency",
        "funding_agency",
        "period_of_performance",
        "naics_hierarchy",
        "psc_hierarchy",
        "place_of_performance"
    ]

    for field in fields:
        print(f"\n{field}:")
        print(json.dumps(data.get(field), indent=2))

    print("\nAward details retrieval successful!")

except urllib.error.HTTPError as error:
    print(f"HTTP error: {error.code}")
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
