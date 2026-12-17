
import csv
import io
import json
import time
import zipfile
import urllib.request

URL = (
    "https://api.usaspending.gov/api/v2/"
    "bulk_download/awards/"
)

payload = {
    "filters": {
        "prime_award_types": ["A", "B", "C", "D"],
        "date_type": "action_date",
        "date_range": {
            "start_date": "2026-10-01",
            "end_date": "2026-10-31"
        },
        "agencies": [
            {
                "type": "awarding",
                "tier": "toptier",
                "name": "National Aeronautics and Space Administration"
            }
        ]
    },
    "file_format": "csv"
}

request = urllib.request.Request(
    URL,
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST"
)

print("Requesting NASA bulk transaction download...")

with urllib.request.urlopen(request, timeout=60) as response:
    job = json.load(response)

print(json.dumps(job, indent=2))

status_url = job["status_url"]
file_url = job["file_url"]

for attempt in range(30):
    with urllib.request.urlopen(
        status_url, timeout=30
    ) as response:
        status = json.load(response)

    print(f"Download status: {status}")

    state = status.get("status")

    if state == "finished":
        break

    if state in ("failed", "error"):
        raise RuntimeError(status)

    time.sleep(5)

else:
    raise RuntimeError("Download generation timed out")

print("Downloading ZIP archive...")

with urllib.request.urlopen(
    file_url, timeout=60
) as response:
    archive = response.read()

print(f"ZIP size: {len(archive):,} bytes")

with zipfile.ZipFile(io.BytesIO(archive)) as zipped:

    print("Archive contents:")
    print(json.dumps(zipped.namelist(), indent=2))

    for filename in zipped.namelist():

        if not filename.lower().endswith(".csv"):
            continue

        with zipped.open(filename) as raw:

            reader = csv.DictReader(
                io.TextIOWrapper(
                    raw,
                    encoding="utf-8-sig"
                )
            )

            print(f"\nFile: {filename}")

            print(f"Available columns: {len(reader.fieldnames)}")

            count = 0

            for row in reader:
                count += 1
                if row.get("award_id_piid") == "NAS1510000":
                    print(
                        "BOEING MATCH:",
                        row.get("contract_transaction_unique_key"),
                        row.get("modification_number"),
                        row.get("action_date"),
                        row.get("federal_action_obligation")
                    )

                if count == 1:
                    for key in reader.fieldnames:
                        if any(term in key for term in [
                            "parent_uei",
                            "parent_name",
                            "total_dollars",
                            "total_obligated",
                            "contract_award_type"
                        ]):
                            print(f"FIELD CHECK: {key} = {row.get(key)}")
                    print("Sample transaction:")

                    selected = {
                        key: value
                        for key, value in row.items()
                        if any(term in key.lower() for term in [
                            "transaction_unique",
                            "award_unique",
                            "obligation",
                            "potential",
                            "award_id",
                            "recipient_name",
                            "recipient_uei",
                            "parent_recipient",
                            "description",
                            "action_date",
                            "fiscal_year",
                            "modification",
                            "agency_name",
                            "sub_agency",
                            "naics",
                            "product_or_service",
                            "city_name",
                            "state_code",
                            "country_code",
                            "period_of_performance",
                            "last_modified"
                        ])
                    }

                    print(json.dumps(selected, indent=2))

            print(f"Total CSV records: {count:,}")

print("\nBulk download test successful!")
