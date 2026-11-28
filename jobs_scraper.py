"""
ALL-IN-ONE job scraper: Infosys + HCLTech + IBM + Wipro + Zoho
----------------------------------------------------------------
Run:  python jobs_scraper.py

  * every company is scraped one after another (own browser per company)
  * every company returns the same 11-column schema
  * only NEW jobs are added (de-duplicated by canonical Job_URL); nothing is
    ever deleted or overwritten
  * outputs:  output/all_jobs_data.db    (SQLite, append-only, the source of truth)
              output/all_jobs_data.csv   (full snapshot of the DB, rebuilt each run)
              output/all_jobs_data.xlsx  (full snapshot of the DB, rebuilt each run)

Notes
  * HCLTech and Zoho pages show no posting date, so Posting_Date is empty for
    them; use Scraped_On instead.
  * Python 3.9+ is fine (no 3.12-only syntax is used).
  * Missing values are always "" (never "NA").
"""

from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, quote_plus, urlencode, urljoin, urlparse, urlsplit, urlunsplit
import html
import json
import math
import os
import re
import sqlite3
import time

import pandas as pd
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


# ------------------------------------------------------------------ CONFIG --
# Roles, days, enabled and headless live in config.json (next to this script).
CONFIG_PATH = Path(__file__).resolve().parent / "config.json"
ALL_COMPANIES = ["infosys", "hcl", "ibm", "wipro", "zoho"]

DEFAULT_CONFIG = {
    "roles": ["Software Engineer"],
    "last_n_days": 7,
    "pages_per_7_days": 10,
    "companies": {
        "infosys": {"enabled": True, "headless": False},
        "hcl": {"enabled": True, "headless": False},
        "ibm": {"enabled": True, "headless": True},
        "wipro": {"enabled": True, "headless": True},
        "zoho": {"enabled": True, "headless": True},
    },
}


def load_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
        print(f"Created {CONFIG_PATH} with default settings - edit it to change roles/days.")
        return json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise SystemExit(f"{CONFIG_PATH} is not valid JSON: {error}")


CONFIG = load_config()


def _setting(company, key, fallback=None):
    """Company value, else the global value, else the fallback. Missing/null = inherit."""
    value = (CONFIG.get("companies", {}).get(company) or {}).get(key)
    if value is None:
        value = CONFIG.get(key)
    return fallback if value is None else value


def cfg_roles(company=None):
    """ONE roles setting for every company. A single text value also works."""
    roles = CONFIG.get("roles", [])
    if isinstance(roles, str):
        roles = [roles]
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise SystemExit('config.json: "roles" must be a role name or a list of role names.')
    return [r.strip() for r in roles if r.strip()]


def cfg_days(company=None):
    """ONE last_n_days setting for every company."""
    days = CONFIG.get("last_n_days", 7)
    if isinstance(days, str) and days.strip().isdigit():
        days = int(days)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise SystemExit('config.json: "last_n_days" must be a whole number >= 1.')
    return days


def pages_for_days(days):
    """Result pages to read: pages_per_7_days for every 7 days (7 days = 10, 14 days = 20)."""
    per_week = CONFIG.get("pages_per_7_days", 10)
    if isinstance(per_week, bool) or not isinstance(per_week, int) or per_week < 1:
        raise SystemExit('config.json: "pages_per_7_days" must be a whole number >= 1.')
    return max(1, math.ceil(days * per_week / 7))


for _name in CONFIG.get("companies", {}):
    if _name not in ALL_COMPANIES:
        print(f"config.json: unknown company '{_name}' ignored (valid: {ALL_COMPANIES})")

# Run order follows the order in config.json; "enabled": false skips a company.
COMPANIES_TO_RUN = [
    name for name, settings in CONFIG.get("companies", {}).items()
    if name in ALL_COMPANIES and (settings or {}).get("enabled", True)
]

# True = hidden browser, False = you SEE the browser (per company).
HEADLESS_BY_COMPANY = {name: bool(_setting(name, "headless", True)) for name in ALL_COMPANIES}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# --- Infosys ---
INFOSYS_ROLES = cfg_roles("infosys")
INFOSYS_LAST_N_DAYS = cfg_days("infosys")
INFOSYS_MAX_SEARCH_PAGES = pages_for_days(INFOSYS_LAST_N_DAYS)
# Roles are typed into the site's search box and its results are taken as they are,
# so no extra title matching is applied afterwards.
INFOSYS_SAVE_ALL_ROLES = True
INFOSYS_LIST_URLS = [
    "https://career.infosys.com/joblist?companyhiringtype=IL&countrycode=IN",
    "https://career.infosys.com/joblist?companyhiringtype=IL&countrycode=IN%2F1000",
    "https://career.infosys.com/joblist",
]
INFOSYS_DETAIL_URL = "https://career.infosys.com/jobdesc?jobReferenceCode={ref}"
INFOSYS_BASE_URL = "https://career.infosys.com"

# --- HCLTech ---
HCL_CAREERS_URL = "https://careers.hcltech.com/go/India/9553955/"
HCL_MAX_LISTING_PAGES = pages_for_days(cfg_days("hcl"))   # 7 days = 10 pages, 14 days = 20
HCL_ROLES = cfg_roles("hcl")           # empty = all roles (HCL pages have no date, so no day limit)

# --- IBM ---
IBM_MAX_PAGES_PER_ROLE = pages_for_days(cfg_days("ibm"))   # 7 days = 10 pages, 14 days = 20
IBM_STOP_AFTER_OLD = 10     # newest-first list: stop a role after this many too-old jobs in a row
IBM_PAGE_SIZE = "30"
IBM_LOOKBACK_DAYS = cfg_days("ibm")
IBM_CAREERS_URL = "https://www.ibm.com/in-en/careers/search"
IBM_JOB_HOST = "https://careers.ibm.com"
IBM_SEARCH_CARD = "a.bx--card-group__card"
IBM_ROLES = cfg_roles("ibm")
# IBM is searched once per role; with no roles it runs a single empty search (all jobs).
IBM_ROLE_TITLES = IBM_ROLES or [""]

# --- Wipro ---
WIPRO_CAREERS_URL = "https://careers.wipro.com"
WIPRO_API_URL = f"{WIPRO_CAREERS_URL}/services/recruiting/v1/jobs"
WIPRO_LAST_N_DAYS = cfg_days("wipro")
WIPRO_ROLES = cfg_roles("wipro")        # empty = all roles
WIPRO_MAX_DETAIL_ATTEMPTS = 2
WIPRO_MAX_LISTING_PAGES = 2000     # 10 jobs per page; the old 300 cut the list off at 3000 jobs
WIPRO_INDIA_ONLY = True     # Wipro lists worldwide jobs; keep only India

# --- Zoho ---
ZOHO_CAREERS_URL = "https://careers.zohocorp.com/jobs/Careers"
ZOHO_ROLES = cfg_roles("zoho")          # empty = all roles
ZOHO_FETCH_DETAILS = True   # False = faster, but descriptions are only the card summary
ZOHO_CITIES = [
    "Chennai", "Coimbatore", "Tenkasi", "Salem", "Tirunelveli", "Madurai",
    "Bengaluru", "Hyderabad",
]

# --- Output ---
OUTPUT_DIR = Path("output")
CSV_PATH = OUTPUT_DIR / "all_jobs_data.csv"
DB_PATH = OUTPUT_DIR / "all_jobs_data.db"
XLSX_PATH = OUTPUT_DIR / "all_jobs_data.xlsx"
DIAG_DIR = OUTPUT_DIR / "infosys_diagnostics"

COLUMNS = [
    "Company", "Job_Title", "Job_ID", "Country", "City", "State",
    "Posting_Date", "Experience_Required", "Job_Description", "Job_URL",
    "Scraped_On",
]

IST = timezone(timedelta(hours=5, minutes=30))

CITY_TO_STATE = {
    "ahmedabad": "Gujarat", "bangalore": "Karnataka", "bengaluru": "Karnataka",
    "bhopal": "Madhya Pradesh", "bhubaneshwar": "Odisha", "bhubaneswar": "Odisha",
    "chandigarh": "Chandigarh", "chennai": "Tamil Nadu", "coimbatore": "Tamil Nadu",
    "dehradun": "Uttarakhand", "delhi": "Delhi", "faridabad": "Haryana",
    "ghaziabad": "Uttar Pradesh", "gurgaon": "Haryana", "gurugram": "Haryana",
    "hubballi": "Karnataka", "hubli": "Karnataka", "hyderabad": "Telangana",
    "indore": "Madhya Pradesh", "jaipur": "Rajasthan", "kochi": "Kerala",
    "kolkata": "West Bengal", "lucknow": "Uttar Pradesh", "madurai": "Tamil Nadu",
    "mangalore": "Karnataka", "mangaluru": "Karnataka", "mohali": "Punjab",
    "mumbai": "Maharashtra", "mysore": "Karnataka", "mysuru": "Karnataka",
    "nagercoil": "Tamil Nadu", "nagpur": "Maharashtra", "navi mumbai": "Maharashtra",
    "new delhi": "Delhi", "noida": "Uttar Pradesh", "patna": "Bihar", "pune": "Maharashtra",
    "raipur": "Chhattisgarh", "ranchi": "Jharkhand", "salem": "Tamil Nadu",
    "surat": "Gujarat", "tenkasi": "Tamil Nadu", "thiruvananthapuram": "Kerala",
    "tirunelveli": "Tamil Nadu", "trivandrum": "Kerala", "vadodara": "Gujarat",
    "vijayawada": "Andhra Pradesh", "visakhapatnam": "Andhra Pradesh",
    "vishakapatnam": "Andhra Pradesh", "vizag": "Andhra Pradesh",
}


# ======================================================================
#  SHARED HELPERS
# ======================================================================
def today_ist():
    """One timezone for every date window (previously mixed local/UTC/IST)."""
    return datetime.now(IST).date()


def flatten(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        return ", ".join(part for part in (flatten(v) for v in value) if part)
    if isinstance(value, dict):
        return ", ".join(
            str(v).strip() for v in value.values() if isinstance(v, str) and v.strip()
        )
    return str(value).strip()


def clean_text(value):
    """Flatten, unescape HTML, strip tags, collapse ALL whitespace to single spaces."""
    text = html.unescape(flatten(value))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_multiline(value):
    """Like clean_text but keeps line breaks (block tags become newlines)."""
    if not value:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"<(?:br|p|div|li|tr|h\d)\b[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def squash(text):
    """Collapse whitespace only."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def canonical_url(url):
    """One canonical form per job URL, used for de-duplication everywhere.

    Lower-cases scheme/host only (paths can be case-sensitive), drops the
    fragment, trailing slash and tracking parameters, and sorts the query.
    """
    url = str(url or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in {"source", "ref", "utm_source", "utm_medium", "utm_campaign"}
    )
    return urlunsplit((
        parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"),
        urlencode(query), "",
    ))


def close_page(page):
    """Close a page AND its browser context (frees memory)."""
    try:
        context = page.context
        page.close()
        context.close()
    except Exception:
        pass


_DATE_FORMATS = (
    "%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y",
    "%b %d, %Y", "%B %d, %Y", "%m/%d/%y", "%m/%d/%Y",
)
_MONTH_FIRST_FORMATS = ("%m/%d/%y", "%m/%d/%Y")


def parse_date(value, month_first=False, _depth=0):
    """Parse epoch (s or ms), ISO strings and common text dates into an IST date.

    month_first=True makes 03/04/2026 mean March 4 (Wipro). Default is day-first.
    """
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        number = float(value)
        if number < 1e9:              # not a plausible epoch
            return None
        if number > 1e11:             # epoch milliseconds
            number /= 1000
        try:
            return datetime.fromtimestamp(number, tz=IST).date()
        except (OverflowError, OSError, ValueError):
            return None

    text = str(value).replace("UTC", "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo:
            parsed = parsed.astimezone(IST)
        return parsed.date()
    except ValueError:
        pass

    formats = _DATE_FORMATS
    if month_first:
        formats = _MONTH_FIRST_FORMATS + tuple(f for f in _DATE_FORMATS if f not in _MONTH_FIRST_FORMATS)
    for candidate in (text, text[:20].strip()):
        for fmt in formats:
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue

    match = re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", text)
    if match and _depth == 0 and match.group(0) != text:
        return parse_date(match.group(0), month_first, _depth=1)
    return None


def infer_state(city):
    """State(s) for one city or a comma/semicolon separated list of cities."""
    states = []
    for name in re.split(r"[,;]", str(city or "")):
        state = CITY_TO_STATE.get(name.strip().casefold())
        if state and state not in states:
            states.append(state)
    return ", ".join(states)


def find_experience(text):
    """Pull '3-5 years' / '5+ years' style experience out of free text."""
    text = squash(text)
    if not text:
        return ""
    patterns = [
        r"\b(\d+)\s*(?:-|to)\s*(\d+)\s*(?:years?|yrs?)\s+(?:of\s+)?(?:work\s+)?experience\b",
        r"\b(?:work\s+|relevant\s+|professional\s+|hands[- ]on\s+)?experience\b.{0,80}?(\d+)\s*(?:-|to)\s*(\d+)\s*(?:years?|yrs?)\b",
        r"\b(\d+)\s*\+\s*(?:years?|yrs?)\s+(?:of\s+)?(?:work\s+)?experience\b",
        r"\b(?:work\s+|relevant\s+|professional\s+|hands[- ]on\s+)?experience\b.{0,80}?(\d+)\s*\+\s*(?:years?|yrs?)\b",
        r"\b(?:minimum|min\.?|at\s+least)\s*(\d+)\s*\+\s*(?:years?|yrs?)\b",
        r"\b(?:minimum|min\.?|at\s+least)\s*(\d+)\s*(?:years?|yrs?)\b",
        r"\b(\d+)\s*(?:-|to)\s*(\d+)\s*(?:years?|yrs?)\b",
        r"\b(\d+)\s*\+\s*(?:years?|yrs?)\b",
        r"\b(\d+)\s*(?:years?|yrs?)\s+(?:of\s+)?experience\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            continue
        if len(match.groups()) == 2:
            return f"{match.group(1)}-{match.group(2)} years"
        if "+" in match.group(0):
            return f"{match.group(1)}+ years"
        return f"{match.group(1)} years"
    return ""


def extract_labeled_value(text, label, max_len=120):
    """Value after 'Label: ' on the same line. Needs text that still has newlines.

    Values longer than max_len are treated as a bad match and discarded.
    """
    match = re.search(rf"(?i){re.escape(label)}\s*:\s*([^\n]+)", text)
    value = clean_text(match.group(1)) if match else ""
    return value if len(value) <= max_len else ""


def loose_title_match(text, roles):
    """Fallback only (when a site's own search can't be used): every word of any role
    appears in the text. No roles = everything matches."""
    if not roles:
        return True
    lowered = (text or "").casefold()
    return any(all(word in lowered for word in role.casefold().split()) for role in roles)


# ======================================================================
#  INFOSYS
# ======================================================================
ALL_RESPONSES = []       # network responses of the current Infosys attempt
LAST_API_RECORDS = []    # deduplicated API records from the latest Infosys search
MISSING_DATE = 0
DETAIL_TEXT_SAMPLE = ""

_ENGINEER_FAMILY = r"(?:engineer(?:s|ing)?|developer(?:s)?)"
_ENGINEER_WORDS = {"engineer", "engineers", "engineering", "developer", "developers"}
_STRICT_DOMAINS = {"software"}
_ABBREVIATIONS = {
    "software engineer": r"\bsde\b",
    "software developer": r"\bsde\b",
}


def build_role_pattern(role):
    words = role.strip().lower().split()
    if not words:
        raise ValueError("INFOSYS_ROLES contains an empty role name.")

    last, domain = words[-1], words[:-1]
    title_re = _ENGINEER_FAMILY if last in _ENGINEER_WORDS else re.escape(last) + "s?"

    if not domain:
        pattern = rf"\b{title_re}\b"
    else:
        domain_re = r"[\s\-]+".join(re.escape(word) for word in domain)
        if len(domain) == 1 and domain[0] in _STRICT_DOMAINS:
            pattern = rf"\b{domain_re}[\s\-]+(?:development[\s\-]+)?{title_re}\b"
        else:
            pattern = (
                rf"\b{domain_re}\b.{{0,40}}\b{title_re}\b"
                rf"|\b{title_re}\b.{{0,40}}\b{domain_re}\b"
            )

    extra = _ABBREVIATIONS.get(" ".join(words))
    if extra:
        pattern += "|" + extra
    return re.compile(pattern, re.I)


_ROLE_PATTERN_CACHE = {}


def title_matches_roles(title, roles):
    """Shared role filter for every company. Empty roles = everything matches."""
    if not roles:
        return True
    for role in roles:
        pattern = _ROLE_PATTERN_CACHE.get(role)
        if pattern is None:
            pattern = _ROLE_PATTERN_CACHE[role] = build_role_pattern(role)
        if pattern.search(title or ""):
            return True
    return False


def infosys_matches_target_role(title):
    return title_matches_roles(title, INFOSYS_ROLES)


TITLE_KEYS = ["jobTitle", "title", "jobName", "designation", "postingTitle", "name"]
REF_KEYS = ["jobReferenceCode", "referenceCode", "jobReqId", "requisitionId", "jobId", "id"]
LOCATION_KEYS = ["location", "locations", "jobLocation", "city", "cities", "place"]
CITY_KEYS = ["city", "cityName", "jobCity"]
STATE_KEYS = ["state", "stateName", "province", "stateProvince"]
COUNTRY_KEYS = ["country", "countryName", "jobCountry"]
# "updatedDate" is deliberately absent - an update date is not a posting date.
DATE_KEYS = [
    "createdOn", "postedDate", "postingDate", "datePosted", "postedOn", "publishedDate",
    "createdDate", "creationDate", "startDate", "jobPostedDate",
]
DESC_KEYS = ["postingDescription", "jobDescription", "description", "roleDescription", "jobDesc", "responsibilities"]
EXPERIENCE_KEYS = [
    "experience", "experienceRequired", "workExperience", "experienceLevel",
    "yearsOfExperience", "minExperience", "exp",
]
DATE_HINTS = ("date", "post", "creat", "publish")


def pick(record, keys):
    lowered = {str(k).lower(): v for k, v in record.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, "", [], {}):
            return value
    return None


def _walk_scalars(node, key=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk_scalars(v, str(k))
    elif isinstance(node, list):
        for v in node[:5]:
            yield from _walk_scalars(v, key)
    else:
        yield key, node


def auto_date(record):
    """Find a posting date in ANY field whose name hints at a date."""
    for key, value in _walk_scalars(record):
        lowered = key.lower()
        if any(bad in lowered for bad in ("expir", "close", "end", "valid", "deadline", "updat")):
            continue
        if not any(hint in lowered for hint in DATE_HINTS):
            continue
        parsed = parse_date(value)
        if parsed and 2015 <= parsed.year <= today_ist().year + 1:
            return parsed
    return None


def split_location(city, state, location, country):
    """Return (city, state, country) from whatever the page/API provided."""
    city, state = clean_text(city), clean_text(state)
    location, country = clean_text(location), clean_text(country)

    if not city and location:
        parts = [p.strip() for p in re.split(r"[,/|]", location) if p.strip()]
        parts = [p for p in parts if p.lower() != "india"]
        if parts:
            city = parts[0]
        if len(parts) > 1 and not state:
            state = parts[1]

    if not state:
        state = CITY_TO_STATE.get(city.lower(), "")

    is_india = (
        country.lower() in ("in", "ind", "india")
        or "india" in country.lower()
        or "india" in location.lower()
        or city.lower() in CITY_TO_STATE
    )
    if country and country.lower() not in ("in", "ind") and "india" not in country.lower():
        is_india = False
    return city, state, "India" if is_india else country


DATE_TEXT_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}[-\s][A-Za-z]{3,9}[-\s,]+\d{4}"
    r"|[A-Za-z]{3,9}\s+\d{1,2},\s*\d{4}"
)


def parse_detail_text(text):
    """Read labelled fields from an Infosys job page's text."""
    out = {}

    m = re.search(
        r"(?:Posted(?:\s+On|\s+Date)?|Posting\s+(?:Start\s+)?Date|Date\s+Posted)\s*[:\-]?\s*(.{0,30})",
        text, re.I,
    )
    if m:
        found = DATE_TEXT_RE.search(m.group(1))
        out["date"] = parse_date(found.group(0)) if found else None

    m = re.search(
        r"Locations?\s*[:\-]?\s*(.*?)(?=\s+(?:Job|Posted|Experience|Skills|Role|Education|Apply|Employment)\b|$)",
        text, re.I,
    )
    if m:
        out["location"] = m.group(1).strip()

    m = re.search(
        r"Experience(?:\s+Required|\s+Level)?\s*[:\-]?\s*(\d+\s*(?:\+|[-–]|to)?\s*\d*\s*\+?\s*(?:years?|yrs?)?)",
        text, re.I,
    )
    if m:
        out["experience"] = re.sub(r"\s+", " ", m.group(1)).strip()

    m = re.search(
        r"\bJob Description\b\s*:?\s*(.*?)(?=\s+(?:Apply Now|Similar Jobs|Recruitment fraud)\b|$)",
        text, re.I,
    )
    if m:
        out["description"] = m.group(1).strip()

    return out


def find_job_records(node, found):
    """Collect lists of dicts that look like job records inside any JSON."""
    if isinstance(node, list):
        dicts = [item for item in node if isinstance(item, dict)]
        if dicts and any(
            pick(item, TITLE_KEYS) and pick(item, REF_KEYS) for item in dicts[:5]
        ):
            found.extend(dicts)
            return
        for item in node:
            find_job_records(item, found)
    elif isinstance(node, dict):
        for value in node.values():
            find_job_records(value, found)


def infosys_job_url(ref):
    return canonical_url(INFOSYS_DETAIL_URL.format(ref=quote_plus(ref)))


def record_to_prefill(record):
    """Turn one API record into a partial job dict (may lack some fields)."""
    title = clean_text(pick(record, TITLE_KEYS))
    ref = flatten(pick(record, REF_KEYS))
    if not title or not ref:
        return None

    city, state, country = split_location(
        pick(record, CITY_KEYS),
        pick(record, STATE_KEYS),
        pick(record, LOCATION_KEYS),
        pick(record, COUNTRY_KEYS),
    )

    experience = clean_text(pick(record, EXPERIENCE_KEYS))
    if not experience:
        low = pick(record, ["minExperienceLevel", "minExperience"])
        high = pick(record, ["maxExperienceLevel", "maxExperience"])
        if low is not None or high is not None:
            experience = (
                f"{low if low is not None else 0}-{high if high is not None else ''} years"
            ).replace("- years", "+ years")

    description = clean_text(pick(record, DESC_KEYS))
    if not description:
        parts = []
        for label, key in (
            ("Role & Responsibilities", "rolesResponsibilities"),
            ("Additional Responsibility", "additionalResponsibility"),
            ("Technical Requirement", "technicalRequirement"),
            ("Preferred Skills", "preferredSkills"),
            ("Educational Requirement", "educationalRequirement"),
        ):
            text = clean_text(record.get(key))
            if text:
                parts.append(f"{label}: {text}")
        description = " | ".join(parts)

    role_text = " ".join(filter(None, [title, clean_text(record.get("roleDesignation"))]))
    return {
        "Company": "Infosys",
        "Job_Title": title,
        "Job_ID": ref,
        "Country": country,
        "City": city,
        "State": state,
        "Posting_Date": parse_date(pick(record, DATE_KEYS)) or auto_date(record),
        "Experience_Required": experience,
        "Job_Description": description,
        "Job_URL": infosys_job_url(ref),
        "_Role_Text": role_text,
    }


def load_more(page):
    """Click a 'next' / 'load more' control, or scroll. True if it acted."""
    page.mouse.wheel(0, 20000)

    # Infosys /jobs uses <ul class="pagination"><li class="pointer"><a><img src="...icon-next-arrow.svg"></a></li>
    infosys_next = page.locator("ul.pagination li:not(.disabled)").filter(
        has=page.locator("img[src*='next']")
    )
    try:
        if infosys_next.count() and infosys_next.first.is_visible():
            before_page = (
                page.locator("#pageNumber").first.inner_text().strip()
                if page.locator("#pageNumber").count() else ""
            )
            infosys_next.first.click(timeout=3000)
            if before_page:
                try:
                    page.wait_for_function(
                        "prev => { const el = document.querySelector('#pageNumber'); return el && el.innerText.trim() !== prev; }",
                        arg=before_page,
                        timeout=5000,
                    )
                except PlaywrightTimeoutError:
                    pass
            return True
    except Exception:
        pass

    controls = page.locator(
        "button:has-text('Load more'), button:has-text('Show more'), "
        "button:has-text('Next'), a:has-text('Next'), "
        "[aria-label*='next' i], [aria-label*='load more' i]"
    )
    try:
        for index in range(controls.count()):
            control = controls.nth(index)
            if control.is_visible() and control.is_enabled():
                control.click(timeout=3000)
                return True
    except Exception:
        pass
    return False


def dom_job_links(page):
    links = set()
    for anchor in page.locator("a").all():
        try:
            href = anchor.get_attribute("href")
        except Exception:
            continue
        if href and ("jobdesc" in href or "jobReferenceCode" in href):
            links.add(canonical_url(urljoin(INFOSYS_BASE_URL, href)))
    return links


def infosys_dedupe_records(records):
    """Deduplicate API job records by referenceCode/postingId, preferring ones with dates."""
    by_key = {}
    for record in records:
        key = flatten(pick(record, REF_KEYS)) or str(record.get("postingId") or "")
        if not key:
            continue
        existing = by_key.get(key)
        has_date = bool(pick(record, DATE_KEYS))
        if existing is None or (has_date and not pick(existing, DATE_KEYS)):
            by_key[key] = record
    return list(by_key.values())


def infosys_dom_cards(page):
    """Read visible Infosys Angular <mat-card> job listings."""
    try:
        raw_cards = page.locator("mat-card").evaluate_all("""els => els.map(c => {
            const lines = (c.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
            return lines;
        })""")
    except Exception:
        return []

    cards = []
    for lines in raw_cards:
        if len(lines) < 2:
            continue
        # Line 0 is typically "BANGALORE ,  INFOSYS LIMITED"; line 1 is job title.
        city = squash(lines[0].split(",")[0])
        title = squash(lines[1])
        exp_min, exp_max = None, None
        resp_snippet = ""
        for idx, line in enumerate(lines[2:], start=2):
            m = re.search(r"Work Experience of\s+(\d+)\s+Years?\s+to\s+(\d+)\s+Years?", line, re.I)
            if m:
                exp_min, exp_max = int(m.group(1)), int(m.group(2))
            if line.lower().startswith("responsibilities:") and idx + 1 < len(lines):
                resp_snippet = squash(lines[idx + 1]).rstrip(".").replace("[...]", "").strip()
        cards.append({
            "title": title,
            "city": city,
            "exp_min": exp_min,
            "exp_max": exp_max,
            "resp_snippet": resp_snippet,
        })
    return cards


def infosys_match_cards_to_records(cards, records):
    """Match Angular-rendered search result cards back to full API job records."""
    by_title = {}
    for idx, record in enumerate(records):
        title = squash(pick(record, TITLE_KEYS) or "").casefold()
        if title:
            by_title.setdefault(title, []).append((idx, record))

    used = set()
    matched = []
    for card in cards:
        title_key = card["title"].casefold()
        candidates = [
            (idx, rec) for idx, rec in by_title.get(title_key, [])
            if idx not in used
        ]
        if not candidates:
            continue

        best = None
        best_score = -1
        for idx, rec in candidates:
            score = 0
            rec_loc = squash(pick(rec, LOCATION_KEYS) or "").casefold()
            if card["city"] and card["city"].casefold() in rec_loc:
                score += 4
            if card["exp_min"] is not None and rec.get("minExperienceLevel") == card["exp_min"]:
                score += 2
            if card["exp_max"] is not None and rec.get("maxExperienceLevel") == card["exp_max"]:
                score += 2
            if card["resp_snippet"]:
                rec_resp = squash(rec.get("rolesResponsibilities") or "").casefold()
                if card["resp_snippet"][:40].casefold() in rec_resp:
                    score += 3
            if score > best_score:
                best_score = score
                best = (idx, rec)

        if best is not None:
            used.add(best[0])
            matched.append(best[1])
    return matched


def run_search_attempt(browser, list_url, role, use_search_box):
    """One attempt at a role. Returns (records, links, captured, page, filtered)."""
    context = browser.new_context(
        user_agent=USER_AGENT, locale="en-IN", viewport={"width": 1366, "height": 900}
    )
    page = context.new_page()
    captured = []
    ALL_RESPONSES.clear()

    def on_response(response):
        try:
            kind = response.request.resource_type
            ALL_RESPONSES.append((response.status, kind, response.url))
            if kind not in ("xhr", "fetch"):
                return
            captured.append((response.url, response.status, response.json()))
        except Exception:
            pass

    page.on("response", on_response)

    loaded = False
    for attempt in range(1, 4):
        try:
            page.goto(list_url, wait_until="domcontentloaded", timeout=60000)
            loaded = True
            break
        except Exception as error:
            print(f"Search attempt {attempt}/3 failed: {error}")
            if attempt < 3:
                page.wait_for_timeout(2000 * attempt)
    if not loaded:
        return [], set(), captured, page, False

    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except PlaywrightTimeoutError:
        page.wait_for_timeout(5000)
    page.wait_for_timeout(3000)

    try:
        shown = re.sub(r"\s+", " ", page.locator("body").inner_text())[:250]
        print(f"Page title: {page.title()!r}")
        print(f"Page text : {shown!r}")
        print(f"Network   : {len(ALL_RESPONSES)} responses, {len(captured)} readable as JSON")
    except Exception as error:
        print("Could not read the page text:", error)

    search_start = len(captured)        # responses before this point are the landing page list
    searched = False
    if use_search_box:
        box = page.locator(
            "input[placeholder*='Skill' i], input[placeholder*='Keyword' i], "
            "input[type='search'], input[placeholder*='search' i], "
            "input[aria-label*='search' i], input[type='text']"
        )
        try:
            box.first.wait_for(state="visible", timeout=10000)
            box.first.click()
            if role:
                box.first.fill(role)
                page.wait_for_timeout(1200)
                find_btn = page.locator("button.searchBtn, button:has-text('Find Jobs')")
                if find_btn.count() and find_btn.first.is_visible():
                    find_btn.first.click()
                else:
                    box.first.press("Enter")
            else:
                browse_btn = page.locator("a:has-text('Browse More Jobs'), button:has-text('Browse More Jobs')")
                if browse_btn.count() and browse_btn.first.is_visible():
                    browse_btn.first.click()
                else:
                    page.goto(f"{INFOSYS_BASE_URL}/jobs?companyhiringtype=IL&countrycode=IN", wait_until="domcontentloaded", timeout=60000)
            try:
                page.wait_for_url("**/jobs**", timeout=15000)
            except PlaywrightTimeoutError:
                pass
            try:
                page.locator("mat-card").first.wait_for(state="visible", timeout=15000)
            except PlaywrightTimeoutError:
                pass
            page.wait_for_timeout(4000)
            searched = True
        except Exception as error:
            print(f"Could not use the search box ({error}); reading the default list.")

    raw_records, dom_cards, links = [], [], set()
    seen_card_keys = set()
    seen_responses = 0
    for page_number in range(INFOSYS_MAX_SEARCH_PAGES):
        print(f"Reading results: {role or '(all jobs)'} | Page {page_number + 1}")
        for _, _, payload in captured[seen_responses:]:
            find_job_records(payload, raw_records)
        seen_responses = len(captured)

        before_links = len(links)
        before_cards = len(dom_cards)
        links |= dom_job_links(page)
        for card in infosys_dom_cards(page):
            card_key = (card["title"], card["city"], card["exp_min"], card["exp_max"], card["resp_snippet"][:40])
            if card_key not in seen_card_keys:
                seen_card_keys.add(card_key)
                dom_cards.append(card)
        print(f"API records so far: {len(raw_records)} | Rendered cards: {len(dom_cards)} | Links: {len(links)}")

        if not load_more(page):
            print("No more pages to open.")
            break
        page.wait_for_timeout(2000)
        if (
            len(captured) == seen_responses
            and len(dom_job_links(page) | links) == before_links
            and len(dom_cards) == before_cards
        ):
            print("No new results after clicking; stopping pagination.")
            break

    for _, _, payload in captured[seen_responses:]:
        find_job_records(payload, raw_records)

    records = infosys_dedupe_records(raw_records)
    LAST_API_RECORDS[:] = records

    # Infosys filters the full getCareerSearchJobs list client-side in Angular and renders
    # matching <mat-card> items. When a role was searched, match those rendered cards back
    # to the full API records so we save what the site's own search returned.
    filtered = False
    if searched:
        body_text = ""
        try:
            body_text = squash(page.locator("body").inner_text())
        except Exception:
            pass
        zero_match = re.search(r"\b0\s+jobs?\s+found\b", body_text, re.I)
        if role:
            if zero_match and not dom_cards:
                print(f"The site search returned 0 job(s) for '{role}'.")
                return [], set(), captured, page, True
            if dom_cards:
                matched = infosys_match_cards_to_records(dom_cards, records)
                if matched:
                    print(f"The site search rendered {len(dom_cards)} card(s); matched {len(matched)} record(s) for '{role}'.")
                    return matched, links, captured, page, True

        before, after = [], []
        for _, _, payload in captured[:search_start]:
            find_job_records(payload, before)
        for _, _, payload in captured[search_start:]:
            find_job_records(payload, after)
        before_u = infosys_dedupe_records(before)
        after_u = infosys_dedupe_records(after)
        if not role and after_u:
            return after_u, links, captured, page, True
        if after_u and not (before_u and len(after_u) >= 0.9 * len(before_u)):
            records, filtered = after_u, True
            print(f"The site search returned {len(after_u)} job(s) for '{role}'.")
    return records, links, captured, page, filtered


def write_diagnostics(page, captured, role):
    """Save what the site actually returned so the logic can be corrected."""
    DIAG_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"\W+", "_", role)

    endpoints = []
    for url, status, payload in captured:
        keys = list(payload.keys())[:15] if isinstance(payload, dict) else type(payload).__name__
        endpoints.append({
            "url": url, "status": status, "top_level": keys,
            "size": len(json.dumps(payload, default=str)),
            "sample": json.dumps(payload, default=str)[:1500],
        })
    with open(DIAG_DIR / f"{safe}_endpoints.json", "w", encoding="utf-8") as f:
        json.dump(endpoints, f, indent=2)

    with open(DIAG_DIR / f"{safe}_all_requests.txt", "w", encoding="utf-8") as f:
        for status, kind, url in ALL_RESPONSES:
            f.write(f"{status}\t{kind}\t{url}\n")
    print("  Non-static requests the page made:")
    shown = 0
    for status, kind, url in ALL_RESPONSES:
        if re.search(r"\.(js|css|png|jpe?g|gif|svg|woff2?|ico|ttf)(\?|$)", url, re.I):
            continue
        print(f"   - [{status}] {kind}: {url[:120]}")
        shown += 1
        if shown >= 15:
            break

    try:
        page.screenshot(path=str(DIAG_DIR / f"{safe}_page.png"), full_page=True)
        with open(DIAG_DIR / f"{safe}_page.html", "w", encoding="utf-8") as f:
            f.write(page.content())
    except Exception as error:
        print("Could not save page snapshot:", error)

    print(f"\nTROUBLESHOOTING for '{role}':")
    print(f"  JSON responses captured : {len(captured)}")
    for item in endpoints[:10]:
        print(f"   - [{item['status']}] {item['url'][:110]}")
    print(f"  Saved details in: {DIAG_DIR}/ (endpoints, screenshot, HTML)")


def collect_search_results(browser, role):
    """Search one role; tries each URL with and without the search box."""
    attempts = [(url, box) for url in INFOSYS_LIST_URLS for box in (True, False)]
    last_page, last_captured = None, []

    for number, (list_url, use_box) in enumerate(attempts, start=1):
        print(f"\nSearching: {role} | attempt {number}/{len(attempts)} "
              f"({'search box' if use_box else 'default list'}) {list_url}")
        records, links, captured, page, filtered = run_search_attempt(
            browser, list_url, role, use_box
        )
        if records or links or filtered:
            close_page(page)
            if last_page is not None:
                close_page(last_page)
            return records, links, True, filtered
        if last_page is not None:
            close_page(last_page)
        last_page, last_captured = page, captured
        print("Nothing found in this attempt; trying the next approach...")

    if last_page is not None:
        write_diagnostics(last_page, last_captured, role)
        close_page(last_page)
    return [], set(), False, False


def extract_infosys_job(page, url, cutoff_date, prefill=None):
    """Complete one Infosys job and apply the date / India / role filters."""
    global MISSING_DATE, DETAIL_TEXT_SAMPLE
    job = dict(prefill or {})
    try:
        needs_page = (
            not job.get("Posting_Date") or not job.get("Job_Description")
            or not job.get("Job_Title") or not job.get("City")
        )
        if needs_page:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            text = re.sub(r"\s+", " ", page.locator("body").inner_text())
            parsed = parse_detail_text(text)
            if not DETAIL_TEXT_SAMPLE:
                DETAIL_TEXT_SAMPLE = text[:4000]

            if not job.get("Job_Title"):
                try:
                    title = page.locator("h1").first.inner_text().strip()
                    job["Job_Title"] = re.sub(r"^Job\s*Title\s*:\s*", "", title, flags=re.I)
                except Exception:
                    job["Job_Title"] = ""

            job.setdefault("Posting_Date", None)
            if not job["Posting_Date"]:
                job["Posting_Date"] = parsed.get("date")
            if not job.get("City"):
                city, state, country = split_location(
                    "", job.get("State", ""), parsed.get("location", ""), job.get("Country", "")
                )
                job["City"], job["State"], job["Country"] = city, state or job.get("State", ""), country
            if not job.get("Experience_Required"):
                job["Experience_Required"] = parsed.get("experience", "")
            if not job.get("Job_Description"):
                job["Job_Description"] = parsed.get("description", "")

        if not job.get("Job_ID"):
            job["Job_ID"] = parse_qs(urlparse(url).query).get("jobReferenceCode", [""])[0]

        posted = job.get("Posting_Date")
        if posted is None:
            MISSING_DATE += 1
            print("Posting date missing or invalid:", url)
            return None
        if posted < cutoff_date or posted > today_ist():
            print(f"Outside the date window (posted {posted.isoformat()}):", job.get("Job_Title"))
            return None
        if job.get("Country") not in ("India", ""):
            print("Non-India location:", job.get("City"), job.get("State"))
            return None
        role_text = job.get("_Role_Text") or job.get("Job_Title", "")
        if not job.get("Job_Title") or not (
            INFOSYS_SAVE_ALL_ROLES
            or infosys_matches_target_role(job["Job_Title"])
            or infosys_matches_target_role(role_text)
        ):
            return None
        if not job.get("Job_Description"):
            print("Job description missing:", url)

        return {
            "Company": "Infosys",
            "Job_Title": job["Job_Title"],
            "Job_ID": job.get("Job_ID", ""),
            "Country": "India",
            "City": job.get("City", ""),
            "State": job.get("State", ""),
            "Posting_Date": posted.isoformat(),
            "Experience_Required": job.get("Experience_Required", ""),
            "Job_Description": job.get("Job_Description", ""),
            "Job_URL": url,
        }
    except Exception as error:
        print("Job error:", url, error)
        return None


def infosys_recent_fallback_records(role, api_records, cutoff_date, today):
    """When Infosys's strict multi-word search yields 0 recent jobs, match recent India
    records from getCareerSearchJobs using title/role-family matching."""
    recent_india = []
    for record in api_records:
        prefill = record_to_prefill(record)
        if not prefill:
            continue
        posted = prefill["Posting_Date"]
        if posted and cutoff_date <= posted <= today and prefill["Country"] in ("India", ""):
            recent_india.append((record, prefill))

    # First try strict role pattern on title + roleDesignation
    matched = [
        rec for rec, pre in recent_india
        if title_matches_roles(pre.get("_Role_Text") or pre["Job_Title"], [role])
    ]
    if matched:
        return matched

    # For multi-word roles (e.g. 'Software Engineer'), match the head role family in title/designation
    words = role.strip().lower().split()
    if len(words) > 1:
        head = words[-1]
        if head in _ENGINEER_WORDS:
            head_re = re.compile(r"\b(?:engineer(?:s|ing)?|developer(?:s)?|sde|programmer(?:s)?)\b", re.I)
        else:
            head_re = re.compile(rf"\b{re.escape(head)}s?\b", re.I)
        matched = [
            rec for rec, pre in recent_india
            if head_re.search(pre.get("_Role_Text") or pre["Job_Title"])
        ]
    return matched


def scrape_infosys(browser, known_urls):
    global MISSING_DATE, DETAIL_TEXT_SAMPLE
    MISSING_DATE = 0
    DETAIL_TEXT_SAMPLE = ""
    today = today_ist()
    cutoff_date = today - timedelta(days=INFOSYS_LAST_N_DAYS)
    print(f"\n=== INFOSYS (posted since {cutoff_date.isoformat()}) ===")

    all_records, all_links, ok_searches = [], set(), 0
    for role in (INFOSYS_ROLES or [""]):
        LAST_API_RECORDS.clear()
        records, links, ok, filtered = collect_search_results(browser, role)
        if role and ok and not filtered:
            # The site search did not narrow the list, so keep matching titles ourselves.
            total = len(records)
            records = [
                r for r in records
                if loose_title_match(
                    " ".join([clean_text(pick(r, TITLE_KEYS)), clean_text(r.get("roleDesignation"))]),
                    [role],
                )
            ]
            links = set()       # page links carry no title to match
            print(f"Infosys: the site search did not filter '{role}'; "
                  f"kept {len(records)} of {total} records by title.")
        if role and ok and LAST_API_RECORDS:
            in_win_now = sum(
                1 for r in records
                for pre in [record_to_prefill(r)]
                if pre and pre["Posting_Date"] and cutoff_date <= pre["Posting_Date"] <= today
                and pre["Country"] in ("India", "")
            )
            if in_win_now == 0:
                fallback = infosys_recent_fallback_records(role, LAST_API_RECORDS, cutoff_date, today)
                if fallback:
                    print(
                        f"Infosys: site search for '{role}' had 0 job(s) in the last "
                        f"{INFOSYS_LAST_N_DAYS} days; matched {len(fallback)} recent India "
                        f"job(s) by role family from {len(LAST_API_RECORDS)} API records."
                    )
                    records = fallback
        ok_searches += int(ok)
        all_records.extend(records)
        all_links |= links

    if ok_searches == 0:
        print(f"Infosys: no data could be read. See {DIAG_DIR}/ for details.")
        return []

    if all_records:
        DIAG_DIR.mkdir(parents=True, exist_ok=True)
        with open(DIAG_DIR / "sample_records.json", "w", encoding="utf-8") as f:
            json.dump(all_records[:5], f, indent=2, default=str)
        print("Fields in a job record:", sorted(all_records[0].keys()))
        print(f"Records with a createdOn date: "
              f"{sum(1 for r in all_records if r.get('createdOn'))} of {len(all_records)}")

    pending = {}
    skipped = {"known": 0, "old": 0, "title": 0, "country": 0}
    title_counts, in_window = Counter(), 0
    for record in all_records:
        prefill = record_to_prefill(record)
        if not prefill:
            continue
        url, posted = prefill["Job_URL"], prefill["Posting_Date"]

        if posted and cutoff_date <= posted <= today and prefill["Country"] in ("India", ""):
            in_window += 1
            title_counts[prefill["Job_Title"]] += 1

        if url in known_urls:
            skipped["known"] += 1
        elif posted and not (cutoff_date <= posted <= today):
            skipped["old"] += 1
        elif not (
            INFOSYS_SAVE_ALL_ROLES
            or infosys_matches_target_role(prefill["Job_Title"])
            or infosys_matches_target_role(prefill.get("_Role_Text", ""))
        ):
            skipped["title"] += 1
        elif prefill["Country"] not in ("India", ""):
            skipped["country"] += 1
        else:
            pending[url] = prefill
    for link in all_links:
        if link not in known_urls:
            pending.setdefault(link, {})

    print(f"Records skipped before opening pages: {skipped}")
    print(f"Jobs posted in the last {INFOSYS_LAST_N_DAYS} days (India): {in_window}")
    if in_window:
        print('Most common titles in that window (use these words in "roles" in config.json):')
        for title, count in title_counts.most_common(15):
            print(f"   {count:4d}  {title}")
    print(f"Infosys job URLs to inspect: {len(pending)}")

    jobs = []
    job_page = browser.new_page()
    try:
        for url in sorted(pending):
            print("\nOpening:", url)
            extracted = extract_infosys_job(job_page, url, cutoff_date, pending[url])
            if extracted:
                jobs.append(extracted)
                print("Successfully collected:", extracted["Job_Title"], extracted["City"])
            if MISSING_DATE >= 8 and not jobs:
                DIAG_DIR.mkdir(parents=True, exist_ok=True)
                with open(DIAG_DIR / "job_page_text.txt", "w", encoding="utf-8") as f:
                    f.write(DETAIL_TEXT_SAMPLE)
                print(f"\nStopping Infosys early: no readable posting dates. "
                      f"Check {DIAG_DIR}/sample_records.json and job_page_text.txt.")
                break
    finally:
        try:
            job_page.close()
        except Exception:
            pass
    print(f"Infosys: {len(jobs)} jobs collected")
    return jobs


# ======================================================================
#  HCLTECH
# ======================================================================
def hcl_clean_location(text):
    locations = [
        squash(part)
        for part in re.split(r"[,;|/\r\n]+", str(text or ""))
        if squash(part)
    ]
    text = locations[0] if locations else ""
    text = re.sub(
        r",?\s*(?:HCLTech|HCL Technologies Limited|HCL Technologies)\s*$",
        "", text, flags=re.IGNORECASE,
    )
    text = text.strip(" ,-|:")
    if text.casefold() in {"", "na", "n/a", "nan", "none", "null"}:
        return "India"
    return text


def hcl_clean_description(text):
    if not text:
        return ""
    lines = []
    for line in str(text).splitlines():
        line = squash(line)
        if line and line.casefold().rstrip(":") != "job summary":
            lines.append(line)
    return "\n".join(lines)


def hcl_handle_cookie_consent(page):
    cookie_popup = page.locator("#onetrust-banner-sdk")
    try:
        cookie_popup.wait_for(state="visible", timeout=5000)
    except PlaywrightTimeoutError:
        return

    reject_button = page.locator("#onetrust-reject-all-handler")
    try:
        reject_button.wait_for(state="visible", timeout=5000)
    except PlaywrightTimeoutError as error:
        print("Cookie reject button unavailable:", error)
        return

    try:
        reject_button.click(timeout=5000)
    except PlaywrightTimeoutError:
        try:
            reject_button.click(timeout=5000, force=True)
        except PlaywrightTimeoutError as error:
            print("Cookie rejection failed:", error)

    try:
        cookie_popup.wait_for(state="hidden", timeout=5000)
    except PlaywrightTimeoutError:
        print("Cookie popup did not disappear.")


HCL_CARD_SELECTORS = [
    "a.jobCardTitle[href*='/job/']",
    "a.jobTitle-link[href*='/job/']",
    "a[href*='/job/']",
]
HCL_SEARCH_INPUTS = (
    'input[name="q"], input#keywordsearch-q, #search-wrapper input[type="text"], '
    '#search-wrapper input[type="search"], input[placeholder*="keyword" i], '
    'input[aria-label*="keyword" i]'
)


def hcl_card_selector(page):
    for selector in HCL_CARD_SELECTORS:
        try:
            if page.locator(selector).count():
                return selector
        except PlaywrightError:
            continue
    return HCL_CARD_SELECTORS[0]


def hcl_open_listing(page):
    page.goto(HCL_CAREERS_URL, wait_until="domcontentloaded", timeout=60000)
    hcl_handle_cookie_consent(page)
    page.locator(HCL_CARD_SELECTORS[0]).first.wait_for(state="visible", timeout=60000)


def hcl_card_urls(page):
    try:
        return page.locator(hcl_card_selector(page)).evaluate_all(
            "elements => elements.map(a => a.href)"
        )
    except PlaywrightError:
        return []


def hcl_search(page, role):
    """Type the role into HCLTech's own keyword box.

    Returns True only if the list of jobs really changed; False if the box was
    not found or the search did nothing (the caller then falls back to titles).
    """
    box = page.locator(HCL_SEARCH_INPUTS)
    before = hcl_card_urls(page)
    try:
        box.first.wait_for(state="visible", timeout=8000)
        box.first.fill(role)
        box.first.press("Enter")
    except PlaywrightError as error:
        print("HCLTech search box could not be used:", error)
        return False
    try:
        page.wait_for_load_state("domcontentloaded", timeout=30000)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(5000)
    after = hcl_card_urls(page)
    if after == before and after:
        print("HCLTech search did not change the list.")
        return False
    return True


def hcl_collect_pages(page):
    """Walk the result pages with the Next button. Returns {url: title}."""
    card_selector = hcl_card_selector(page)
    links = {}
    seen_page_fingerprints = set()
    pages_visited = 0
    actual_last_page = None

    try:
        while pages_visited < HCL_MAX_LISTING_PAGES:
            page_links = page.locator(card_selector).evaluate_all("""
                elements => elements.map(a => ({
                    title: (a.innerText || '').trim(),
                    url: a.href
                }))
            """)
            page_urls = tuple(
                squash(item.get("url", ""))
                for item in page_links
                if squash(item.get("url", ""))
            )

            if not page_urls:
                print("No job listings found on the current page; stopping pagination.")
                break
            if page_urls in seen_page_fingerprints:
                print(f"Repeated listing page; stopping after {pages_visited} pages.")
                break

            seen_page_fingerprints.add(page_urls)
            pages_visited += 1

            for item in page_links:
                job_url = squash(item.get("url", ""))
                if job_url and "/job/" in job_url:
                    links.setdefault(job_url, item.get("title", ""))

            if pages_visited == 1 or pages_visited % 5 == 0:
                print(f"Listing pages scanned: {pages_visited}/{HCL_MAX_LISTING_PAGES}; "
                      f"unique links: {len(links)}")

            page_numbers = page.locator("button[id^='goToPage']").evaluate_all("""
                buttons => buttons
                    .map(button => {
                        const match = button.id.match(/\\d+$/);
                        return match ? Number(match[0]) : 0;
                    })
                    .filter(number => number > 0)
            """)
            if page_numbers:
                actual_last_page = max(page_numbers)

            if actual_last_page and pages_visited >= actual_last_page:
                print("Reached the last listing page reported by HCLTech.")
                break

            next_page = page.locator("button#goToNextPageBtn")
            if not next_page.count() or next_page.is_disabled():
                print("HCLTech Next button is unavailable or disabled.")
                break

            next_page.click(timeout=10000)
            page.wait_for_function(
                """previousUrls => {
                    const currentUrls = Array.from(
                        document.querySelectorAll("a.jobCardTitle[href*='/job/'], a.jobTitle-link[href*='/job/']"),
                        link => link.href
                    );
                    return currentUrls.length > 0 &&
                        JSON.stringify(currentUrls) !== JSON.stringify(previousUrls);
                }""",
                arg=list(page_urls),
                timeout=30000,
            )
    except PlaywrightTimeoutError as error:
        print("Pagination stopped because Next did not change the listings:", error)
    except PlaywrightError as error:
        print("Pagination interrupted; continuing with collected links:", error)

    print(f"HCLTech pages read: {pages_visited} (limit {HCL_MAX_LISTING_PAGES}); "
          f"links: {len(links)}")
    return links


def scrape_hcl(browser, known_urls):
    print("\n=== HCLTECH (India) ===")
    print(f"Listing pages to read per search: {HCL_MAX_LISTING_PAGES}")

    page = browser.new_page()
    detail_page = None
    searched_links = {}     # found through HCLTech's own search: taken as they are
    fallback_links = {}     # search box unusable: filtered by title instead
    jobs = []

    try:
        for role in (HCL_ROLES or [""]):
            print(f"\n[HCLTech] Search: {role or '(all jobs)'}")
            try:
                hcl_open_listing(page)
                used_search = True
                if role:
                    used_search = hcl_search(page, role)
                    if not used_search:
                        print(f"HCLTech: reading the full list and matching titles to '{role}' instead.")
                try:
                    page.locator(hcl_card_selector(page)).first.wait_for(
                        state="visible", timeout=15000
                    )
                except PlaywrightTimeoutError:
                    print(f"HCLTech: no results for '{role}'.")
                    continue
                found = hcl_collect_pages(page)
            except Exception as error:
                print(f"HCLTech search '{role}' failed: {error}")
                continue

            for url, title in found.items():
                if used_search:
                    searched_links.setdefault(url, title)
                elif not title or loose_title_match(title, [role]):
                    fallback_links.setdefault(url, title)

        all_links = dict(fallback_links)
        all_links.update(searched_links)
        new_links = {
            url: title for url, title in all_links.items()
            if canonical_url(url) not in known_urls
        }
        print(f"\nHCLTech links found: {len(all_links)} | already stored: "
              f"{len(all_links) - len(new_links)} | to open now: {len(new_links)}")

        detail_page = browser.new_page()
        for index, (job_url, listing_title) in enumerate(new_links.items(), start=1):
            try:
                detail_page.goto(job_url, wait_until="domcontentloaded", timeout=60000)
                title_locator = detail_page.locator('[itemprop="title"]')
                title_locator.first.wait_for(state="visible", timeout=30000)

                location_locator = detail_page.locator(
                    'div.jobDisplayShell div.joblayouttoken[class*="marginBottomLarge"]'
                )
                description_locator = detail_page.locator('[itemprop="description"]')

                title = squash(title_locator.first.inner_text()) or squash(listing_title)
                raw_location = location_locator.first.inner_text() if location_locator.count() else ""
                city = hcl_clean_location(raw_location)
                if city == "India":
                    city = ""

                description_text = (
                    description_locator.first.inner_text() if description_locator.count() else ""
                )
                id_match = re.search(r"/(\d{4,})/?$", urlparse(job_url).path)

                jobs.append({
                    "Company": "HCLTech",
                    "Job_Title": title,
                    "Job_ID": id_match.group(1) if id_match else "",
                    "Country": "India",
                    "City": city,
                    "State": CITY_TO_STATE.get(city.lower(), ""),
                    "Posting_Date": "",     # HCLTech pages show no posting date
                    "Experience_Required": find_experience(description_text),
                    "Job_Description": hcl_clean_description(description_text),
                    "Job_URL": canonical_url(job_url),
                })
            except Exception as error:
                print(f"Job {index}/{len(new_links)} failed:", job_url, error)

            if index % 10 == 0 or index == len(new_links):
                print(f"HCL details processed: {index}/{len(new_links)}; scraped: {len(jobs)}")

    except Exception as error:
        print("HCLTech scraper error:", error)
    finally:
        if detail_page is not None:
            detail_page.close()
        page.close()

    print("HCLTech jobs successfully scraped:", len(jobs))
    return jobs


# ======================================================================
#  IBM
# ======================================================================
def ibm_jsonld_job_postings(page):
    found = []

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            types = value.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if any(str(item).lower() == "jobposting" for item in types):
                found.append(value)
            for key, child in value.items():
                if key in {"@graph", "mainEntity", "itemListElement"}:
                    visit(child)

    for raw in page.locator('script[type="application/ld+json"]').all_inner_texts():
        try:
            visit(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            continue
    return found


def ibm_location_list(value):
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def ibm_country_is_india(value):
    if isinstance(value, dict):
        value = value.get("name") or value.get("identifier")
    return clean_text(value).casefold() in {"india", "in", "ind"}


def ibm_india_places(posting):
    places = []
    for place in ibm_location_list(posting.get("jobLocation")):
        address = place.get("address")
        if not isinstance(address, dict) or not ibm_country_is_india(address.get("addressCountry")):
            continue
        city = clean_text(address.get("addressLocality"))
        state = clean_text(address.get("addressRegion")) or infer_state(city)
        pair = (city, state)
        if pair not in places:
            places.append(pair)
    return places


def ibm_title_matches(title):
    return True     # IBM's own search already narrowed the results to the role


def ibm_card_data(card):
    title = clean_text(card.locator(".bx--card__heading").inner_text())
    url = urljoin(IBM_JOB_HOST, card.get_attribute("href") or "")
    return {"job_title": title, "job_url": url}


def ibm_extract_posting(page, card_data, today):
    page.goto(card_data["job_url"], wait_until="domcontentloaded", timeout=90000)
    postings = ibm_jsonld_job_postings(page)
    if not postings:
        return None, "missing_jobposting_jsonld"

    posting = postings[0]
    posted = parse_date(posting.get("datePosted"))
    if posted is None:
        return None, "missing_posted_date"
    if not today - timedelta(days=IBM_LOOKBACK_DAYS) <= posted <= today:
        return None, "outside_date_window"

    india_places = ibm_india_places(posting)
    if not india_places:
        return None, "missing_or_non_india_country"

    cities = list(dict.fromkeys(city for city, _ in india_places if city))
    states = list(dict.fromkeys(state for _, state in india_places if state))

    identifier = posting.get("identifier")
    if isinstance(identifier, dict):
        identifier = identifier.get("value") or identifier.get("name")
    description = clean_text(posting.get("description"))

    return {
        "Company": "IBM",
        "Job_Title": clean_text(posting.get("title")) or card_data["job_title"],
        "Job_ID": clean_text(identifier),
        "Country": "India",
        "City": ", ".join(cities),
        "State": ", ".join(states),
        "Posting_Date": posted.isoformat(),
        "Experience_Required": find_experience(description),
        "Job_Description": description,
        "Job_URL": canonical_url(card_data["job_url"]),
    }, "qualified"


def ibm_wait_for_search(page, action):
    with page.expect_response(
        lambda response: "search/api/v2" in response.url and response.request.method == "POST",
        timeout=60000,
    ) as response_info:
        action()
    response = response_info.value
    if not response.ok:
        raise RuntimeError(f"IBM search API returned HTTP {response.status}")
    page.locator(IBM_SEARCH_CARD).first.wait_for(state="visible", timeout=60000)


def ibm_configure_search(page):
    india_filter = page.locator('a[data-key="India"]')
    if india_filter.count() == 0:
        raise RuntimeError("IBM Careers did not render the India location filter.")
    if not india_filter.is_visible():
        location_accordion = page.get_by_role("button", name="Location", exact=True)
        if location_accordion.count() == 0:
            raise RuntimeError("Could not find IBM's Location filter accordion.")
        location_accordion.click()
        india_filter.wait_for(state="visible", timeout=15000)
    checkbox = india_filter.locator('input[aria-label="India"]')
    if not checkbox.is_checked():
        ibm_wait_for_search(page, india_filter.click)

    page_sizes = page.locator("select")
    if page_sizes.count() < 2:
        raise RuntimeError("Could not find IBM's page-size and sorting controls.")
    if page_sizes.nth(0).input_value() != IBM_PAGE_SIZE:
        ibm_wait_for_search(page, lambda: page_sizes.nth(0).select_option(IBM_PAGE_SIZE))

    sort_select = page.locator("select").nth(1)
    if sort_select.locator('option[value="dcdate_desc"]').count():
        try:
            if sort_select.input_value() != "dcdate_desc":
                ibm_wait_for_search(page, lambda: sort_select.select_option("dcdate_desc"))
        except PlaywrightTimeoutError as error:
            print(f"  Could not confirm newest-first sorting; continuing: {error}")


def ibm_submit_role_search(page, role):
    query = page.locator('input[name="q"]')
    submit = page.locator('button[data-qa="submit"]')
    if query.count() == 0 or submit.count() == 0:
        raise RuntimeError("IBM Careers search box or submit button was not found.")
    ibm_wait_for_search(page, lambda: (query.fill(role), submit.click()))


def ibm_click_page(page, page_number):
    page_link = page.locator(
        f'.ibm--pagination__pagelinks [aria-label="Page {page_number}"]'
    )
    if page_link.count() == 0:
        return False
    ibm_wait_for_search(page, page_link.first.click)
    return True


def ibm_print_debug(page, role, reason):
    try:
        # Selector kept in a variable: a backslash inside an f-string expression
        # is a SyntaxError before Python 3.12.
        detail_selector = 'a[href*="JobDetail"]'
        print(f"\n[DEBUG] {reason} (search role: {role})")
        print(f"  Page URL: {page.url}")
        print(f"  Job card selector {IBM_SEARCH_CARD!r}: {page.locator(IBM_SEARCH_CARD).count()}")
        print(f"  Job title selector '.bx--card__heading': "
              f"{page.locator('.bx--card__heading').count()}")
        print(f"  Job-detail links: {page.locator(detail_selector).count()}")
        print(f"  Pagination selector '.ibm--pagination': "
              f"{page.locator('.ibm--pagination').count()}")
        print(f"  Page text: {page.locator('body').inner_text()[:1200]}")
    except Exception as error:
        print(f"  Could not collect page diagnostics: {error}")


def scrape_ibm(browser, known_urls):
    today = today_ist()
    cutoff = today - timedelta(days=IBM_LOOKBACK_DAYS)
    print(f"\n=== IBM (India, posted {cutoff.isoformat()} through {today.isoformat()}) ===")
    print(f"Roles: {', '.join(IBM_ROLE_TITLES)} | maximum pages per role: {IBM_MAX_PAGES_PER_ROLE}")

    stats = Counter()
    extracted = {}                      # canonical url -> job
    diagnostic_role = IBM_ROLE_TITLES[0]
    # A normal browser identity: headless Chromium announces itself as "HeadlessChrome",
    # which some sites answer with an empty page.
    context = browser.new_context(
        locale="en-IN", user_agent=USER_AGENT, viewport={"width": 1366, "height": 900}
    )
    page = context.new_page()
    try:
        page.goto(IBM_CAREERS_URL, wait_until="domcontentloaded", timeout=90000)
        try:
            page.get_by_role("button", name="Accept All").click(timeout=8000)
        except Exception:
            pass                        # no cookie banner this time
        try:
            page.locator(IBM_SEARCH_CARD).first.wait_for(state="visible", timeout=90000)
        except PlaywrightTimeoutError as error:
            ibm_print_debug(page, diagnostic_role, f"Initial results did not load: {error}")
            print("IBM: no rendered job cards, nothing scraped. If this repeats, set "
                  '"headless": false for "ibm" in config.json and run again.')
            return []

        ibm_configure_search(page)
        detail_page = context.new_page()

        for role in IBM_ROLE_TITLES:
            diagnostic_role = role
            print(f"\n[IBM] Searching role: {role}")
            try:
                ibm_submit_role_search(page, role)
                pages_visited = 0
                old_in_a_row = 0
                stop_role = False
                for page_number in range(1, IBM_MAX_PAGES_PER_ROLE + 1):
                    if stop_role:
                        break
                    if page_number > 1 and not ibm_click_page(page, page_number):
                        break
                    pages_visited += 1
                    cards = page.locator(IBM_SEARCH_CARD)
                    card_count = cards.count()
                    stats["cards_seen"] += card_count
                    print(f"  Page {page_number}: {card_count} rendered cards")

                    page_cards = []
                    for index in range(card_count):
                        try:
                            item = ibm_card_data(cards.nth(index))
                        except Exception as error:
                            stats["card_errors"] += 1
                            print(f"  Could not read card {index + 1}: {error}")
                            continue
                        if item["job_title"] and item["job_url"]:
                            page_cards.append(item)

                    for item in page_cards:
                        if not ibm_title_matches(item["job_title"]):
                            continue
                        stats["role_title_matches"] += 1
                        norm = canonical_url(item["job_url"])
                        if norm in known_urls or norm in extracted:
                            stats["duplicates_skipped"] += 1
                            continue
                        stats["detail_pages_opened"] += 1
                        try:
                            row, reason = ibm_extract_posting(detail_page, item, today)
                        except Exception as error:
                            stats["detail_errors"] += 1
                            print(f"  Detail page failed for {item['job_title']!r}: {error}")
                            continue
                        if row is None:
                            stats["detail_not_qualified"] += 1
                            stats[reason] += 1
                            old_in_a_row = old_in_a_row + 1 if reason == "outside_date_window" else 0
                            if old_in_a_row >= IBM_STOP_AFTER_OLD:
                                stop_role = True
                                print(f"  {IBM_STOP_AFTER_OLD} jobs in a row are older than the "
                                      f"window; stopping '{role}' here (list is newest first).")
                                break
                            continue
                        old_in_a_row = 0
                        extracted[norm] = row
                        stats["extracted_qualified"] += 1
                        print(f"  Extracted: {row['Job_Title']} | {row['City']} | "
                              f"{row['Posting_Date']}")

                print(f"  Pages visited for {role}: {pages_visited}")
            except Exception as error:
                stats["role_search_errors"] += 1
                print(f"  Search failed for {role}; continuing with other roles: {error}")
    finally:
        try:
            context.close()
        except Exception:
            pass

    print(f"IBM cards seen: {stats['cards_seen']} | title matches: {stats['role_title_matches']} | "
          f"detail pages opened: {stats['detail_pages_opened']} | qualified: {stats['extracted_qualified']}")
    print(f"IBM filtered out: missing structured data {stats['missing_jobposting_jsonld']}, "
          f"missing date {stats['missing_posted_date']}, outside window {stats['outside_date_window']}, "
          f"non-India {stats['missing_or_non_india_country']}, duplicates {stats['duplicates_skipped']}, "
          f"errors {stats['card_errors'] + stats['detail_errors'] + stats['role_search_errors']}")
    return list(extracted.values())


# ======================================================================
#  WIPRO
# ======================================================================
def wipro_listing_city_state(record):
    response = record.get("response", {})
    cities = response.get("sfstd_jobLocation_obj") or []
    states = response.get("jobLocationState") or []
    if isinstance(cities, str):
        cities = [cities]
    if isinstance(states, str):
        states = [states]
    city = clean_text(cities[0]) if cities else ""
    state = clean_text(states[0]) if states else ""
    return city, state


def wipro_listing_url(record):
    response = record.get("response", {})
    job_id = clean_text(response.get("id"))
    title = clean_text(response.get("urlTitle"))
    if not job_id or not title:
        return ""
    return canonical_url(f"{WIPRO_CAREERS_URL}/job/{title}/{job_id}-en_US")


def wipro_collect_listings(request_context, keywords=""):
    records = []
    page_number = 0
    total_jobs = 0

    while page_number < WIPRO_MAX_LISTING_PAGES:
        payload = {
            "locale": "en_US",
            "pageNumber": page_number,
            "sortBy": "",
            "keywords": keywords,
            "location": "",
            "facetFilters": {},
            "brand": "",
            "skills": [],
            "categoryId": 0,
            "alertId": "",
            "rcmCandidateId": "",
        }
        response = None
        for attempt in range(1, 4):
            try:
                response = request_context.post(WIPRO_API_URL, data=payload, timeout=60000)
                break
            except PlaywrightError as error:
                if attempt == 3:
                    raise
                print(f"Wipro listing page {page_number + 1} attempt {attempt}/3 failed ({error}); retrying...")
                time.sleep(2 * attempt)
        if not response.ok:
            raise RuntimeError(f"Wipro jobs API returned HTTP {response.status}: {response.url}")

        data = response.json()
        page_records = data.get("jobSearchResult") or []
        if not page_records:
            break

        records.extend(page_records)
        total_jobs = int(data.get("totalJobs") or len(records))
        if page_number == 0 or (page_number + 1) % 20 == 0:
            print(f"Listing page {page_number + 1} collected; records so far: "
                  f"{len(records)} of {total_jobs}")

        page_number += 1
        if len(records) >= total_jobs:
            break

    print(f"Wipro listing finished: {len(records)} records over {page_number} pages")
    if page_number >= WIPRO_MAX_LISTING_PAGES:
        print("Reached WIPRO_MAX_LISTING_PAGES; raise it if the API reports more jobs.")

    unique = {}
    for record in records:
        url = wipro_listing_url(record)
        if url:
            unique.setdefault(url, record)
    return unique


def wipro_extract_detail(page, detail_url, record, cutoff_date, today):
    response = record.get("response", {})
    for attempt in range(1, WIPRO_MAX_DETAIL_ATTEMPTS + 1):
        try:
            page.goto(detail_url, wait_until="domcontentloaded", timeout=60000)
            page.locator("body").wait_for(state="visible", timeout=30000)
            try:
                page.locator(".jobColumnOne").first.wait_for(state="visible", timeout=30000)
            except PlaywrightError:
                pass

            raw = page.locator("body").inner_text()   # keeps newlines for labelled fields
            text = clean_text(raw)

            posting_date = parse_date(extract_labeled_value(raw, "Posting Start Date"), month_first=True)
            if not posting_date:
                posting_date = parse_date(response.get("unifiedStandardStart"), month_first=True)
            if not posting_date or not (cutoff_date <= posting_date <= today):
                return None

            title = extract_labeled_value(raw, "Job Title", max_len=200) or clean_text(
                response.get("unifiedStandardTitle")
            )
            list_city, list_state = wipro_listing_city_state(record)
            city = extract_labeled_value(raw, "City") or list_city
            state = extract_labeled_value(raw, "State/Province") or list_state
            if not state:
                state = infer_state(city)

            if WIPRO_INDIA_ONLY:
                country_text = (
                    extract_labeled_value(raw, "Country/Region")
                    or extract_labeled_value(raw, "Country")
                )
                if country_text:
                    if "india" not in country_text.casefold():
                        return None
                elif city.casefold() not in CITY_TO_STATE:
                    return None     # country unknown and not a known Indian city

            experience_line = extract_labeled_value(raw, "Experience", max_len=100)
            experience = find_experience(experience_line) or find_experience(text)

            description = ""
            try:
                column = page.locator(".jobColumnOne")
                if column.count():
                    description = clean_text(column.first.inner_text())
                if not description:
                    description = clean_text(page.locator("main").inner_text())
            except PlaywrightError:
                pass

            if description:
                start = -1
                for marker in ("Wipro Limited", "Role Purpose", "Job Description"):
                    position = description.find(marker)
                    if position >= 0:
                        start = position
                        break
                if start >= 0:
                    description = description[start:].strip()

                end = -1
                for marker in ("Apply now", "Information at a Glance", "Get Job Alerts"):
                    position = description.rfind(marker)
                    if position >= 0 and (end < 0 or position > end):
                        end = position
                if end >= 0:
                    description = description[:end].strip()

            description = clean_text(description)
            if description.casefold() in {"job description", "na", "n/a"}:
                description = ""
            if not description:
                print(f"Job description unavailable: {detail_url}")

            return {
                "Company": "Wipro",
                "Job_Title": title,
                "Job_ID": clean_text(response.get("id")),
                "Country": "India",
                "City": city,
                "State": state,
                "Posting_Date": posting_date.isoformat(),
                "Experience_Required": experience,
                "Job_Description": description,
                "Job_URL": detail_url,      # listing URL (stable), not the apply link
            }
        except PlaywrightError as error:
            print(f"Detail attempt {attempt}/{WIPRO_MAX_DETAIL_ATTEMPTS} failed for {detail_url}: {error}")
    return None


def scrape_wipro(browser, known_urls):
    today = today_ist()
    cutoff_date = today - timedelta(days=WIPRO_LAST_N_DAYS)
    print(f"\n=== WIPRO (posted {cutoff_date.isoformat()} through {today.isoformat()}) ===")

    jobs = []
    context = browser.new_context()
    page = None
    try:
        listings = {}
        for role in (WIPRO_ROLES or [""]):
            print(f"Wipro search: {role or '(all jobs)'}")
            for url, record in wipro_collect_listings(context.request, role).items():
                listings.setdefault(url, record)
        print(f"Unique job URLs from listing API: {len(listings)}")

        page = context.new_page()
        stats = Counter()
        for detail_url, record in listings.items():
            if detail_url in known_urls:
                stats["already_stored"] += 1
                continue
            posted = parse_date(
                record.get("response", {}).get("unifiedStandardStart"), month_first=True
            )
            if posted and not (cutoff_date <= posted <= today):
                stats["outside_date_window"] += 1
                continue
            stats["in_date_window"] += 1
            stats["detail_pages_opened"] += 1
            job = wipro_extract_detail(page, detail_url, record, cutoff_date, today)
            if job:
                jobs.append(job)
            if stats["detail_pages_opened"] % 25 == 0:
                print(f"Wipro detail pages opened: {stats['detail_pages_opened']} | "
                      f"collected: {len(jobs)}")

        print(f"Wipro: {len(listings)} listings | already stored {stats['already_stored']} | "
              f"outside {WIPRO_LAST_N_DAYS}-day window {stats['outside_date_window']} | "
              f"in window {stats['in_date_window']} | opened {stats['detail_pages_opened']}")
    finally:
        try:
            context.close()
        except Exception:
            pass

    print(f"Wipro: {len(jobs)} jobs collected")
    return jobs


# ======================================================================
#  ZOHO
# ======================================================================
def scrape_zoho(browser, known_urls):
    print(f"\n=== ZOHO ({ZOHO_CAREERS_URL}) ===")
    context = browser.new_context(user_agent=USER_AGENT)
    page = context.new_page()
    jobs = []

    try:
        try:
            page.goto(ZOHO_CAREERS_URL, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(".joblist-card", timeout=15000)
        except Exception as error:
            print(f"Zoho: error loading page: {error}")
            return []

        # Read everything we need from the cards first, so no element handle
        # is used after we start navigating other pages.
        listing = []
        for card in page.query_selector_all(".joblist-card"):
            title_el = card.query_selector("a.cw-2-title")
            title = (title_el.inner_text() if title_el else "").strip()
            href = title_el.get_attribute("href") if title_el else ""
            if not title or not href:
                continue
            text_el = card.query_selector(".card-text")
            listing.append({
                "title": title,
                "url": canonical_url(urljoin(ZOHO_CAREERS_URL, href)),
                "summary": text_el.inner_text().strip() if text_el else "",
            })
        print(f"Found {len(listing)} active job opening(s) on Zoho Careers.")

        new_items = []
        for item in listing:
            if item["url"] in known_urls:
                continue
            # Zoho's list has no search, so match the role against the title here.
            if not loose_title_match(item["title"], ZOHO_ROLES):
                continue
            new_items.append(item)
        print(f"Zoho jobs to open now: {len(new_items)} (already stored or filtered: "
              f"{len(listing) - len(new_items)})")

        for index, item in enumerate(new_items, start=1):
            description = clean_multiline(item["summary"])
            header_text = ""

            if ZOHO_FETCH_DETAILS:
                print(f"[{index}/{len(new_items)}] Fetching details: {item['title']} ...")
                detail_page = None
                try:
                    detail_page = context.new_page()
                    detail_page.goto(item["url"], wait_until="domcontentloaded", timeout=30000)

                    desc_el = detail_page.query_selector(
                        ".cw-jobdescription, [class*='jobdesc'], [class*='description']"
                    )
                    if desc_el:
                        description = clean_multiline(desc_el.inner_text()) or description

                    info_el = detail_page.query_selector(".cw-jobheader-information")
                    if info_el:
                        header_text = info_el.inner_text().strip()
                except Exception as error:
                    print(f"   Warning: could not fetch details for {item['title']}: {error}")
                finally:
                    if detail_page is not None:
                        try:
                            detail_page.close()
                        except Exception:
                            pass

            # Cities: trust the job header first; fall back to the description text.
            found = []
            for haystack in (header_text, description):
                found = [
                    c for c in ZOHO_CITIES
                    if re.search(rf"\b{re.escape(c)}\b", haystack, re.I)
                ]
                if found:
                    break
            id_match = re.search(r"/(\d{10,})", item["url"])

            jobs.append({
                "Company": "Zoho",
                "Job_Title": item["title"],
                "Job_ID": id_match.group(1) if id_match else "",
                "Country": "India",
                "City": ", ".join(found),
                "State": infer_state(", ".join(found)),
                "Posting_Date": "",          # Zoho pages show no posting date
                "Experience_Required": find_experience(description),
                "Job_Description": description,
                "Job_URL": item["url"],
            })
    finally:
        try:
            context.close()
        except Exception:
            pass

    print(f"Zoho: {len(jobs)} jobs collected")
    return jobs


# ======================================================================
#  STORAGE (shared)
# ======================================================================
ILLEGAL_XLSX_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def init_db(database_path):
    """Create the table, and add any column an older version of the DB lacks."""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                Company TEXT, Job_Title TEXT, Job_ID TEXT, Country TEXT,
                City TEXT, State TEXT, Posting_Date TEXT,
                Experience_Required TEXT, Job_Description TEXT,
                Job_URL TEXT UNIQUE, Scraped_On TEXT
            )
            """
        )
        existing = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
        for column in COLUMNS:
            if column not in existing:
                connection.execute(f'ALTER TABLE jobs ADD COLUMN "{column}" TEXT')
                print(f"Database migrated: added column {column}")
        try:
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_job_url ON jobs (Job_URL)"
            )
        except sqlite3.IntegrityError as error:
            print("Could not create the unique index (duplicate URLs already stored):", error)


def load_known_urls(database_path):
    with closing(sqlite3.connect(database_path)) as connection, connection:
        return {
            canonical_url(row[0])
            for row in connection.execute("SELECT Job_URL FROM jobs")
            if row[0]
        }


def insert_rows(rows, database_path):
    """INSERT OR IGNORE. Returns the list of Job_URLs that were really new."""
    inserted = []
    column_names = ", ".join(f'"{column}"' for column in COLUMNS)
    placeholders = ", ".join("?" for _ in COLUMNS)
    sql = f"INSERT OR IGNORE INTO jobs ({column_names}) VALUES ({placeholders})"
    with closing(sqlite3.connect(database_path)) as connection, connection:
        for row in rows:
            values = [str(row.get(column) or "") for column in COLUMNS]
            values[COLUMNS.index("Job_URL")] = canonical_url(row.get("Job_URL"))
            if not values[COLUMNS.index("Job_URL")]:
                continue
            if connection.execute(sql, values).rowcount == 1:
                inserted.append(values[COLUMNS.index("Job_URL")])
    return inserted


def import_old_csv(csv_path, database_path):
    """One-way migration: rows in an existing CSV that the DB lacks are added to it."""
    if not os.path.exists(csv_path):
        return 0
    try:
        old = pd.read_csv(csv_path, encoding="utf-8-sig", dtype=str).fillna("")
    except Exception as error:
        print("Could not read existing CSV:", error)
        return 0
    if "Job_URL" not in old.columns:
        return 0
    for column in COLUMNS:
        if column not in old.columns:
            old[column] = ""
    added = insert_rows(old[COLUMNS].to_dict("records"), database_path)
    if added:
        print(f"Imported {len(added)} job(s) from the old CSV into the database.")
    return len(added)


def read_everything(database_path):
    with closing(sqlite3.connect(database_path)) as connection, connection:
        return pd.read_sql_query(
            "SELECT * FROM jobs ORDER BY Company, Posting_Date DESC, Job_Title", connection
        )


def export_csv(df, csv_path):
    """Full snapshot of the DB; falls back to a new file name if the CSV is locked."""
    try:
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        return csv_path
    except PermissionError:
        alternate = csv_path.with_name(f"{csv_path.stem}_{datetime.now(IST):%Y%m%d_%H%M%S}.csv")
        df.to_csv(alternate, index=False, encoding="utf-8-sig")
        print(f"{csv_path.name} is locked; saved the snapshot to {alternate.name} instead.")
        return alternate


def export_excel(df, xlsx_path):
    """Full snapshot with frozen header, filter and sized columns."""
    df = df.copy()
    for column in df.columns:
        df[column] = df[column].map(
            lambda v: ILLEGAL_XLSX_CHARS.sub("", v)[:32000] if isinstance(v, str) else v
        )
    try:
        with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Jobs", index=False)
            sheet = writer.sheets["Jobs"]
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for column in sheet.columns:
                longest = max(len(str(c.value)) if c.value is not None else 0 for c in column[:200])
                sheet.column_dimensions[column[0].column_letter].width = min(max(longest + 3, 15), 60)
        print("Excel saved at:", xlsx_path)
    except PermissionError:
        print("Close", xlsx_path, "in Excel and run again to refresh it.")
    except Exception as error:
        print("Excel export failed (CSV and DB are fine):", error)


# ======================================================================
#  MAIN
# ======================================================================
SCRAPERS = {
    "infosys": scrape_infosys,
    "hcl": scrape_hcl,
    "ibm": scrape_ibm,
    "wipro": scrape_wipro,
    "zoho": scrape_zoho,
}


def main():
    init_db(DB_PATH)
    import_old_csv(CSV_PATH, DB_PATH)
    known_urls = load_known_urls(DB_PATH)
    print(f"Already stored: {len(known_urls)} jobs")

    today = today_ist().isoformat()
    added_by_company = Counter()
    scraped_by_company = {}
    failures = {}

    with sync_playwright() as playwright:
        for name in COMPANIES_TO_RUN:
            scraper = SCRAPERS.get(name)
            if scraper is None:
                print(f"Unknown company '{name}' - choose from {sorted(SCRAPERS)}")
                continue

            browser = None
            try:
                browser = playwright.chromium.launch(
                    headless=HEADLESS_BY_COMPANY.get(name, True),
                    args=["--disable-blink-features=AutomationControlled"],
                )
                jobs = scraper(browser, known_urls)
                scraped_by_company[name] = len(jobs)

                # Save straight away so a later company failing cannot lose this data.
                for job in jobs:
                    job["Scraped_On"] = today
                new_urls = insert_rows(jobs, DB_PATH)
                known_urls.update(new_urls)
                added_by_company[name] = len(new_urls)
            except Exception as error:      # one company failing must not stop the others
                failures[name] = str(error)
                print(f"{name} failed:", error)
            finally:
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass

    everything = read_everything(DB_PATH)
    csv_target = export_csv(everything, CSV_PATH)
    export_excel(everything, XLSX_PATH)

    print("\n" + "=" * 50)
    print("Total jobs in DB:", len(everything))
    print("New jobs added  :", sum(added_by_company.values()))
    for name in COMPANIES_TO_RUN:
        if name in scraped_by_company:
            print(f"   {name:8s} scraped {scraped_by_company[name]:4d} | new {added_by_company[name]:4d}")
    for name, error in failures.items():
        print(f"   {name:8s} FAILED: {error}")
    print("CSV saved at    :", csv_target)
    print("SQLite DB       :", DB_PATH)
    if not sum(added_by_company.values()):
        print("\nNo new jobs were added this run.")
        if failures or not any(scraped_by_company.values()):
            print(f"If this is unexpected, check the messages above (Infosys details: {DIAG_DIR}/).")
    print("=" * 50)


if __name__ == "__main__":
    main()
