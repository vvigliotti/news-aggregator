import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import urlopen

path = Path("public_stats.json")
now = datetime.now(timezone.utc)


def validate(data):
    keys = ("views", "users", "events", "updated")

    if not isinstance(data, dict) or set(data) != set(keys):
        raise ValueError("Unexpected statistics fields")

    if not all(
        type(data[k]) is int and data[k] >= 0
        for k in keys[:3]
    ):
        raise ValueError("Invalid statistics")

    stamp = datetime.fromisoformat(
        data["updated"].replace("Z", "+00:00")
    )

    if stamp.tzinfo is None or stamp > now + timedelta(minutes=5):
        raise ValueError("Invalid snapshot timestamp")

    return stamp


previous = None

try:
    previous = validate(
        json.loads(path.read_text(encoding="utf-8"))
    )
except Exception:
    pass

if previous and now - previous < timedelta(hours=1):
    print("Public statistics cache is current.")

else:
    try:
        with urlopen(
            os.environ["PUBLIC_STATS_URL"],
            timeout=12
        ) as response:
            body = response.read(4097)

        if len(body) > 4096:
            raise ValueError("Oversized response")

        stats = json.loads(body)
        stamp = validate(stats)

        if previous and stamp <= previous:
            print("No newer statistics available.")

        elif now - stamp > timedelta(hours=6):
            print("Statistics snapshot is delayed; keeping existing data.")

        else:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(stats, indent=2) + "\n",
                encoding="utf-8"
            )
            tmp.replace(path)

            print("Public statistics updated.")

    except Exception as exc:
        print(
            f"Statistics refresh skipped ({type(exc).__name__}); "
            "headlines unaffected."
        )
