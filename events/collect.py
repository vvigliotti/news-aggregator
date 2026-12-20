"""Public space event calendars. Fail closed per source; retain last good data."""
import argparse
import json
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qsl
from urllib.request import Request, urlopen

from lxml import html

HERE = Path(__file__).resolve().parent
FD_URL = "https://sscfrontdoor.experience.crmforce.mil/SSCFrontDoor/s/events"
SW_URL = "https://spacewerx.us/spacewerx-events/"
CC_URL = "https://catalystcampus.org/wp-json/tribe/events/v1/events?per_page=50"
ISAC_URL = "https://spaceisac.org/events"
SYM_URL = "https://www.spacefoundation.org/events/space-symposium/"
NASA_URL = "https://www.nasa.gov/smallsat-institute/upcoming-conferences-and-events/"
UA = "SpaceHeadlines-Events/1.0 (public event listings; spaceheadlines.com)"
MAX_BYTES = 6_000_000
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
US_DATE = rf"{MONTH}\s+\d{{1,2}},\s+\d{{4}}"


def fetch(url):
    req = Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json"})
    with urlopen(req, timeout=30) as response:
        data = response.read(MAX_BYTES + 1)
        if response.status != 200 or len(data) > MAX_BYTES:
            raise ValueError("Unexpected response or size")
        return data


def clean(value):
    return " ".join(str(value or "").split())


def class_nodes(node, cls):
    return node.xpath(".//*[contains(concat(' ', normalize-space(@class), ' '), $cls)]",
                      cls=" " + cls + " ")


def parse_us(value):
    return datetime.strptime(clean(value).title(), "%B %d, %Y").date()


def parse_range(value):
    match = re.search(rf"({MONTH})\s+(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}}),?\s+(\d{{4}})", value, re.I)
    if not match:
        raise ValueError("Explicit event date range not found")
    month, first, last, year = match.groups()
    return parse_us(f"{month} {first}, {year}"), parse_us(f"{month} {last}, {year}")


def event(title, start, end, location, url, source, organizations=None):
    title, location = clean(title), clean(location)
    parsed = urlparse(url)
    if not title or parsed.scheme != "https" or not parsed.netloc or end and end < start:
        raise ValueError("Invalid event title, link or dates")
    text = title.lower()
    if "webinar" in text or "virtual" in text:
        kind = "Webinar"
    elif "industry day" in text or "industry engagement" in text or "velocity:" in text:
        kind = "Industry day"
    elif any(w in text for w in ("conference", "symposium", "summit", "space week", "satshow")):
        kind = "Conference"
    elif "workshop" in text:
        kind = "Workshop"
    elif "forum" in text or "networking" in text:
        kind = "Networking / forum"
    else:
        kind = "Industry event"
    fmt = "Virtual" if re.search(r"\b(virtual|online|webinar)\b", location, re.I) else ("In person" if location else "Unspecified")
    if "virtual" in location.lower() and "in-person" in location.lower():
        fmt = "Hybrid"
    return {"title": title[:300], "start_date": start.isoformat(), "end_date": end.isoformat() if end else None,
            "location": location[:240], "format": fmt, "category": kind, "url": url,
            "source": source, "organizations": clean(organizations)[:350]}


def parse_frontdoor_card(title, lines, href):
    dates = next((x for x in lines if x.startswith("Dates:")), "")
    match = re.search(rf"({US_DATE}).*?\bto\s+({US_DATE})", dates, re.I)
    if not match:
        raise ValueError("Front Door event dates not recognized")
    start, end = map(parse_us, match.groups())
    # Multi-month notices and living requirements documents aren't calendar events.
    if (end - start).days > 30:
        return None
    location = next((x.removeprefix("Location:").strip() for x in lines if x.startswith("Location:")), "")
    agencies = next((x.removeprefix("Government Organizations:").strip() for x in lines if x.startswith("Government Organizations:")), "")
    target = urljoin(FD_URL, href)
    if urlparse(target).hostname != urlparse(FD_URL).hostname or "/s/events/" not in urlparse(target).path:
        raise ValueError("Unexpected Front Door event URL")
    return event(title, start, end, location, target, "USSF Front Door", agencies)


def frontdoor():
    from playwright.sync_api import sync_playwright
    result = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(timezone_id="America/Chicago")
            reply = page.goto(FD_URL, wait_until="domcontentloaded", timeout=45000)
            if reply is None or reply.status != 200:
                raise ValueError("Front Door page unavailable")
            page.locator("h2").filter(has_text=re.compile(r"^(Upcoming|Past) Events$")).first.wait_for(timeout=45000)
            for _ in range(10):
                upcoming = page.get_by_role("heading", name="Upcoming Events", exact=True)
                past = page.get_by_role("heading", name="Past Events", exact=True)
                if not upcoming.count():
                    if past.count():
                        return result
                    raise ValueError("No recognized event list")
                cards = upcoming.locator("..").locator("[data-id='events-item']")
                if not cards.count():
                    raise ValueError("Upcoming events have no recognized cards")
                for card in cards.all():
                    link = card.locator("a[href*='/s/events/']").first
                    title = clean(link.inner_text())
                    lines = [clean(x) for x in card.locator("p").all_inner_texts()]
                    entry = parse_frontdoor_card(title, lines, link.get_attribute("href"))
                    if entry:
                        result.append(entry)
                next_page = page.get_by_role("button", name="Next Page")
                if past.count() or not next_page.count() or not next_page.is_enabled():
                    return result
                old = cards.first.inner_text()
                next_page.click(timeout=10000)
                page.wait_for_function(
                    "(old) => { const h = [...document.querySelectorAll('h2')].find(x => x.textContent.trim() === 'Upcoming Events'); "
                    "const c = h?.parentElement.querySelector('[data-id=events-item]'); return c && c.innerText !== old || "
                    "(!h && [...document.querySelectorAll('h2')].some(x => x.textContent.trim() === 'Past Events')); }",
                    arg=old, timeout=30000)
            raise ValueError("Front Door page limit reached; refusing partial replacement")
        finally:
            browser.close()


def parse_spacewerx(data):
    doc = html.fromstring(data)
    records = class_nodes(doc, "afw-events-table")
    if not records:
        raise ValueError("SpaceWERX event structure not recognized")
    if any(int(x) > 1 for x in doc.xpath("//*[@data-query-element-id='ceebkl']/@data-max-pages")):
        raise ValueError("SpaceWERX has additional pages; review collector")
    results = []
    for row in records:
        dates = class_nodes(row, "piecal_day_number")
        links = row.xpath(".//h3/a[@href]")
        if len(dates) != 1 or len(links) != 1:
            raise ValueError("SpaceWERX malformed card")
        start = date.fromisoformat(clean(dates[0].text_content())[:10])
        loc = class_nodes(row, "brxe-aalsqo")
        location = clean(loc[0].text_content()) if loc else ""
        # This list has start dates only. Do not invent an end date.
        results.append(event(links[0].text_content(), start, None, location,
                             urljoin(SW_URL, links[0].get("href")), "SpaceWERX"))
    return results


def spacewerx():
    return parse_spacewerx(fetch(SW_URL))


def parse_catalyst(payload):
    results = []
    if not isinstance(payload.get("events"), list) or not isinstance(payload.get("total"), int):
        raise ValueError("Catalyst calendar API format changed")
    if payload["total"] != len(payload["events"]):
        raise ValueError("Catalyst calendar response incomplete")
    for item in payload["events"]:
        title = clean(html.fromstring("<div>" + item["title"] + "</div>").text_content())
        venue = item.get("venue") or {}
        if not isinstance(venue, dict):
            venue = {}
        location = ", ".join(clean(venue.get(k)) for k in ("venue", "city", "state") if venue.get(k))
        if item.get("virtual_event") is True:
            location = (location + " / Virtual") if location else "Virtual"
        results.append(event(title, date.fromisoformat(item["start_date"][:10]),
                             date.fromisoformat(item["end_date"][:10]), location,
                             item["url"], "Catalyst Campus"))
    return results


def catalyst():
    return parse_catalyst(json.loads(fetch(CC_URL)))


def parse_isac(data):
    doc = html.fromstring(data)
    sections = doc.xpath("//*[@id='next']")
    if len(sections) != 1:
        raise ValueError("Space ISAC summit not recognized")
    section = sections[0]
    title = clean(section.xpath(".//h2")[0].text_content())
    start, end = section.xpath(".//*[@data-start and @data-end]")[0].get("data-start"), section.xpath(".//*[@data-start and @data-end]")[0].get("data-end")
    location = clean(class_nodes(section, "voss-date-place")[0].text_content())
    return [event(title, date.fromisoformat(start[:10]), date.fromisoformat(end[:10]) - timedelta(days=1),
                  location, ISAC_URL, "Space ISAC")]


def isac():
    return parse_isac(fetch(ISAC_URL))


def symposium():
    doc = html.fromstring(fetch(SYM_URL))
    date_headings = [clean(x.text_content()) for x in doc.xpath("//h2")]
    start, end = next((parse_range(x) for x in date_headings if re.fullmatch(rf"{MONTH}\s+\d{{1,2}}\s*[-–—]\s*\d{{1,2}},?\s+\d{{4}}", x, re.I)))
    location = next(x for x in date_headings if "Colorado Springs" in x)
    return [event("Space Symposium", start, end, location, SYM_URL, "Space Foundation")]


def parse_nasa_dates(value):
    """Parse explicit US calendar dates, including cross-month ranges."""
    value = clean(value)
    def month_number(name):
        for fmt in ("%B", "%b"):
            try:
                return datetime.strptime(name.title().rstrip("."), fmt).month
            except ValueError:
                pass
        raise ValueError(f"Unrecognized month: {name}")

    match = re.fullmatch(
        r"([A-Za-z]+)\.?\s+(\d{1,2})(?:,\s*(\d{4}))?\s*[-–—]\s*"
        r"(?:([A-Za-z]+)\.?\s+)?(\d{1,2}),\s*(\d{4})", value)
    if match:
        m1, d1, y1, m2, d2, y2 = match.groups()
        first_month = month_number(m1)
        last_month = month_number(m2) if m2 else first_month
        end_year = int(y2)
        start_year = int(y1) if y1 else end_year - int(first_month > last_month)
        start = date(start_year, first_month, int(d1))
        end = date(end_year, last_month, int(d2))
        if not 0 <= (end - start).days <= 30:
            raise ValueError("Unexpected NASA date range")
        return start, end
    match = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{1,2}),\s*(\d{4})", value)
    if match:
        month, day, year = match.groups()
        start = date(int(year), month_number(month), int(day))
        return start, start
    raise ValueError(f"NASA event dates not recognized: {value}")


def parse_nasa(data):
    doc = html.fromstring(data)
    rows = class_nodes(doc, "featured-link-list-row")
    if not rows:
        raise ValueError("NASA event structure not recognized")
    events = []
    for row in rows:
        headings = row.xpath(".//h2")
        details = row.xpath(".//p")
        links = row.xpath(".//a[@href]")
        if len(headings) != 1 or len(details) != 1 or len(links) != 1:
            raise ValueError("NASA event row malformed")
        dates, sep, location = clean(details[0].text_content()).partition("|")
        if not sep:
            raise ValueError("NASA event date/location delimiter not found")
        start, end = parse_nasa_dates(dates)
        events.append(event(headings[0].text_content(), start, end, location,
                            urljoin(NASA_URL, links[0].get("href")), "NASA S3VI"))
    return events


def nasa():
    return parse_nasa(fetch(NASA_URL))


SOURCES = {
    "SpaceWERX": spacewerx,
    "Catalyst Campus": catalyst,
    "Space ISAC": isac,
    "Space Foundation": symposium,
    "USSF Front Door": frontdoor,
    "NASA S3VI": nasa,
}


def normalized_text(text):
    text = "".join(c for c in unicodedata.normalize("NFKD", text).lower()
                   if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.replace("&", " and ")).strip()


def normalized_title(title, start_date):
    title = normalized_text(title)
    year = start_date[:4]
    title = re.sub(r"^\d{1,3}(?:st|nd|rd|th)\s+(?:annual\s+)?", "", title)
    title = re.sub(rf"^{year}\s+|\s+{year}$", "", title)
    title = re.sub(r"^\d{1,3}(?:st|nd|rd|th)\s+(?:annual\s+)?", "", title)
    title = re.sub(r"\bsmallsats?\b", "small satellite", title)
    return title


def normalized_url(url):
    parsed = urlparse(url)
    query = tuple(sorted((k, v) for k, v in parse_qsl(parsed.query)
                         if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")))
    return (parsed.hostname.removeprefix("www."), parsed.path.rstrip("/"), query)


def is_duplicate(a, b):
    if a["start_date"] != b["start_date"]:
        return False
    x = normalized_title(a["title"], a["start_date"])
    y = normalized_title(b["title"], b["start_date"])
    if not x or not y:
        return False
    if x == y:
        return True
    # Near-identical titles require an independent link or location match.
    # A shared listing URL alone is insufficient: it can contain multiple events.
    loc_a, loc_b = normalized_text(a["location"]), normalized_text(b["location"])
    same_location = bool(loc_a and loc_b and (loc_a == loc_b or
                         (len(loc_a.split()) >= 2 and loc_a in loc_b) or
                         (len(loc_b.split()) >= 2 and loc_b in loc_a)))
    same_link = normalized_url(a["url"]) == normalized_url(b["url"])
    return (same_location or same_link) and SequenceMatcher(None, x, y, autojunk=False).ratio() >= .94


def merge_sources(states, today):
    combined = []
    # Prefer fresh data, then organizer sources over the NASA aggregated list.
    ordered = sorted(states, key=lambda name: (
        states[name].get("status") != "ok",
        list(SOURCES).index(name) if name in SOURCES else len(SOURCES),
    ))
    for name in ordered:
        for entry in states[name].get("events", []):
            end = date.fromisoformat(entry.get("end_date") or entry["start_date"])
            if end < today:
                continue
            link = {"name": name, "url": entry["url"]}
            current = next((x for x in combined if is_duplicate(x, entry)), None)
            if current is None:
                combined.append(dict(entry, sources=[link]))
            else:
                if link not in current["sources"]:
                    current["sources"].append(link)
                if not current.get("end_date") and entry.get("end_date"):
                    current["end_date"] = entry["end_date"]
                if not current.get("location") and entry.get("location"):
                    current["location"] = entry["location"]
                    current["format"] = entry["format"]
                if not current.get("organizations") and entry.get("organizations"):
                    current["organizations"] = entry["organizations"]
    return sorted(combined, key=lambda x: (x["start_date"], x["title"].lower()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=HERE / "upcoming.json")
    p.add_argument("--source", choices=list(SOURCES), help="Test just one source")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    now = datetime.now(timezone.utc)
    today = now.date()
    previous = {}
    if args.output.exists():
        previous = json.loads(args.output.read_text()).get("source_state", {})
    states = dict(previous)
    success = 0
    for name, loader in SOURCES.items():
        if args.source and name != args.source:
            continue
        try:
            events = loader()
            states[name] = {"status": "ok", "last_success": now.isoformat(),
                            "events": [e for e in events if date.fromisoformat(e.get("end_date") or e["start_date"]) >= today]}
            success += 1
            print(f"{name}: {len(states[name]['events'])} upcoming events", flush=True)
        except Exception as exc:
            retained = previous.get(name, {})
            states[name] = {"status": "stale" if retained.get("last_success") else "unavailable",
                            "last_success": retained.get("last_success"), "events": retained.get("events", [])}
            print(f"{name}: FAILED ({type(exc).__name__}); retaining prior data", flush=True)
    if not success:
        raise SystemExit("Every requested source failed; existing snapshot unchanged.")
    events = merge_sources(states, today)
    # Retain source records for rechecks, removing expired records on successful refresh.
    for state in states.values():
        state["events"] = [e for e in state.get("events", []) if date.fromisoformat(e.get("end_date") or e["start_date"]) >= today]
    snapshot = {"version": 1, "generated_at": now.isoformat(), "events": events, "source_state": states}
    print(f"Validated {len(events)} distinct upcoming events.")
    for e in events:
        print(f"{e['start_date']} | {e['title']} | {e['location']} | {e['source']}")
    if args.dry_run:
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, args.output)


if __name__ == "__main__":
    main()
