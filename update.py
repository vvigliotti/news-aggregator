import feedparser
import re
from datetime import datetime, timezone, timedelta
from time import mktime
from random import randint
import os
import html as html_lib
from google import genai

# NEW: stdlib for API call (no YAML changes needed)
import json
from urllib.request import urlopen, Request
from urllib.parse import urlencode

# FEED SOURCES
feeds = {
    # 📰 Top Media
    "SpaceNews": "https://spacenews.com/feed/",
    "Breaking Defense": "https://breakingdefense.com/feed/",
    "Air & Space Forces": "https://www.airandspaceforces.com/feed/",
    "Payload": "https://payloadspace.com/feed",

    # 🛰️ Government & Military
    "USSF – Headlines": "https://www.spaceforce.mil/DesktopModules/ArticleCS/RSS.ashx?ContentType=1&Site=1060&Category=23812&isdashboardselected=0&max=20",
    "USSF – Field News": "https://www.spaceforce.mil/DesktopModules/ArticleCS/RSS.ashx?ContentType=1&Site=1060&Category=23813&isdashboardselected=0&max=20",
    "USSF – Units":     "https://www.spaceforce.mil/DesktopModules/ArticleCS/RSS.ashx?ContentType=1&Site=1060&Category=23814&isdashboardselected=0&max=20",
    "NASA News Releases": "https://www.nasa.gov/news-release/feed/",
    "NASA Breaking News": "https://www.nasa.gov/rss/dyn/breaking_news.rss",
    "DARPA News": "https://www.darpa.mil/rss",
    "NOAA Space Weather": "https://www.swpc.noaa.gov/news/rss.xml",

    # 🔬 Scientific & Commercial
    "Phys.org - Space": "https://phys.org/rss-feed/space-news/",
    "Space.com": "https://www.space.com/feeds/all",
    "Ars Technica – Space": "https://feeds.arstechnica.com/arstechnica/space",
    "NASA Tech Briefs": "https://www.techbriefs.com/rss-feeds",

    # 📰 Other Media
    "Defense News - Space": "https://www.defensenews.com/arc/outboundfeeds/rss/category/space/?outputType=xml",
    "NASA Watch": "https://nasawatch.com/feed/",
}

# HOMEPAGE LINKS FOR SOURCES
source_links = {
    # 📰 Top Media
    "SpaceNews": "https://spacenews.com",
    "Breaking Defense": "https://breakingdefense.com",
    "Air & Space Forces": "https://www.airandspaceforces.com",
    "Payload": "https://payloadspace.com",

    # 🛰️ Government & Military
    "USSF – Headlines": "https://www.spaceforce.mil/News",
    "USSF – Field News": "https://www.spaceforce.mil/News/Field-News",
    "USSF – Units": "https://www.spaceforce.mil/News/Space-Force-Units",
    "NASA News Releases": "https://www.nasa.gov/news-release/",
    "NASA Breaking News": "https://www.nasa.gov/news/releases/latest/index.html",
    "DARPA News": "https://www.darpa.mil/news",
    "NOAA Space Weather": "https://www.swpc.noaa.gov/news",

    # 🔬 Scientific & Commercial
    "Phys.org - Space": "https://phys.org/space-news/",
    "Space.com": "https://www.space.com/news",
    "Ars Technica – Space": "https://arstechnica.com/science/space/",
    "NASA Tech Briefs": "https://www.techbriefs.com/component/content/category/34-ntb/news/space",

    # 📰 Other Media
    "Defense News - Space": "https://www.defensenews.com/space/",
    "NASA Watch": "https://nasawatch.com/",
}

# ---------- TEMPLATED IMAGE SELECTION (NO SCRAPING) ----------
IMAGE_DIR = "images/"
IMAGE_MAP = {
    "default": IMAGE_DIR + "HeadlineLogo.png",
    "breaking": IMAGE_DIR + "breaking.png",
    "government": IMAGE_DIR + "government.png",
    "launch": IMAGE_DIR + "launch.png",
    "satellite": IMAGE_DIR + "satellite.png",
    "science": IMAGE_DIR + "science.png",
}

# keyword sets (case-insensitive). order = priority
PATTERNS = {
    "breaking": re.compile(r"\b(breaking|urgent|alert)\b", re.I),
    "government": re.compile(
        r"\b(ussf|space\s*force|air\s*force|secretary\s+of|dod|department\s+of\s+defense|government|military|guardian[s]?)\b",
        re.I,
    ),
    "launch": re.compile(r"\b(launch|launched|rocket|spacex|blue\s*origin|booster|falcon|starship)\b", re.I),
    "satellite": re.compile(r"\b(satellite|payload|constellation|satcom|earth\s*observation)\b", re.I),
    "science": re.compile(r"\b(science|scientist|discovered|discovery|nasa|research|telescope|observatory)\b", re.I),
}

# source “hints” if the title is ambiguous
SOURCE_HINTS = {
    "government": re.compile(r"(USSF|Space Force|Air & Space Forces|Defense News|Breaking Defense|DARPA)", re.I),
    "science": re.compile(r"(NASA|Phys\.org|Tech Briefs|Ars Technica)", re.I),
}

def pick_image_for(title: str, source: str) -> str:
    t = title or ""
    s = source or ""
    # 1) keyword priority
    for key in ["breaking", "government", "launch", "satellite", "science"]:
        if PATTERNS[key].search(t):
            return IMAGE_MAP[key]
    # 2) source hints
    for key in ["government", "science"]:
        if SOURCE_HINTS[key].search(source):
            return IMAGE_MAP[key]
    # 3) default
    return IMAGE_MAP["default"]
# -------------------------------------------------------------

# NEW: Upcoming Launches fetcher (Launch Library 2 – The Space Devs)
def fetch_upcoming_launches(limit=8, days_ahead=7):
    base = "https://ll.thespacedevs.com/2.2.0/launch/upcoming/"
    params = {
        "limit": limit,
        "hide_recent_previous": "true",
        "ordering": "window_start",
    }
    url = base + "?" + urlencode(params)
    req = Request(url, headers={"User-Agent": "SpaceHeadlinesBot/1.0"})
    with urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=days_ahead)

    launches = []
    for L in data.get("results", []):
        start = L.get("window_start")
        dt = None
        if start:
            try:
                dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
            except Exception:
                dt = None
        if not dt or dt > cutoff:
            continue

        name = L.get("name") or "TBD"
        when = dt.strftime("%b %d, %Y %H:%M UTC") if dt else "TBD"
        provider = (L.get("launch_service_provider") or {}).get("name") or "—"
        pad = ((L.get("pad") or {}).get("name") or "—")
        loc = ((L.get("pad") or {}).get("location") or {}).get("name") or ""

        launches.append({
            "name": name,
            "when": when,
            "provider": provider,
            "pad": pad,
            "loc": loc
        })

    return launches[:limit]


# ============================================================
# SAM.GOV — SPACE ACQUISITION WATCH
# Pulls targeted agency/title searches, then applies a broad
# space relevance filter. Results are cached between API pulls.
# ============================================================

SAM_CACHE_FILE = "sam_opportunities.json"
SAM_CACHE_HOURS = 24
SAM_API_PAGE_LIMIT = 1000

# Narrow SAM.gov before local keyword scoring. Each dictionary becomes one
# API request. Targeted organization searches prevent space opportunities
# from being crowded out by the newest government-wide notices.
SAM_TARGETED_SEARCHES = [
    {"organizationName": "Department of the Air Force"},
    {"organizationName": "National Aeronautics and Space Administration"},
    {"organizationName": "Missile Defense Agency"},
    {"organizationName": "National Oceanic and Atmospheric Administration"},
    {"organizationName": "Defense Advanced Research Projects Agency"},
    # Broad safety-net search for space notices posted by other agencies.
    {"title": "space"},
]

SAM_INCLUDE_TERMS = [
    # Core space terms
    "space", "space force", "united states space force", "ussf",
    "space systems command", "ssc", "space development agency", "sda",
    "space rapid capabilities office", "space rco", "spoc", "starcom",
    "space training and readiness command", "space operations command",
    "space systems integration office", "commercial space office",
    "spacewerx", "afwerx", "space safari", "national space defense center",
    "combined space operations center", "cspoc", "nsdc",

    # Vehicles, launch, ranges, and on-orbit systems
    "satellite", "satellites", "spacecraft", "space vehicle", "space vehicles",
    "orbital", "orbit", "on-orbit", "in-space", "cislunar", "lunar",
    "launch", "launch vehicle", "launch vehicles", "launch services",
    "rocket", "booster", "upper stage", "reentry", "re-entry",
    "range operations", "spaceport", "payload", "payload integration",
    "rideshare", "hosted payload", "satellite bus", "space bus",
    "small satellite", "smallsat", "cubesat", "cube sat",
    "constellation", "proliferated architecture", "proliferated warfighter",
    "pws a", "pws-a", "tracking layer", "transport layer", "custody layer",
    "tranche 0", "tranche 1", "tranche 2", "tranche 3",

    # Mission areas
    "space domain awareness", "space situational awareness", "sda mission",
    "space surveillance", "space object tracking", "space traffic management",
    "space traffic coordination", "space battle management", "space control",
    "counterspace", "counter-space", "orbital warfare", "space superiority",
    "missile warning", "missile tracking", "missile defense",
    "hypersonic tracking", "tracking sensor", "overhead persistent infrared",
    "opir", "sbirs", "next-gen opir", "next generation opir",
    "weather satellite", "space weather", "environmental monitoring",
    "remote sensing", "earth observation", "geospatial intelligence",
    "electro-optical", "electro optical", "infrared", "eo/ir", "eo-ir",
    "synthetic aperture radar", "sar", "radio frequency", "rf sensing",
    "signals intelligence", "sigint", "persistent surveillance",

    # Communications, networking, cyber, and C2
    "satcom", "satellite communications", "military satellite communications",
    "milsatcom", "protected communications", "protected tactical satcom",
    "wideband communications", "narrowband communications", "tactical satcom",
    "commercial satcom", "commercial satellite communications",
    "laser communications", "optical communications", "optical crosslink",
    "crosslink", "cross-link", "inter-satellite link", "inter satellite link",
    "mesh network", "space data transport", "space networking",
    "ground segment", "ground system", "ground station", "ground terminal",
    "satellite terminal", "user terminal", "gateway", "telemetry tracking and command",
    "telemetry, tracking and command", "tt&c", "ttc", "mission control",
    "command and control", "c2", "battle management command and control",
    "bmc2", "c3", "c4isr", "space c2", "space command and control",
    "enterprise ground services", "egs", "unified data library", "udl",
    "space cyber", "satellite cyber", "cybersecurity for space",

    # PNT and timing
    "positioning navigation timing", "positioning, navigation and timing",
    "positioning navigation and timing", "pnt", "gps", "global positioning system",
    "navigation warfare", "navwar", "alternative pnt", "assured pnt",
    "resilient pnt", "timing synchronization", "precision timing",

    # Space technology and engineering
    "propulsion", "electric propulsion", "chemical propulsion", "ion propulsion",
    "hall thruster", "thruster", "space power", "solar array", "solar arrays",
    "radiation hardened", "radiation-hardened", "rad hard", "space qualified",
    "space-qualified", "flight qualified", "flight-qualified", "space grade",
    "space-grade", "space electronics", "space microelectronics",
    "space sensor", "space sensors", "star tracker", "reaction wheel",
    "attitude determination", "attitude control", "guidance navigation and control",
    "gn&c", "gnc", "thermal control", "space materials", "space environment",
    "vacuum testing", "thermal vacuum", "tvac", "vibration testing",
    "radiation testing", "space test", "space experimentation",
    "on-orbit servicing", "in-space servicing", "satellite servicing",
    "refueling", "orbital transfer vehicle", "space tug", "debris removal",
    "space logistics", "in-space manufacturing", "space-based", "space based",

    # Civil/science and named organizations/programs
    "nasa", "noaa", "darpa", "afrl", "air force research laboratory",
    "national reconnaissance office", "nro", "national geospatial-intelligence agency",
    "nga", "missile defense agency", "mda", "space telescope", "observatory",
    "planetary", "asteroid", "comet", "mars", "moon", "lunar surface",
    "deep space", "earth science", "heliophysics", "astrophysics",
    "human spaceflight", "crew vehicle", "commercial crew", "artemis",
    "gateway program", "international space station", "iss",

    # Acquisition language that often appears in relevant notices
    "space architecture", "space enterprise", "space capability",
    "space mission", "space systems", "space system", "space technology",
    "space acquisition", "space launch", "space communications",
    "space data", "space operations", "space research", "space science",
    "orbital services", "satellite services", "satellite operations",
]

SAM_AGENCY_TERMS = [
    "department of the air force", "united states air force", "air force",
    "united states space force", "space force", "space systems command",
    "space development agency", "space rapid capabilities office",
    "national aeronautics and space administration", "nasa",
    "air force research laboratory", "afrl", "missile defense agency",
    "national reconnaissance office", "defense advanced research projects agency",
    "darpa", "national oceanic and atmospheric administration", "noaa",
    "national geospatial-intelligence agency", "space operations command",
    "space training and readiness command",
]

SAM_EXCLUDE_TERMS = [
    "janitorial", "custodial", "grounds maintenance", "landscaping", "lawn care",
    "snow removal", "plumbing", "office furniture", "food service", "pest control",
    "roof repair", "roof replacement", "flooring", "parking lot", "trash removal",
    "waste removal", "building maintenance", "hvac maintenance", "security guard services",
    "lodging", "hotel rooms", "catering", "laundry service", "dining facility",
    "fire alarm inspection", "elevator maintenance", "portable toilets",
]


def load_sam_cache():
    """Load previously saved SAM.gov opportunities."""
    try:
        with open(SAM_CACHE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        if isinstance(data, dict):
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {}


def sam_cache_is_fresh(cache):
    """Return True when the SAM.gov cache is within the configured age."""
    fetched_at = cache.get("fetched_at")
    if not fetched_at:
        return False
    try:
        fetched_time = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
        age = datetime.now(timezone.utc) - fetched_time
        return age < timedelta(hours=SAM_CACHE_HOURS)
    except (TypeError, ValueError):
        return False


def save_sam_cache(opportunities):
    """Save normalized SAM.gov opportunities for later workflow runs."""
    data = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "opportunities": opportunities,
    }
    temporary_file = SAM_CACHE_FILE + ".tmp"
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)
    os.replace(temporary_file, SAM_CACHE_FILE)


def get_sam_searchable_text(opportunity):
    """Combine available SAM.gov fields for relevance scoring."""
    fields = [
        opportunity.get("title"),
        opportunity.get("fullParentPathName"),
        opportunity.get("department"),
        opportunity.get("subtier"),
        opportunity.get("subTier"),
        opportunity.get("office"),
        opportunity.get("description"),
        opportunity.get("solicitationNumber"),
        opportunity.get("naicsCode"),
        opportunity.get("classificationCode"),
    ]
    return " ".join(str(value) for value in fields if value).lower()


def score_sam_opportunity(opportunity):
    """Score an opportunity based on broad space relevance."""
    searchable_text = get_sam_searchable_text(opportunity)

    if any(term in searchable_text for term in SAM_EXCLUDE_TERMS):
        return -100

    score = 0

    for term in SAM_INCLUDE_TERMS:
        if term in searchable_text:
            score += 3

    for term in SAM_AGENCY_TERMS:
        if term in searchable_text:
            score += 4

    # Strong, unambiguous signals receive extra weight.
    strong_signals = [
        "space force", "space systems command", "space development agency",
        "satellite", "spacecraft", "orbital", "space domain awareness",
        "missile warning", "missile tracking", "satcom", "launch vehicle",
        "national aeronautics and space administration", "nasa",
    ]
    for signal in strong_signals:
        if signal in searchable_text:
            score += 4

    return score


def normalize_sam_opportunity(opportunity):
    """Convert the SAM.gov response into fields used by the webpage."""
    title = opportunity.get("title") or "Untitled opportunity"
    agency = (
        opportunity.get("fullParentPathName")
        or opportunity.get("department")
        or opportunity.get("subtier")
        or opportunity.get("subTier")
        or "Federal agency"
    )
    response_deadline = (
        opportunity.get("responseDeadLine")
        or opportunity.get("reponseDeadLine")
    )
    link = opportunity.get("uiLink") or opportunity.get("additionalInfoLink")
    notice_id = opportunity.get("noticeId")

    if not link and notice_id:
        link = "https://sam.gov/opp/" + str(notice_id) + "/view"
    if not link:
        link = "https://sam.gov/search/?index=opp"

    return {
        "notice_id": notice_id,
        "title": title,
        "agency": agency,
        "posted_date": opportunity.get("postedDate"),
        "response_deadline": response_deadline,
        "notice_type": opportunity.get("type") or "Opportunity",
        "solicitation_number": opportunity.get("solicitationNumber"),
        "naics_code": opportunity.get("naicsCode"),
        "link": link,
        "relevance_score": score_sam_opportunity(opportunity),
    }


def fetch_sam_search(api_key, posted_from, posted_to, search_params):
    """Run one targeted SAM.gov search and return its raw records."""
    params = {
        "api_key": api_key,
        "postedFrom": posted_from.strftime("%m/%d/%Y"),
        "postedTo": posted_to.strftime("%m/%d/%Y"),
        "limit": SAM_API_PAGE_LIMIT,
        "offset": 0,
        **search_params,
    }

    url = "https://api.sam.gov/opportunities/v2/search?" + urlencode(params)
    request = Request(
        url,
        headers={
            "User-Agent": "SpaceHeadlinesBot/1.0",
            "Accept": "application/json",
        },
    )

    with urlopen(request, timeout=45) as response:
        data = json.loads(response.read().decode("utf-8"))

    records = data.get("opportunitiesData", [])
    label = ", ".join(f"{key}={value}" for key, value in search_params.items())
    print(f"ℹ️ SAM.gov targeted search ({label}) returned {len(records)} records.")
    return records


def fetch_sam_opportunities(limit=8):
    """Fetch and merge targeted, recent space-related SAM.gov opportunities."""
    api_key = os.environ.get("SAM_API_KEY")
    if not api_key:
        raise RuntimeError("SAM_API_KEY is missing.")

    today = datetime.now(timezone.utc).date()
    posted_from = today - timedelta(days=45)

    raw_opportunities = []
    successful_searches = 0

    for search_params in SAM_TARGETED_SEARCHES:
        try:
            raw_opportunities.extend(
                fetch_sam_search(api_key, posted_from, today, search_params)
            )
            successful_searches += 1
        except Exception as error:
            label = ", ".join(
                f"{key}={value}" for key, value in search_params.items()
            )
            print(f"⚠️ SAM.gov targeted search failed ({label}): {error}")

    if successful_searches == 0:
        raise RuntimeError("All targeted SAM.gov searches failed.")

    # Deduplicate raw results before relevance scoring.
    unique_raw = []
    seen_raw = set()
    for opportunity in raw_opportunities:
        unique_key = opportunity.get("noticeId") or (
            opportunity.get("solicitationNumber"), opportunity.get("title")
        )
        if unique_key in seen_raw:
            continue
        seen_raw.add(unique_key)
        unique_raw.append(opportunity)

    scored_opportunities = []

    for opportunity in unique_raw:
        score = score_sam_opportunity(opportunity)

        # Require at least one actual space-related mission or technology term.
        # Agency affiliation alone must not make an unrelated notice qualify.
        searchable_text = get_sam_searchable_text(opportunity)

        agency_only_terms = {
            "department of the air force",
            "united states air force",
            "air force",
            "national aeronautics and space administration",
            "nasa",
            "air force research laboratory",
            "afrl",
            "missile defense agency",
            "mda",
            "defense advanced research projects agency",
            "darpa",
            "national oceanic and atmospheric administration",
            "noaa",
            "national reconnaissance office",
            "nro",
            "national geospatial-intelligence agency",
            "nga",
        }

        has_space_subject_match = any(
            term in searchable_text
            for term in SAM_INCLUDE_TERMS
            if term not in agency_only_terms
        )

        if not has_space_subject_match:
            continue

        normalized = normalize_sam_opportunity(opportunity)
        normalized["relevance_score"] = score
        scored_opportunities.append(normalized)

    scored_opportunities.sort(
        key=lambda item: (
            item.get("relevance_score", 0),
            item.get("posted_date") or "",
        ),
        reverse=True,
    )

    print(
        f"✅ SAM.gov merged {len(unique_raw)} unique targeted records; "
        f"{len(scored_opportunities)} passed the expanded space filter."
    )

    return scored_opportunities[:limit]


def get_sam_opportunities(limit=8):
    """
    Use cached opportunities when fresh. If a new API request fails OR returns
    zero relevant records, preserve and display the previous non-empty cache.
    """
    cache = load_sam_cache()
    cached_opportunities = cache.get("opportunities", [])

    if sam_cache_is_fresh(cache) and cached_opportunities:
        print("ℹ️ Reusing cached SAM.gov opportunities.")
        return cached_opportunities[:limit]

    try:
        opportunities = fetch_sam_opportunities(limit=limit)

        if opportunities:
            save_sam_cache(opportunities)
            return opportunities

        # A valid API response with zero matches is not an error, but it should
        # never erase previously displayed opportunities.
        print("⚠️ No new space-relevant SAM.gov records found.")
        if cached_opportunities:
            print("ℹ️ Preserving the previous non-empty SAM.gov cache.")
            return cached_opportunities[:limit]
        return []

    except Exception as error:
        print(f"⚠️ SAM.gov update failed: {error}")
        if cached_opportunities:
            print("ℹ️ Using the previous SAM.gov cache.")
            return cached_opportunities[:limit]
        return []


def format_sam_date(value):
    """Convert SAM.gov date values into readable dates."""
    if not value:
        return "Not listed"

    date_formats = [
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d",
        "%m/%d/%Y",
    ]
    normalized_value = str(value).replace("Z", "+0000")
    normalized_value = normalized_value.replace("+00:00", "+0000")

    for date_format in date_formats:
        try:
            parsed_date = datetime.strptime(normalized_value, date_format)
            return parsed_date.strftime("%b %d, %Y")
        except ValueError:
            continue
    return str(value)


def format_sam_agency(value):
    """Shorten SAM.gov's long agency hierarchy for display."""
    if not value:
        return "Federal agency"

    parts = [part.strip() for part in str(value).split(".") if part.strip()]
    agency = parts[-1] if parts else str(value).strip()

    if agency.isupper():
        agency = agency.title()

    replacements = {
        "Nasa": "NASA", "Noaa": "NOAA", "Darpa": "DARPA",
        "Ussf": "USSF", "Usaf": "USAF", "Afrl": "AFRL",
        "Dod": "DoD", "Ssc": "SSC", "Sda": "SDA",
    }
    for old, new in replacements.items():
        agency = re.sub(rf"\b{re.escape(old)}\b", new, agency, flags=re.I)
    return agency

# ============================================================
# END SAM.GOV — SPACE ACQUISITION WATCH


# CONVERT TIMESTAMP TO "Xh ago" or "Xm ago"
def get_age_string(timestamp):
    now = datetime.now(timezone.utc)
    delta = now - timestamp
    minutes = int(delta.total_seconds() / 60)
    if minutes < 1:
        return "just now"
    elif minutes < 60:
        return f"about {minutes}m ago"
    elif minutes < 1440:
        hours = minutes // 60
        return f"about {hours}h ago"
    else:
        days = minutes // 1440
        return f"about {days}d ago"

# ⏱️ Allow articles from the past 48 hours
cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
all_items = []

# PARSE EACH FEED
for source, url in feeds.items():
    parsed = feedparser.parse(url)
    for entry in parsed.entries:
        pub = entry.get("published_parsed") or entry.get("updated_parsed")
        if not pub:
            continue
        timestamp = datetime.fromtimestamp(mktime(pub), tz=timezone.utc)
        if timestamp < cutoff:
            continue

        all_items.append({
            "source": source,
            "title": entry.title,
            "link": entry.link,
            "timestamp": timestamp,
            # 👇 image chosen purely from keywords/source (no scraping)
            "image": pick_image_for(entry.title, source),
            "age": get_age_string(timestamp)
        })

# SORT + SELECT
latest = sorted(all_items, key=lambda x: x["timestamp"], reverse=True)
top_story = latest[0] if latest else None
remaining = latest[1:] if len(latest) > 1 else []

# ============================================================
# AI DAILY SUMMARY — GEMINI
# Generates at most one new summary per UTC calendar day.
# If Gemini fails, headlines continue updating normally.
# ============================================================

SUMMARY_CACHE_FILE = "daily_summary.json"
SUMMARY_MODEL = "gemini-3.6-flash"

def load_summary_cache():
    """Load the most recently saved daily summary."""
    try:
        with open(SUMMARY_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, dict):
            return data

    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass

    return {}


def save_summary_cache(summary_date, summary_text, article_count):
    """Overwrite the same cache file instead of creating daily files."""
    data = {
        "date": summary_date,
        "summary": summary_text,
        "article_count": article_count
    }

    temporary_file = SUMMARY_CACHE_FILE + ".tmp"

    with open(temporary_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    os.replace(temporary_file, SUMMARY_CACHE_FILE)


def generate_daily_summary(items):
    """Generate a briefing using the most recent collected headlines."""
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    # Limit the request so it stays small, fast, and inexpensive.
    selected_items = items[:80]

    headline_lines = []

    for number, item in enumerate(selected_items, start=1):
        headline_lines.append(
            f'{number}. [{item["source"]}] {item["title"]}'
        )

    headline_text = "\n".join(headline_lines)

    prompt = f"""
You are the editor of SpaceHeadlines.com.

Using only the supplied headlines, write a concise daily space-news
briefing for a general but informed audience.

Requirements:

- Write a single paragraph.
- Begin with the day's most significant development.
- Prioritize the most important stories instead of trying to mention every headline.
- Cover military, civil government, commercial, launch, science, and international developments when supported by the provided content.
- Combine duplicate or closely related stories into a single concise summary.
- Do not invent facts, context, or details beyond the provided headlines and launch schedule.
- Write in the style of the Associated Press or Reuters using concise, factual, objective language.
- Avoid sensationalism, speculation, or opinion.
- Clearly distinguish proposed policies from enacted policies, announced contracts from completed work, planned missions from completed missions, partnerships from operational deployments, and preliminary research from established findings.
- Use the upcoming launch schedule to highlight a notable event readers should watch next, unless a scheduled launch is itself one of the day's most significant stories.
- Do not include URLs.
- Do not use bullet points or markdown headings in the generated briefing.
- Do not mention being an AI or reference these instructions.
- End with one brief sentence highlighting a notable upcoming event or development to watch.
- Keep the entire briefing under 325 words.

Collected headlines:

{headline_text}
""".strip()

    client = genai.Client(api_key=api_key)

    response = client.models.generate_content(
        model=SUMMARY_MODEL,
        contents=prompt
    )

    summary_text = (response.text or "").strip()

    if not summary_text:
        raise RuntimeError("Gemini returned an empty summary.")

    return summary_text, len(selected_items)


def build_summary_html(summary_text, summary_date):
    """Safely turn the summary text into an HTML section."""
    paragraphs = [
        paragraph.strip()
        for paragraph in re.split(r"\n\s*\n", summary_text)
        if paragraph.strip()
    ]
    
    paragraphs_html = "\n".join(
        f'<p style="margin:0;">{html_lib.escape(paragraph)}</p>'
        for paragraph in paragraphs
    )

    try:
        displayed_date = datetime.strptime(
            summary_date,
            "%Y-%m-%d"
        ).strftime("%B %d, %Y")
    except ValueError:
        displayed_date = summary_date

    return f'''
<section style="
    max-width:900px;
    margin:30px auto;
    padding:24px;
    background:#f8f9fb;
    border:1px solid #d9e2ec;
    border-left:6px solid #1f4e79;
    border-radius:8px;
    text-align:center;
">

<div style="
    font-size:12px;
    font-weight:bold;
    color:#666;
    letter-spacing:2px;
">
AI DAILY BRIEFING
</div>

<h2 style="margin:8px 0 5px 0; color:#222;">
Today in Space
</h2>

<div style="
    color:#777;
    margin-bottom:18px;
">
{displayed_date}
</div>

<div style="
    text-align:left;
    line-height:1.7;
    font-size:17px;
    color:#222;
">
{paragraphs_html}
</div>

<hr style="margin:20px 0;">

<div style="
    font-size:12px;
    color:#777;
">
AI-generated summary of today's collected headlines. Read the original articles below for complete reporting.
</div>

</section>
'''


today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
summary_cache = load_summary_cache()

cached_date = summary_cache.get("date")
cached_summary = summary_cache.get("summary", "").strip()

# Gemini is called only when today's summary is not already cached.
if cached_date != today_utc and latest:
    try:
        new_summary, summarized_article_count = generate_daily_summary(latest)

        save_summary_cache(
            today_utc,
            new_summary,
            summarized_article_count
        )

        cached_date = today_utc
        cached_summary = new_summary

        print(
            f"✅ Gemini summary generated from "
            f"{summarized_article_count} headlines."
        )

    except Exception as error:
        # This does not stop the normal headline update.
        print(f"⚠️ Gemini summary skipped: {error}")

elif cached_date == today_utc:
    print("ℹ️ Today's Gemini summary already exists. Reusing it.")


daily_summary_html = ""

if cached_summary:
    daily_summary_html = build_summary_html(
        cached_summary,
        cached_date
    )

# ============================================================
# END AI DAILY SUMMARY
# ============================================================

# ORGANIZE BY SOURCE
sources = {}
for item in remaining:
    sources.setdefault(item["source"], []).append(item)

# 🔁 Top image (already selected by picker)
fallback_image = IMAGE_MAP["default"]
image_url = top_story["image"] if (top_story and top_story["image"]) else fallback_image

# ⏱️ Recent class = < 2 hours
is_recent = (datetime.now(timezone.utc) - top_story["timestamp"]).total_seconds() < 7200 if top_story else False
top_class = "recent" if is_recent else ""

# 📌 Top Story Block
top_html = ""
if top_story:
    top_html = f'''
<div class="top-story {top_class}" style="text-align: center;">
  <a href="{top_story["link"]}" target="_blank" style="display: inline-block;">
    <img src="{image_url}" alt="Top image"
         style="display: block; max-width: 720px; width: 100%; height: auto; max-height: 300px; object-fit: cover; border-radius: 6px;">
  </a>
  <div style="margin-top: 0.5rem;">
    <a href="{top_story["link"]}" target="_blank" style="text-decoration: none;">
      {top_story["title"]}
    </a>
  </div>
  <div class="source">{top_story["source"]} – {top_story["age"]}</div>
</div>
'''

# NEW: fetch upcoming launches (safe fail)
try:
    upcoming_launches = fetch_upcoming_launches(
        limit=8,
        days_ahead=7
    )
except Exception as error:
    print(f"⚠️ Upcoming launches skipped: {error}")
    upcoming_launches = []


# NEW: fetch SAM.gov space opportunities
sam_opportunities = get_sam_opportunities(limit=8)

# 📚 Section Columns
sections = ['<div class="columns">']
for source in feeds.keys():
    if source in sources:
        source_url = source_links.get(source, "#")
        section_html = f'<div class="column"><div class="section"><h2><a href="{source_url}" target="_blank">{source}</a></h2>'
        for a in sources[source][:8]:
            is_recent = (datetime.now(timezone.utc) - a["timestamp"]).total_seconds() < 7200
            recent_class = "recent" if is_recent else ""
            section_html += f'''
            <div class="headline {recent_class}">
              <a href="{a["link"]}" target="_blank">{a["title"]}</a>
              <span>({a["age"]})</span>
            </div>
            '''
        section_html += '</div></div>'
        sections.append(section_html)

# NEW: Append right-most column for Upcoming Launches
if upcoming_launches:
    rows = []

    for l in upcoming_launches:
        rows.append(f'''
        <div class="headline">
          <strong>{l["when"]}</strong> — {l["name"]}
          <div class="source" style="margin-top:2px;">
            {l["provider"]} • {l["pad"]}{(" — " + l["loc"]) if l["loc"] else ""}
          </div>
        </div>
        ''')

    credit = '''
    <div class="source" style="margin-top:6px;">
      Data:
      <a href="https://thespacedevs.com/"
         target="_blank"
         rel="noopener noreferrer">
        Launch Library 2 (The Space Devs)
      </a>
    </div>
    '''

    launches_column_html = f'''
    <div class="column">
      <div class="section">
        <h2>
          <a href="https://thespacedevs.com/"
             target="_blank"
             rel="noopener noreferrer">
            Upcoming Launches (next 7 days)
          </a>
        </h2>

        {''.join(rows)}
        {credit}
      </div>
    </div>
    '''

    sections.append(launches_column_html)

# NEW: Append Space Acquisition Watch column
if sam_opportunities:
    sam_rows = []

    for opportunity in sam_opportunities:
        safe_title = html_lib.escape(
            opportunity.get("title") or "Untitled opportunity"
        )

        short_agency = format_sam_agency(
            opportunity.get("agency")
        )

        safe_agency = html_lib.escape(short_agency)

        safe_notice_type = html_lib.escape(
            opportunity.get("notice_type") or "Opportunity"
        )

        safe_link = html_lib.escape(
            opportunity.get("link")
            or "https://sam.gov/search/?index=opp",
            quote=True,
        )

        safe_deadline = html_lib.escape(
            format_sam_date(
                opportunity.get("response_deadline")
            )
        )

        solicitation_number = opportunity.get(
            "solicitation_number"
        )

        metadata_parts = [
            safe_agency,
            safe_notice_type,
            f"Due: {safe_deadline}",
        ]

        if solicitation_number:
            metadata_parts.append(
                "Solicitation: "
                + html_lib.escape(
                    str(solicitation_number)
                )
            )

        metadata_html = " • ".join(metadata_parts)

        sam_rows.append(f'''
        <div class="headline">
          <a href="{safe_link}"
             target="_blank"
             rel="noopener noreferrer">
            {safe_title}
          </a>
          <span>({metadata_html})</span>
        </div>
        ''')

    sam_credit = '''
    <div class="source" style="margin-top:8px;">
      Source:
      <a href="https://sam.gov/search/?index=opp"
         target="_blank"
         rel="noopener noreferrer">
        SAM.gov
      </a>.
      Verify all requirements and deadlines in the official notice.
    </div>
    '''

    sam_column_html = f'''
    <div class="column">
      <div class="section">
        <h2>
          <a href="https://sam.gov/search/?index=opp"
             target="_blank"
             rel="noopener noreferrer">
            Space Acquisition Watch
          </a>
        </h2>

        {''.join(sam_rows)}
        {sam_credit}
      </div>
    </div>
    '''

    sections.append(sam_column_html)

sections.append('</div>')

# 🔧 Inject into index.html
with open("index.html", "r", encoding="utf-8") as f:
    html = f.read()

# --- Safe SEO title + description insert (invisible to visitors) ---

import re

# 1️⃣ Set tab title
title_text = "Space Headlines: Breaking Space News, NASA, Space Force & Launches"

# Ensure <head> exists
if "</head>" not in html:
    html = "<head>\n</head>\n" + html

# Replace existing <title> or insert new one before </head>
if re.search(r"<title\b[^>]*>.*?</title>", html, flags=re.I | re.S):
    html = re.sub(
        r"<title\b[^>]*>.*?</title>",
        f"<title>{title_text}</title>",
        html,
        count=1,
        flags=re.I | re.S
    )
else:
    html = html.replace("</head>", f"<title>{title_text}</title>\n</head>", 1)

# 2️⃣ Add meta description if missing
meta_desc = (
    "Space Headlines delivers real-time space news, NASA and Space Force updates, rocket launches, satellites, "
    "astronomy, and commercial space stories — refreshed every 5 minutes."
)
if '<meta name="description"' not in html:
    html = html.replace(
        "</head>",
        f'<meta name="description" content="{meta_desc}">\n</head>',
        1
    )

# --- end SEO insert ---


# ---------------- SAFE HEAD + GA + SEO (NON-DESTRUCTIVE) ----------------
def _ensure_head(doc: str) -> str:
    """Guarantee a <head>...</head> exists so inserts never leak into visible body."""
    if "</head>" in doc:
        return doc
    # If a <head ...> exists but not closed, close it before <body> or at end
    if "<head" in doc and "</head>" not in doc:
        body_i = doc.find("<body")
        return (doc[:body_i] + "</head>\n" + doc[body_i:]) if body_i != -1 else (doc + "\n</head>")
    # No head at all: create it before <body> or prepend
    body_i = doc.find("<body")
    head_block = "<head>\n</head>\n"
    return (doc[:body_i] + head_block + doc[body_i:]) if body_i != -1 else (head_block + doc)

def _has_tag(doc: str, pattern: str) -> bool:
    return re.search(pattern, doc, flags=re.I | re.S) is not None

def _insert_before_head_close(doc: str, block: str) -> str:
    return doc.replace("</head>", block + "\n</head>", 1)

html = _ensure_head(html)

# --- GA (add once, head-only) ---
GA_ID = "G-F0ZJXSLFMH"
ga_snippet = f"""
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id={GA_ID}"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', '{GA_ID}');
</script>
"""
if GA_ID not in html:
    html = _insert_before_head_close(html, ga_snippet)
# --- end GA ---

# --- SEO (non-destructive: only add if missing; never duplicates) ---
def ensure_seo_non_destructive(doc: str) -> str:
    site_url = "https://spaceheadlines.com/"
    title_text = "Space Headlines: Breaking Space News, NASA, Space Force & Launches"
    description = (
        "Space news aggregator with upcoming launches, Space Force & NASA updates, "
        "rockets, satellites, astronomy, commercial space—refreshed every 5 minutes."
    )[:158]
    og_image = site_url.rstrip("/") + "/images/HeadlineLogo.png"

    # 1) title
    if not _has_tag(doc, r"<title\b[^>]*>.*?</title>"):
        doc = _insert_before_head_close(doc, f"<title>{title_text}</title>")

    # 2) meta description
    if not _has_tag(doc, r'<meta\s+name=["\']description["\']'):
        doc = _insert_before_head_close(doc, f'<meta name="description" content="{description}" />')

    # 2.5) google site verification
    if not _has_tag(doc, r'<meta\s+name=["\']google-site-verification["\']'):
        doc = _insert_before_head_close(
            doc,
            '<meta name="google-site-verification" content="p8rg-XOJM-gk3dIX2qP7DyD_ouNpPLKp933vq11RdME" />'
        )
    
    # 3) canonical
    if not _has_tag(doc, r'<link\s+rel=["\']canonical["\']'):
        doc = _insert_before_head_close(doc, f'<link rel="canonical" href="{site_url}" />')

    # 4) robots
    if not _has_tag(doc, r'<meta\s+name=["\']robots["\']'):
        doc = _insert_before_head_close(doc, '<meta name="robots" content="index,follow,max-snippet:-1,max-image-preview:large,max-video-preview:-1" />')

    # 5) OG/Twitter (add block once if neither present)
    has_og = _has_tag(doc, r'<meta\s+property=["\']og:')
    has_tw = _has_tag(doc, r'<meta\s+name=["\']twitter:')
    if not (has_og or has_tw):
        og_tw_block = "\n".join([
            '<meta property="og:type" content="website" />',
            '<meta property="og:site_name" content="Space Headlines" />',
            f'<meta property="og:title" content="{title_text}" />',
            f'<meta property="og:description" content="{description}" />',
            f'<meta property="og:url" content="{site_url}" />',
            f'<meta property="og:image" content="{og_image}" />',
            '<meta name="twitter:card" content="summary_large_image" />',
            f'<meta name="twitter:title" content="{title_text}" />',
            f'<meta name="twitter:description" content="{description}" />',
            f'<meta name="twitter:image" content="{og_image}" />',
        ])
        doc = _insert_before_head_close(doc, og_tw_block)

    # 6) JSON-LD (add once)
    if not _has_tag(doc, r'<script\s+type=["\']application/ld\+json["\']'):
        json_ld = {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "Space Headlines",
            "alternateName": ["SpaceHeadlines", "spaceheadlines.com"],
            "url": site_url,
            "potentialAction": {
                "@type": "SearchAction",
                "target": site_url + "?q={search_term_string}",
                "query-input": "required name=search_term_string"
            }
        }
        jsonld_tag = '<script type="application/ld+json">' + json.dumps(json_ld, ensure_ascii=False) + "</script>"
        doc = _insert_before_head_close(doc, jsonld_tag)

    return doc
html = ensure_seo_non_destructive(html)
# ---------------- END SAFE HEAD + GA + SEO --------------------


start = html.find("<!-- START HEADLINES -->")
end = html.find("<!-- END HEADLINES -->")

if start != -1 and end > start:
    new_content = (
        '<!-- START HEADLINES -->\n'
        + daily_summary_html
        + '\n'
        + top_html
        + "\n".join(sections)
        + '\n<!-- END HEADLINES -->'
    )

    updated_html = (
        html[:start]
        + new_content
        + html[end + len("<!-- END HEADLINES -->"):]
    )

    # Record the latest completed headline refresh.
    refreshed_at = datetime.now(timezone.utc)
    refresh_iso = refreshed_at.isoformat(timespec="seconds")
    refresh_display = refreshed_at.strftime("%b %d, %Y %H:%M UTC")

    updated_html = re.sub(
        r'<time id="last-refreshed"[^>]*>.*?</time>',
        f'<time id="last-refreshed" datetime="{refresh_iso}">'
        f'{refresh_display}</time>',
        updated_html,
        count=1,
        flags=re.DOTALL
    )

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(updated_html)

    print("✅ Headlines updated successfully.")
    print(f"✅ Last refreshed: {refresh_iso}")

else:
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

    print("❗ Injection markers not found. Wrote head (SEO/GA) updates only.")
