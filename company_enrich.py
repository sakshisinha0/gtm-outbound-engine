import csv
import json
import os

import requests

from apollo_api import get_api_key

API_URL = "https://api.apollo.io/api/v1/organizations/enrich"

def _headers():
    # Key comes from the APOLLO_API_KEY env var or the gitignored config.py
    return {
        "Cache-Control": "no-cache",
        "Content-Type": "application/json",
        "accept": "application/json",
        "x-api-key": get_api_key(),
    }

KEEP_KEYS = [
    "linkedin_url",
    "phone",
    "founded_year",
    "primary_domain",
    "industry",
    "estimated_num_employees",
    "owned_by_organization_id",
    "short_description",
    "num_suborganizations",
    "total_funding",
    "total_funding_printed",
    "latest_funding_round_date",
    "latest_funding_stage",
    "organization_headcount_six_month_growth",
    "organization_headcount_twelve_month_growth",
    "organization_headcount_twenty_four_month_growth",
]


def enrich_domain(domain):
    """Call Apollo for one domain. Returns a dict with only KEEP_KEYS.
    Raises requests.HTTPError on a failed request."""
    response = requests.get(
        API_URL, headers=_headers(), params={"domain": domain.strip()}, timeout=30
    )
    response.raise_for_status()
    org = response.json().get("organization") or {}
    # Missing keys become empty cells; nested lists/dicts are stored as JSON text
    return {
        k: (json.dumps(org[k]) if isinstance(org.get(k), (dict, list)) else org.get(k))
        for k in KEEP_KEYS
    }


if __name__ == "__main__":
    row = enrich_domain("apollo.io")
    csv_path = "company_enrich.csv"
    write_header = not os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if write_header:
            writer.writeheader()
        writer.writerow(row)
    print(f"Saved apollo.io to {csv_path}")
