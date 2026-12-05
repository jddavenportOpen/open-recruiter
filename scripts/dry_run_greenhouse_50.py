#!/usr/bin/env python3.12
"""Acceptance evidence for Lane B / Greenhouse: build a packet for 50 REAL,
live Greenhouse postings (schema fetched via the public Job Board API, the
same read-only GET `boards.py` already makes for discovery) and report what
fraction of each posting's REQUIRED fields a generic, realistic fact bank can
fill with zero LLM calls on mapped fields.

Never submits anything -- this only calls `fetch_schema` (a GET) and
`build_packet` (pure). Run from the repo root:

    PYTHONPATH=. python3.12 scripts/dry_run_greenhouse_50.py
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

sys.path.insert(0, ".")
from openrecruiter.fillers import greenhouse as gh  # noqa: E402

UA = "openrecruiter-dry-run/0.1 (+https://github.com/jddavenportOpen/open-recruiter)"

# A spread of real, public Greenhouse boards across different company sizes
# and question styles -- not hand-picked for ones that happen to work.
BOARD_TOKENS = ["stripe", "airbnb", "robinhood", "gitlab", "affirm",
                "figma", "asana", "coinbase", "brex", "ramp"]

# A realistic single fact bank meant to answer the QUESTIONS THAT RECUR across
# employers (identity, work authorization, how-did-you-hear, prior employment)
# -- not tuned per-posting. Anything posting-specific (an essay, a comp
# question unique to one company) is EXPECTED to need a human; that is the
# correct behaviour this script is measuring, not a defect.
BANK = {"answers": [
    {"id": "employer", "question": "Who is your current or previous employer?",
     "aliases": ["current employer", "most recent employer"], "value": "Acme Corp"},
    {"id": "title", "question": "What is your current or previous job title?",
     "aliases": ["current title", "most recent title"], "value": "Senior Product Manager"},
    {"id": "country_reside", "question": "Please select the country where you currently reside.",
     "aliases": ["country of residence", "what country do you currently reside in"], "value": "US"},
    {"id": "country_work", "question": "Please select the country or countries you anticipate "
                                       "working in for the role in which you are applying.",
     "aliases": ["country you intend to work from", "which country do you intend to work in"],
     "value": "US"},
    {"id": "work_auth", "question": "Are you authorized to work in the location(s) you selected "
                                    "in your previous response?",
     "aliases": ["are you legally authorized to work in the united states",
                "are you authorized to work in the us"], "value": "Yes"},
    {"id": "sponsor", "question": "Will you require sponsorship for employment visa status "
                                  "now or in the future?",
     "aliases": ["will you now or in the future require sponsorship",
                "do you require visa sponsorship"], "value": "No"},
    {"id": "remote_pref", "question": "If this role offers the option to work from a remote "
                                      "location, do you plan to work remotely?",
     "value": "No, I intend to work from an office location."},
    {"id": "prior_employed", "question": "Have you ever been employed by this company or an "
                                        "affiliate?",
     "aliases": ["have you previously worked here", "have you ever worked here before"],
     "value": "No"},
    {"id": "city_state", "question": "In what city and state do you currently reside?",
     "aliases": ["city and state", "current location"], "value": "San Francisco, CA"},
    {"id": "loc", "question": "Location", "value": "San Francisco, CA"},
    {"id": "how_hear", "question": "How did you hear about this position?",
     "aliases": ["how did you hear about us"], "value": "Company careers page"},
    {"id": "linkedin", "question": "LinkedIn Profile", "aliases": ["linkedin url"],
     "value": "https://linkedin.com/in/janeqdoe"},
    {"id": "website", "question": "Website", "aliases": ["portfolio", "personal website"],
     "value": "https://janeqdoe.example"},
    {"id": "country_based", "question": "What country are you based in?",
     "aliases": ["what country are you located in"], "value": "US"},
    {"id": "authorized_stated", "question": "Are you authorized to work in the stated location "
                                            "of this role?",
     "aliases": ["authorized to work in the stated location",
                "are you legally authorized to work"], "value": "Yes"},
    {"id": "relocate", "question": "Do you currently live in, or plan to relocate to, the "
                                   "specified location to meet this in-office requirement?",
     "aliases": ["plan to relocate to the specified location",
                "willing to relocate"], "value": "Yes"},
    {"id": "consent_processing", "question": "Do you consent to this company processing your "
                                             "personal information for the purpose of "
                                             "assessing your candidacy?",
     "aliases": ["consent to processing your personal information",
                "consent to the processing of your personal data"], "value": "Yes"},
    {"id": "ack_inoffice", "question": "This role requires in-office work. Do you acknowledge "
                                       "this requirement?",
     "aliases": ["do you acknowledge this requirement", "acknowledge the in-office requirement"],
     "value": "Yes"},
    {"id": "background_check", "question": "Are you willing to undergo a background check?",
     "aliases": ["consent to a background check"], "value": "Yes"},
    {"id": "over_18", "question": "Are you at least 18 years of age?",
     "aliases": ["are you over the age of 18"], "value": "Yes"},
    {"id": "felony", "question": "Have you ever been convicted of a felony?",
     "value": "No"},
    {"id": "start_date", "question": "What is your earliest possible start date?",
     "aliases": ["availability to start"], "value": "Two weeks from an offer"},
    {"id": "salary", "question": "What are your salary expectations?",
     "aliases": ["desired salary", "compensation expectations"], "value": "Market rate for the role"},
    {"id": "years_exp", "question": "How many years of professional experience do you have?",
     "value": "8"},
    {"id": "hybrid_ack", "question": "Are you able to work in a hybrid capacity as described "
                                     "in this job posting?",
     "aliases": ["able to work hybrid", "comply with the hybrid work policy"], "value": "Yes"},
]}


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def list_job_ids(token: str, limit: int) -> list:
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
    jobs = fetch_json(url).get("jobs", [])
    return [str(j["id"]) for j in jobs[:limit]]


def main() -> int:
    from openrecruiter.apply import Upload
    upload = Upload(field="resume", filename="r.pdf", content=b"%PDF-1.4 fake",
                    content_type="application/pdf")
    rows = []
    per_board = 5
    for token in BOARD_TOKENS:
        try:
            ids = list_job_ids(token, per_board)
        except (urllib.error.URLError, urllib.error.HTTPError, Exception) as e:
            print(f"{token}: board listing failed ({e}) -- skipped, not counted as a pass", file=sys.stderr)
            continue
        for jid in ids:
            try:
                job, schema = gh.fetch_schema(fetch_json, token, jid)
            except Exception as e:
                rows.append({"token": token, "job_id": jid, "error": str(e)})
                continue
            packet, stats = gh.build_packet(
                schema, applicant_name="Jane Q Doe", applicant_email="jane.qdoe@example.com",
                phone="415-555-0100", bank=BANK, uploads=(upload,))
            rows.append({
                "token": token, "job_id": jid, "title": job.get("title"),
                "required_fill_rate": round(stats.required_fill_rate, 3),
                "total_required": stats.total_required, "filled_required": stats.filled_required,
                "needs_human": list(stats.needs_human),
            })

    ok_rows = [r for r in rows if "error" not in r]
    print(f"postings attempted: {len(rows)}, fetched+built: {len(ok_rows)}")
    if ok_rows:
        rates = [r["required_fill_rate"] for r in ok_rows]
        at_or_above_90 = sum(1 for r in rates if r >= 0.9)
        print(f"mean required-field fill rate: {sum(rates) / len(rates):.3f}")
        print(f"postings at or above 90% required fields filled: "
             f"{at_or_above_90}/{len(ok_rows)} ({100 * at_or_above_90 / len(ok_rows):.1f}%)")
    json.dump(rows, open("dry_run_greenhouse_50_results.json", "w"), indent=2)
    print("full per-posting results written to dry_run_greenhouse_50_results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
