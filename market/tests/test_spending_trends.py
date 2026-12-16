
import json
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

API_URL = (
    "https://api.usaspending.gov"
    "/api/v2/search/spending_over_time/"
)

BASE_FILTERS = {
    "award_type_codes": ["A", "B", "C", "D"],
    "time_period": [
        {
            "start_date": "2021-10-01",
            "end_date": "2026-09-30",
            "date_type": "action_date"
        }
    ]
}

MARKET_SEGMENTS = {
    "NASA Contract Obligations": {
        "agencies": [
            {
                "type": "awarding",
                "tier": "toptier",
                "name": "National Aeronautics and Space Administration"
            }
        ]
    },
    "Satellite Telecommunications": {
        "naics_codes": {
            "require": ["517410"]
        }
    },
    "Space Domain Awareness": {
        "keywords": ["space domain awareness"]
    },
    "Missile Warning and Tracking": {
        "keywords": ["missile warning"]
    },
    "Space Mobility and Logistics": {
        "keywords": ["on-orbit servicing"]
    },
    "Positioning Navigation and Timing": {
        "keywords": ["positioning navigation and timing"]
    }
}


def get_spending(filters):
    payload = {
        "group": "fiscal_year",
        "spending_level": "transactions",
        "filters": {**BASE_FILTERS, **filters}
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

    with urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


for segment, filters in MARKET_SEGMENTS.items():
    print("\n" + "=" * 60)
    print(segment.upper())
    print("=" * 60)

    try:
        data = get_spending(filters)
        results = data.get("results", [])
        previous = None

        for result in results:
            year = result["time_period"]["fiscal_year"]
            amount = result["aggregated_amount"]

            growth = ""
            if previous is not None and previous > 0:
                change = (amount - previous) / previous * 100
                growth = f" | YoY: {change:+.2f}%"

            print(f"FY{year}: ${amount:,.2f}{growth}")
            previous = amount

        if not results:
            print("No matching records.")

        if data.get("messages"):
            print("API messages:", data["messages"])

    except HTTPError as error:
        print(f"API error: {error.code}")
        print(error.read().decode("utf-8"))

    except Exception as error:
        print(f"Error: {error}")

    time.sleep(2)

print("\nHistorical spending test complete.")
