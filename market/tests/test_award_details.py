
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

    print(json.dumps(data, indent=2))
    print("\nAward details retrieval successful!")

except urllib.error.HTTPError as error:
    print(f"HTTP error: {error.code}")
    print(error.read().decode("utf-8"))
    raise SystemExit(1)
