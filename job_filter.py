"""
Title and description filter for the multi-board scraper.

The scraper searches broadly, then keep() narrows the results: a job needs a relevant
title AND a technical description (or, for an odd title, a very strong description).
"""

import re

TITLE_PATTERNS = [
    r"\brev(enue)?\s*ops?\b", r"\brevenue operations\b",
    r"\bgtm\b", r"\bgo[- ]to[- ]market\b",
    r"\bgrowth\b", r"\bmarketing (ops|operations|engineer|technolog\w*|automation)\b",
    r"\bmartech\b", r"\bsales (ops|operations)\b", r"\bdemand gen(eration)?\b",
    r"\blifecycle\b", r"\bcrm\b", r"\b(hubspot|salesforce|marketo)\b",
    r"\bautomation engineer\b", r"\bbiz ?ops\b|\bbusiness operations\b",
]

# weight = how strongly the term signals the technical side of the role
DESC_KEYWORDS = {
    r"\bclay\b": 3, r"\bn8n\b": 3, r"\bzapier\b": 2, r"\bmake\.com\b": 2,
    r"\bhubspot\b": 2, r"\bsalesforce\b": 2, r"\benrichment\b": 3,
    r"\bwebhooks?\b": 3, r"\bapis?\b": 2, r"\bpython\b": 3, r"\bsql\b": 2,
    r"\b(llm|gpt|ai agents?|openai|claude)\b": 3, r"\boutbound\b": 2,
    r"\blead scoring\b": 3, r"\battribution\b": 2, r"\bga4\b": 2,
    r"\bdbt\b|\bbigquery\b|\bsnowflake\b": 2, r"\breverse etl\b|\bhightouch\b|\bcensus\b": 3,
    r"\bsmartlead\b|\binstantly\b|\bapollo\b": 2,
}

NEGATIVE_TITLE = [
    r"\baccount executive\b", r"\b(sdr|bdr)\b", r"\bsales representative\b",
    r"\brecruit\w*\b", r"\bintern(ship)?\b", r"\bdirector\b|\bvp\b|\bhead of\b",
    r"\bsales development\b", r"\bbusiness development representative\b",
    r"\binside sales\b", r"\btele-?caller\b",
]

LOCATIONS = [r"\bindia\b", r"\bbengaluru\b", r"\bbangalore\b", r"\bremote\b"]

MAX_EXPERIENCE_YEARS = 5

# What the scraper pulls from the boards (broad on purpose; keep() narrows afterwards)
MAX_AGE_DAYS = 30
YC_ROLES = ["marketing", "operations", "sales-manager"]
SEARCH_KEYWORDS = [
    "revops", "revenue operations", "gtm", "go-to-market", "growth",
    "marketing operations", "sales operations", "marketing automation",
    "demand generation", "business operations", "martech", "crm",
    "automation engineer", "lifecycle", "hubspot", "salesforce",
]

# "3-5 years of experience", "7+ yrs experience", "experience: 4 years"
YEARS_BEFORE = re.compile(
    r"(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2})?\s*(?:years?|yrs?)\b[^.\n]{0,40}?\bexperience", re.I)
YEARS_AFTER = re.compile(
    r"\bexperience\b[^.\n\d]{0,20}?(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2})?\s*(?:years?|yrs?)\b", re.I)


def matches(patterns, text):
    return any(re.search(p, text, re.I) for p in patterns)


def desc_score(text):
    return sum(w for p, w in DESC_KEYWORDS.items() if re.search(p, text, re.I))


def required_years(text):
    """Highest minimum years of experience the text asks for, or None if it names none."""
    found = [int(m.group(1)) for rx in (YEARS_BEFORE, YEARS_AFTER) for m in rx.finditer(text)]
    return max(found) if found else None


def keep(job, min_score=6, rescue_score=10):
    title, desc = job["title"], job.get("description", "")
    if matches(NEGATIVE_TITLE, title):
        return False
    years = required_years(f"{title}. {desc}")
    if years is not None and years > MAX_EXPERIENCE_YEARS:
        return False
    if not matches(LOCATIONS, f"{job.get('location', '')} {job.get('workplace', '')}"):
        return False
    if not desc.strip():
        return matches(TITLE_PATTERNS, title)  # board gave no description: judge by title alone
    score = desc_score(desc)
    if matches(TITLE_PATTERNS, title):
        return score >= min_score          # relevant title, but must be technical
    return score >= rescue_score           # odd title, rescued by a strong description
