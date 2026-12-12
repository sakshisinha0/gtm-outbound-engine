#!/usr/bin/env python3
"""
Multi-board job scraper for the GTM Outbound Engine.

Pulls jobs that match the ICP in job_filter.py from several job boards and writes one CSV
with the columns: job board, title, company name, job link, company domain.

  hiringcafe  Fetched with curl_cffi (impersonates Chrome, so no browser or security
              check). The jobs and company domain come from the page's embedded JSON.
  himalayas   Public API. No domain in the data, so it comes from the name lookup.
  yc          Work at a Startup. The domain comes from the company's YC page.
  linkedin    Public guest search (no login). Domain comes from the name lookup.

Search terms come from SEARCH_KEYWORDS in job_filter.py (broad on purpose). Results are
then narrowed by job_filter.keep() (title, description score, location, experience)
and MAX_AGE_DAYS. Jobs whose board gives no company
domain get one from a free company-name lookup (Clearbit autocomplete), accepted only
when the result's name exactly matches the company; otherwise the domain stays blank.

Setup:
    pip install curl_cffi

Usage:
    python multi_board_scrape.py
    python multi_board_scrape.py --boards hiringcafe,yc
    python multi_board_scrape.py --out board_jobs.csv
"""

import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone

from curl_cffi import requests as curl_requests

import company_domains
import job_filter
import job_signals

BOARDS = ["hiringcafe", "himalayas", "yc", "linkedin"]
CSV_COLUMNS = ["job board", "title", "company name", "job link", "company domain"]

# ---------------------------------------------------------------------------
# Board: HiringCafe (curl_cffi)
# ---------------------------------------------------------------------------

def hiringcafe_url(keyword, max_age_days):
    state = json.dumps({"searchQuery": keyword, "dateFetchedPastNDays": max_age_days},
                       separators=(",", ":"))
    return "https://hiringcafe.com/classic?searchState=" + urllib.parse.quote(state)


def fetch_hiringcafe(url):
    """Fetch with a real Chrome TLS fingerprint, which gets past Cloudflare without a browser."""
    return curl_requests.get(url, impersonate="chrome", timeout=30).text


def normalize_hiringcafe(page_html):
    """The search page embeds its jobs as JSON in __NEXT_DATA__ (server-side rendered)."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_html, re.S)
    if not m:
        raise ValueError("no __NEXT_DATA__ found (security check or page format changed)")
    hits = json.loads(m.group(1))["props"]["pageProps"].get("ssrHits", [])
    jobs = []
    for hit in hits:
        info = hit.get("job_information") or {}
        data = hit.get("v5_processed_job_data") or {}
        company = hit.get("enriched_company_data") or {}
        jobs.append({
            "board": "HiringCafe",
            "company": company.get("name") or data.get("company_name") or "",
            "title": info.get("title") or data.get("core_job_title") or "",
            "location": data.get("formatted_workplace_location") or "",
            "workplace": (data.get("workplace_type") or "").lower(),
            "date": None,  # estimated_publish_date can predate the search window; the search itself is limited to the max age
            "url": f"https://hiringcafe.com/job/{hit['requisition_id']}" if hit.get("requisition_id") else "",
            "domain": domain_of(company.get("homepage_uri") or data.get("company_website") or ""),
            # HiringCafe has no full job text; its extracted summary and tool list stand in for it
            "description": " ".join([data.get("requirements_summary") or "",
                                     *(data.get("technical_tools") or []),
                                     *(data.get("role_activities") or [])]),
        })
    return jobs


def pull_hiringcafe(keywords, max_age_days, fetch=fetch_hiringcafe):
    jobs, errors = [], []
    for keyword in keywords:
        try:
            job_signals.pause(job_signals.fetch_text)
            jobs.extend(normalize_hiringcafe(fetch(hiringcafe_url(keyword, max_age_days))))
        except Exception as e:  # one bad keyword shouldn't stop the run
            errors.append(f"hiringcafe '{keyword}': {e}")
    return jobs, errors


# ---------------------------------------------------------------------------
# Board: LinkedIn (public guest search, no login)
# ---------------------------------------------------------------------------

LINKEDIN_PAGE_SIZE = 25
LINKEDIN_MAX_PAGES = 2


def linkedin_url(keyword, max_age_days, start):
    query = urllib.parse.urlencode({"keywords": keyword, "location": "Worldwide",
                                    "f_TPR": f"r{max_age_days * 86400}", "start": start})
    return f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?{query}"


def _linkedin_text(card, cls):
    m = re.search(rf'class="[^"]*{cls}[^"]*"[^>]*>([\s\S]*?)</(?:h3|h4|span|a)>', card)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(m.group(1)))).strip() if m else ""


def normalize_linkedin(page_html):
    """The guest endpoint returns an HTML fragment with one <li> per job."""
    jobs = []
    for card in page_html.split("<li>")[1:]:
        m = (re.search(r'class="base-card__full-link[^"]*"[^>]*href="([^"]+)"', card)
             or re.search(r'href="([^"]+)"[^>]*class="base-card__full-link', card))
        d = re.search(r'<time[^>]*datetime="([^"]+)"', card)
        jobs.append({
            "board": "LinkedIn",
            "company": _linkedin_text(card, "base-search-card__subtitle"),
            "title": _linkedin_text(card, "base-search-card__title"),
            "location": _linkedin_text(card, "job-search-card__location"),
            "workplace": "",
            "date": job_signals.parse_date(d.group(1)) if d else None,
            "url": html.unescape(m.group(1)).split("?")[0] if m else "",
            "domain": "",
            "description": "",
        })
    return jobs


def pull_linkedin(keywords, max_age_days):
    jobs, errors = [], []
    for keyword in keywords:
        for page in range(LINKEDIN_MAX_PAGES):
            try:
                job_signals.pause(job_signals.fetch_text)
                batch = normalize_linkedin(job_signals.fetch_text(
                    linkedin_url(keyword, max_age_days, page * LINKEDIN_PAGE_SIZE)))
            except Exception as e:  # LinkedIn rate-limits with HTTP 429
                errors.append(f"linkedin '{keyword}' page {page + 1}: {e}")
                break
            if not batch:
                break
            jobs.extend(batch)
    return jobs, errors


# ---------------------------------------------------------------------------
# Boards pulled by job_signals.py
# ---------------------------------------------------------------------------

def with_board(jobs, board):
    # YC's "description" is just the company one-liner, not job text, so don't score it
    return [{**j, "board": board, "domain": "", **({"description": ""} if board == "Y Combinator" else {})}
            for j in jobs]


def fill_yc_domains(jobs, fetch=job_signals.fetch_text):
    """YC job pages link to a company page that lists the website (cached per company)."""
    cache = {}
    for job in jobs:
        if job["board"] != "Y Combinator":
            continue
        if job["company"] not in cache:
            try:
                job_signals.pause(fetch)
                page_url = company_domains.yc_company_url(job["url"])
                website = company_domains.website_from_yc_page(fetch(page_url)) if page_url else ""
            except Exception:
                website = ""
            cache[job["company"]] = domain_of(website)
        job["domain"] = cache[job["company"]]


def _norm_name(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def lookup_domain(company):
    """Domain of the suggestion whose name exactly matches the company, or "" (no guessing)."""
    response = curl_requests.get("https://autocomplete.clearbit.com/v1/companies/suggest",
                                 params={"query": company}, timeout=15)
    response.raise_for_status()
    wanted = _norm_name(company)
    for hit in response.json():
        if _norm_name(hit.get("name", "")) == wanted and hit.get("domain"):
            return hit["domain"].lower()
    return ""


def fill_missing_domains(jobs, lookup=lookup_domain):
    """Look up a domain by company name for jobs the board didn't give one (cached per company)."""
    cache = {}
    for job in jobs:
        if job["domain"] or not job["company"]:
            continue
        if job["company"] not in cache:
            try:
                cache[job["company"]] = lookup(job["company"])
            except Exception:  # a failed lookup just leaves the domain blank
                cache[job["company"]] = ""
            if lookup is lookup_domain:
                time.sleep(0.2)
        job["domain"] = cache[job["company"]]


def domain_of(website):
    host = urllib.parse.urlparse(website if "//" in website else "//" + website).netloc
    return host.lower().removeprefix("www.")


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------

def matches_icp(job, now):
    """Search terms are broad, so title/description/location checks are job_filter.keep()."""
    if not job_filter.keep(job):
        return False
    if job["date"] and max(0, (now - job["date"]).days) > job_filter.MAX_AGE_DAYS:
        return False
    return True


def run(out_path, boards, now=None):
    now = now or datetime.now(timezone.utc)
    search = job_filter.SEARCH_KEYWORDS

    raw, errors = [], []
    if "hiringcafe" in boards:
        jobs, errs = pull_hiringcafe(search, job_filter.MAX_AGE_DAYS)
        raw += jobs
        errors += errs
    if "himalayas" in boards:
        jobs, errs = job_signals.pull_himalayas(
            search, job_signals.fetch_text, job_filter.MAX_AGE_DAYS, now)
        raw += with_board(jobs, "Himalayas")
        errors += errs
    if "yc" in boards:
        jobs, errs = job_signals.pull_yc(job_filter.YC_ROLES,job_signals.fetch_text, now)
        raw += with_board(jobs, "Y Combinator")
        errors += errs
    if "linkedin" in boards:
        jobs, errs = pull_linkedin(search, job_filter.MAX_AGE_DAYS)
        raw += jobs
        errors += errs

    rows, seen = [], set()
    for job in raw:
        if not job["url"] or job["url"] in seen:
            continue
        if matches_icp(job, now):
            seen.add(job["url"])
            rows.append(job)

    if "yc" in boards:
        fill_yc_domains(rows)
    fill_missing_domains(rows)

    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)
        for j in rows:
            writer.writerow([j["board"], j["title"], j["company"], j["url"], j["domain"]])

    by_board = {}
    for j in rows:
        by_board[j["board"]] = by_board.get(j["board"], 0) + 1
    print(f"Scraped {len(raw)} jobs, kept {len(rows)} that match the ICP: {by_board}")
    print(f"Blank domains: {sum(1 for j in rows if not j['domain'])} (no exact company-name match found)")
    print(f"Wrote {out_path}")
    for error in errors:
        print(f"  warning: {error}", file=sys.stderr)
    return rows, errors


def main():
    parser = argparse.ArgumentParser(description="Scrape ICP-matching jobs from several boards.")
    parser.add_argument("--out", default="board_jobs.csv")
    parser.add_argument("--boards", default=",".join(BOARDS),
                        help=f"comma-separated, from: {', '.join(BOARDS)}")
    args = parser.parse_args()

    boards = [b.strip().lower() for b in args.boards.split(",") if b.strip()]
    unknown = [b for b in boards if b not in BOARDS]
    if unknown:
        parser.error(f"unknown board(s): {', '.join(unknown)}")
    run(args.out, boards)


if __name__ == "__main__":
    main()
