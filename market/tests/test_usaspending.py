
import json
from datetime import date, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError

API_URL = (
    "https://api.usaspending.gov"
    "/api/v2/search/spending_by_award/"
)

today = date.today()
start_date = today - timedelta(days=365)

payload = {
    "filters": {
        "award_type_codes": ["A", "B", "C", "D"],
        "time_period": [
            {
                "start_date": start_date.isoformat(),
                "end_date": today.isoformat()
            }
        ],
        "naics_codes": [
            "336414",
            "336415",
            "336419",
            "517410"
        ]
    },
    "fields": [
        "Award ID",
        "Recipient Name",
        "Recipient UEI",
        "Award Amount",
        "Description",
        "Awarding Agency",
        "Awarding Sub Agency",
        "Start Date",
        "End Date",
        "NAICS",
        "PSC",
        "generated_internal_id"
    ],
    "page": 1,
    "limit": 10,
    "sort": "Award Amount",
    "order": "desc",
    "subawards": False
}

request = Request(
    API_URL,
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "SpaceHeadlinesBot/1.0"
    },
    method="POST"
)

print("Connecting to USAspending.gov...")

try:
    with urlopen(request, timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))

except HTTPError as error:
    print(f"API error: {error.code}")
    print(error.read().decode("utf-8"))
    raise

results = data.get("results", [])

print("API connection successful.")
print(f"Records returned: {len(results)}")
print(json.dumps(results, indent=2))
print("Pagination:")
print(json.dumps(data.get("page_metadata", {}), indent=2))
