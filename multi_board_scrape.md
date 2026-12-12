# multi_board_scrape.py — Functional Documentation

## 1. Purpose

`multi_board_scrape.py` is the job-collection stage of the GTM Outbound Engine. It searches several job boards for roles that match the Ideal Customer Profile (ICP), removes duplicates and non-matches, adds a company domain to each job where it can, and writes the result to one CSV. Hiring activity is the buying signal; the company domain is the key for later enrichment (for example in Apollo).

**Output columns:** `job board`, `title`, `company name`, `job link`, `company domain`

### 1.1 High-level diagram

Where the script sits in the system: configuration in, job boards and a domain service as external sources, one CSV out.

```mermaid
flowchart LR
    subgraph CFG["Configuration"]
        JF["job_filter.py<br/>SEARCH_KEYWORDS, YC_ROLES,<br/>MAX_AGE_DAYS, keep()"]
    end

    subgraph SRC["External sources"]
        HC["HiringCafe"]
        HI["Himalayas API"]
        YC["Y Combinator<br/>Work at a Startup"]
        LI["LinkedIn<br/>guest search"]
        CB["Clearbit autocomplete<br/>(company name to domain)"]
    end

    subgraph ENG["multi_board_scrape.py"]
        P["1. Pull jobs<br/>per board"]
        F["2. Dedupe and<br/>ICP filter"]
        D["3. Fill company<br/>domains"]
        W["4. Write CSV<br/>and summary"]
        P --> F --> D --> W
    end

    JF --> P
    JF --> F
    HC --> P
    HI --> P
    YC --> P
    LI --> P
    CB --> D
    W --> OUT[("board_jobs.csv<br/>board, title, company,<br/>link, domain")]
    OUT -.-> NEXT["Downstream:<br/>enrichment and outreach<br/>(for example Apollo)"]
```

### 1.2 Low-level diagram

The functions inside the script and how they call each other. Solid arrows are calls, dashed arrows are calls into other modules.

```mermaid
flowchart TD
    MAIN["main()<br/>parse --out, --boards<br/>validate board names"] --> RUN["run(out_path, boards, now)"]

    RUN --> PH["pull_hiringcafe(keywords, max_age)"]
    RUN --> PHM["job_signals.pull_himalayas(...)"]
    RUN --> PY["job_signals.pull_yc(YC_ROLES, ...)"]
    RUN --> PL["pull_linkedin(keywords, max_age)"]

    subgraph HCF["HiringCafe"]
        PH --> HU["hiringcafe_url()"]
        PH --> FH["fetch_hiringcafe()<br/>curl_cffi, impersonate chrome"]
        PH --> NH["normalize_hiringcafe()<br/>parse __NEXT_DATA__ ssrHits"]
        NH --> DO1["domain_of()"]
    end

    subgraph LIF["LinkedIn"]
        PL --> LU["linkedin_url()<br/>2 pages x 25 per keyword"]
        PL --> FT["job_signals.fetch_text()"]
        PL --> NL["normalize_linkedin()<br/>split on li, regex fields"]
        NL --> LT["_linkedin_text()"]
        NL -.-> PD["job_signals.parse_date()"]
    end

    PHM --> WB1["with_board(jobs, Himalayas)"]
    PY --> WB2["with_board(jobs, Y Combinator)<br/>blank description"]

    PH --> RAW(["raw jobs list"])
    WB1 --> RAW
    WB2 --> RAW
    PL --> RAW

    RAW --> LOOP{"for each job:<br/>has url and<br/>not seen?"}
    LOOP -- yes --> MI["matches_icp(job, now)"]
    LOOP -- no --> SKIP1(["skip"])
    MI --> K["job_filter.keep(job)"]
    MI --> AGE{"date set and<br/>older than MAX_AGE_DAYS?"}
    K -- false --> SKIP2(["drop"])
    AGE -- yes --> SKIP2
    AGE -- no --> ROWS(["rows"])
    K -- true --> AGE

    ROWS --> FYD["fill_yc_domains(rows)<br/>only if yc selected"]
    FYD -.-> CD["company_domains.yc_company_url()<br/>website_from_yc_page()"]
    FYD --> DO2["domain_of()"]
    FYD --> FMD["fill_missing_domains(rows)"]
    ROWS --> FMD
    FMD --> LD["lookup_domain(company)<br/>Clearbit suggest"]
    LD --> NN["_norm_name()<br/>exact match only"]

    FMD --> CSV["write CSV<br/>utf-8-sig, CSV_COLUMNS"]
    CSV --> SUM["print summary<br/>stdout counts, stderr warnings"]
    SUM --> RET(["return rows, errors"])
```

### 1.3 Sequence diagram: one run

```mermaid
sequenceDiagram
    actor U as User
    participant M as main() / run()
    participant B as Board pullers
    participant S as Job boards
    participant J as job_filter
    participant C as Domain lookups<br/>(YC page, Clearbit)
    participant F as board_jobs.csv

    U->>M: python3 multi_board_scrape.py --boards ...
    M->>J: read SEARCH_KEYWORDS, YC_ROLES, MAX_AGE_DAYS
    loop each selected board
        loop each keyword (or YC role)
            M->>B: pull_*(keyword)
            B->>S: HTTP request (paced by job_signals.pause)
            S-->>B: JSON or HTML
            B-->>M: normalized jobs, errors
        end
    end
    M->>M: skip empty or duplicate URLs
    M->>J: keep(job) for each job
    J-->>M: true or false
    M->>M: drop jobs older than MAX_AGE_DAYS
    M->>C: YC company page (YC jobs, cached per company)
    M->>C: Clearbit suggest (remaining blanks, cached)
    C-->>M: domains (exact name match only)
    M->>F: write rows
    M-->>U: summary on stdout, warnings on stderr
```

## 2. Dependencies

| Item | Role |
|---|---|
| `curl_cffi` (`pip install curl_cffi`) | HTTP client that impersonates Chrome's TLS fingerprint. It reaches HiringCafe past Cloudflare without a browser, and it also serves the Clearbit lookup. |
| `job_filter.py` | ICP definition. Supplies `SEARCH_KEYWORDS`, `YC_ROLES`, `MAX_AGE_DAYS` and `keep(job)`. |
| `job_signals.py` | Shared helpers. Supplies `fetch_text`, `pause` (rate-limit delay), `parse_date`, `pull_himalayas` and `pull_yc`. |
| `company_domains.py` | YC helpers: `yc_company_url` and `website_from_yc_page`. |

Standard library: `argparse`, `csv`, `html`, `json`, `re`, `sys`, `time`, `urllib.parse`, `datetime`.

## 3. Usage

```
python3 multi_board_scrape.py                          # all boards, writes board_jobs.csv
python3 multi_board_scrape.py --boards hiringcafe,yc   # a subset of boards
python3 multi_board_scrape.py --out board_jobs.csv     # custom output path
```

| Flag | Default | Description |
|---|---|---|
| `--out` | `board_jobs.csv` | Output CSV path. |
| `--boards` | `hiringcafe,himalayas,yc,linkedin` | Comma-separated list. Names are case-insensitive. An unknown name makes the script exit with a parser error. |

The summary goes to stdout. Per-keyword and per-page warnings go to stderr.

## 4. End-to-end flow

```
SEARCH_KEYWORDS / YC_ROLES (job_filter)
        │
        ▼
 Pull from each selected board ──► raw job dicts (common schema)
        │
        ▼
 Drop jobs with no URL / duplicate URL
 Keep only jobs passing matches_icp()
        │
        ▼
 Fill domains:  YC company page  →  Clearbit name lookup (remaining blanks)
        │
        ▼
 Write CSV (UTF-8 with BOM) + print summary
```

1. **Pull.** `run()` calls each selected board in the order HiringCafe, Himalayas, YC, LinkedIn. Every board returns `(jobs, errors)`.
2. **Dedupe and filter.** A job is skipped if its URL is empty or already seen. It is kept only if `matches_icp()` returns true. The first occurrence of a URL is the one that is kept.
3. **Domain enrichment** runs only on the kept rows. YC domains are filled first, then `fill_missing_domains` covers every row still without a domain.
4. **Write and report.** Rows are written to the CSV and a summary is printed.

## 5. Common job schema

Every board normalizer produces dicts with these keys. The filter and CSV writer depend on them.

| Key | Meaning |
|---|---|
| `board` | Display name: `HiringCafe`, `Himalayas`, `Y Combinator` or `LinkedIn` |
| `company` | Company name |
| `title` | Job title |
| `location` | Location text |
| `workplace` | Workplace type, lower-case (remote, hybrid, and so on). Empty if unknown. |
| `date` | Posting `datetime`, or `None` if unknown |
| `url` | Job link. It is the dedupe key. |
| `domain` | Company domain, or `""` until it is filled |
| `description` | Text used by `job_filter` for scoring. It may be empty. |

## 6. Board connectors

### 6.1 HiringCafe
- `hiringcafe_url(keyword, max_age_days)` builds a `classic?searchState=…` URL. The state is JSON with `searchQuery` and `dateFetchedPastNDays`.
- `fetch_hiringcafe(url)` does a GET with `impersonate="chrome"` and a 30 s timeout.
- `normalize_hiringcafe(page_html)` reads the `__NEXT_DATA__` script, then `props.pageProps.ssrHits`. It raises `ValueError` if the script is missing, which usually means a security check or a page format change.
  - Company is `enriched_company_data.name`, falling back to `company_name`.
  - The domain comes from `homepage_uri` or `company_website`.
  - The link is `https://hiringcafe.com/job/<requisition_id>`.
  - `date` is always `None`. The page's publish date can fall outside the search window, so the query's own age limit does the date filtering.
  - HiringCafe has no full job text, so `description` is built from `requirements_summary`, `technical_tools` and `role_activities`.
- `pull_hiringcafe(keywords, max_age_days, fetch=…)` loops over keywords. It calls `job_signals.pause` before each request. A failing keyword is logged and skipped. The `fetch` argument can be swapped out for testing.

### 6.2 Himalayas
Uses `job_signals.pull_himalayas(search, fetch_text, MAX_AGE_DAYS, now)`, which wraps the public API. Results are tagged by `with_board(jobs, "Himalayas")`. The data has no domain, so it is blanked and filled later by name lookup.

### 6.3 Y Combinator (Work at a Startup)
Uses `job_signals.pull_yc(YC_ROLES, fetch_text, now)`. It searches by role (`YC_ROLES`) rather than by keyword. `with_board` blanks the description because YC's "description" is only the company one-liner and would distort scoring. Domains come from `fill_yc_domains` (see section 7).

### 6.4 LinkedIn (public guest search, no login)
- `linkedin_url(keyword, max_age_days, start)` calls the `jobs-guest/.../seeMoreJobPostings/search` endpoint with location `Worldwide`, a recency filter `f_TPR=r<seconds>` and an offset `start`.
- `normalize_linkedin(page_html)` splits the returned HTML fragment on `<li>`. It extracts the title, company, location, link and `<time datetime>`. The link has its query string stripped. `_linkedin_text` strips tags and collapses whitespace.
- `pull_linkedin` fetches up to `LINKEDIN_MAX_PAGES` (2) pages of `LINKEDIN_PAGE_SIZE` (25) per keyword. It stops early on an empty page or an error. Errors such as HTTP 429 are recorded as warnings.
- LinkedIn gives no domain or description. The domain is filled by name lookup, and description scoring has no text to work with.

## 7. Company-domain resolution

Domains are resolved in three tiers, from most to least reliable:

1. **Board data.** HiringCafe supplies `homepage_uri` or `company_website`.
2. **YC company page** (`fill_yc_domains`). For `Y Combinator` jobs, the job URL is converted to the company page with `yc_company_url`. The site is read with `website_from_yc_page`. The result is cached per company, and any failure leaves the domain blank.
3. **Clearbit autocomplete** (`fill_missing_domains` with `lookup_domain`). It runs for every row still without a domain. It queries `autocomplete.clearbit.com/v1/companies/suggest` and accepts a suggestion **only if its normalized name exactly equals the company's normalized name**. Normalization is lower-case with non-alphanumerics removed. If nothing matches exactly, the domain stays blank, so wrong domains are avoided in favour of missing ones. Lookups are cached per company, sleep 0.2 s apart and fail silently.

`domain_of(website)` normalizes any URL or host to a bare lower-case hostname without `www.`.

## 8. Filtering (`matches_icp`)

A job passes if both conditions hold:
1. `job_filter.keep(job)` is true. This is where title, description score, location and experience rules live. They are defined in `job_filter.py`, not here.
2. If `job["date"]` is set, the job is no more than `job_filter.MAX_AGE_DAYS` days old. Future dates count as 0 days. Jobs without a date skip this check.

Search keywords are deliberately broad, and `keep()` does the real narrowing.

## 9. Output

- **File:** the path given by `--out`, opened with `w`, so an existing file is overwritten. The encoding is `utf-8-sig`, so Excel opens it correctly.
- **Row order:** order of discovery (HiringCafe, Himalayas, YC, LinkedIn).
- **Console summary:**
  ```
  Scraped N jobs, kept M that match the ICP: {'HiringCafe': a, ...}
  Blank domains: K (no exact company-name match found)
  Wrote board_jobs.csv
  ```
- **Return value of `run()`:** `(rows, errors)`, so other code can import and reuse it.

## 10. Error handling

| Situation | Behaviour |
|---|---|
| A HiringCafe keyword fails (network, security check, format change) | Warning recorded and the keyword skipped. The run continues. |
| A LinkedIn page fails (for example HTTP 429) | Warning recorded and paging for that keyword stops. Other keywords continue. |
| YC page or Clearbit lookup fails | The domain is left blank. No warning is printed. |
| Unknown `--boards` value | Exits with an argparse error before any scraping. |
| Failure inside the Himalayas or YC pulls | Depends on `job_signals`. Those functions return their own error lists. |

All collected warnings are printed to stderr as `warning: …` after the summary. The exit code is still 0.

## 11. Extending

To add a board:
1. Write `normalize_<board>()` and `pull_<board>()` that return `(jobs, errors)` in the common schema (section 5).
2. Add the board name to `BOARDS`.
3. Add an `if "<board>" in boards:` block in `run()`.
4. If the board gives no domain, leave `domain` blank and `fill_missing_domains` will handle it.

## 12. Limitations

- HiringCafe and LinkedIn depend on page and HTML structure and can break when either changes.
- LinkedIn is limited to 2 pages (50 jobs) per keyword and is prone to rate limiting.
- LinkedIn jobs have no description, so any description-based scoring in `job_filter.keep()` has nothing to score.
- HiringCafe jobs have no date, so the age limit applies only through the search query.
- The Clearbit exact-name match favours precision over recall, so some domains will be blank.
- There is no persistence between runs and no cross-run deduplication. Each run overwrites the CSV.
