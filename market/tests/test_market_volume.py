
import json
import time
import urllib.request
import urllib.error
from datetime import date

URL = (
    "https://api.usaspending.gov/api/v2/"
    "search/spending_by_transaction_count/"
)

BASE_FILTERS = {
    "award_type_codes": ["A", "B", "C", "D"],
    "time_period": [
        {
            "start_date": "2021-10-01",
            "end_date": date.today().isoformat(),
            "date_type": "action_date"
        }
    ]
}

SEARCHES = {
    "NASA contracts": {
        "agencies": [
            {
                "type": "awarding",
                "tier": "toptier",
                "name": "National Aeronautics and Space Administration"
            }
        ]
    },
    "Space-related manufacturing": {
        "naics_codes": {
            "require": ["336414", "336415", "336419"]
        }
    },
    "Satellite telecommunications": {
        "naics_codes": {
            "require": ["517410"]
        }
    },
    "Space R&D": {
        "psc_codes": {
            "require": ["AR"]
        }
    },
    "Space keyword matches": {
        "keywords": ["space"]
    }
}

failures = 0

for name, filters in SEARCHES.items():
    print(f"\n--- {name} ---")

    payload = {
        "filters": {
            **BASE_FILTERS,
            **filters
        }
    }

    request = urllib.request.Request(
        URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(
            request, timeout=60
        ) as response:
            data = json.loads(
                response.read().decode("utf-8")
            )

        print(json.dumps(data, indent=2))

    except urllib.error.HTTPError as error:
        failures += 1
        print(f"HTTP error: {error.code}")
        print(error.read().decode("utf-8"))

    except Exception as error:
        failures += 1
        print(f"Error: {error}")

    time.sleep(2)

print(f"\nVolume test completed. Failures: {failures}")

if failures:
    raise SystemExit(1)
