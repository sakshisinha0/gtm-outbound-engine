"""Enrich every unique company domain in board_jobs.csv via Apollo.

Output: company_enrich_all.csv (one row per domain). Re-running skips domains
already in the output file, so it can resume after an interruption.
"""
import csv
import os
import time

import requests

from company_enrich import KEEP_KEYS, enrich_domain

INPUT_CSV = "board_jobs.csv"
OUTPUT_CSV = "company_enrich_all.csv"
DOMAIN_COLUMN = "company domain"
DELAY_SECONDS = 0.5  # pause between calls to stay under rate limits
MAX_RETRIES = 3

FIELDNAMES = ["input_domain", "status"] + KEEP_KEYS


def load_domains():
    seen, domains = set(), []
    with open(INPUT_CSV, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            d = (r.get(DOMAIN_COLUMN) or "").strip().lower()
            if d and d not in seen:
                seen.add(d)
                domains.append(d)
    return domains


def load_done():
    if not os.path.exists(OUTPUT_CSV):
        return set()
    with open(OUTPUT_CSV, newline="", encoding="utf-8") as f:
        return {r["input_domain"] for r in csv.DictReader(f)}


def enrich_with_retry(domain):
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return enrich_domain(domain)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 429 and attempt < MAX_RETRIES:
                time.sleep(10 * attempt)  # rate limited: back off and retry
                continue
            raise


def main():
    domains = load_domains()
    done = load_done()
    todo = [d for d in domains if d not in done]
    print(f"{len(domains)} unique domains, {len(done)} already done, {len(todo)} to go")

    write_header = not os.path.exists(OUTPUT_CSV)
    with open(OUTPUT_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if write_header:
            writer.writeheader()

        for i, domain in enumerate(todo, 1):
            row = {"input_domain": domain}
            try:
                row.update(enrich_with_retry(domain))
                row["status"] = "ok"
            except requests.RequestException as e:
                code = e.response.status_code if getattr(e, "response", None) is not None else "error"
                row["status"] = f"failed:{code}"
            writer.writerow(row)
            f.flush()  # keep progress on disk in case of interruption
            print(f"[{i}/{len(todo)}] {domain}: {row['status']}")
            time.sleep(DELAY_SECONDS)

    print(f"Done. Results in {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
