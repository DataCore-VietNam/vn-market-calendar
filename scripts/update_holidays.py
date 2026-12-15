#!/usr/bin/env python3
"""
Propose holiday updates for src/vn_market_calendar/data/vn_holidays.yaml.

Called by .github/workflows/auto-holidays.yml on Oct 1 each year. The workflow
opens a pull request with the result, so a maintainer can check every new date
against the official HOSE/HNX closure notices before merging.

For each target year the script fetches Vietnamese public holidays from
Nager.Date, moves weekend holidays to the next weekday, estimates bridge days
(a Tuesday holiday bridges the Monday, a Thursday holiday bridges the Friday)
and appends every future weekday that is not listed yet. New lines are tagged
"auto, verify" so reviewers can tell them apart from curated entries. Comments
and existing entries in the YAML file are left untouched.

Usage:
    python scripts/update_holidays.py [--years 2027 2028]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import yaml  # PyYAML, installed in CI

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
HOLIDAYS_FILE = SRC_DIR / "vn_market_calendar" / "data" / "vn_holidays.yaml"

# Nager.Date public-holiday API (no auth required)
NAGER_BASE = "https://date.nager.at/api/v3/PublicHolidays/{year}/VN"

AUTO_TAG = "auto, verify"


def fetch_public_holidays(year: int) -> dict[date, str]:
    """Return {date: name} for Vietnamese public holidays in ``year``."""
    url = NAGER_BASE.format(year=year)
    with urllib.request.urlopen(url, timeout=10) as resp:
        data = json.loads(resp.read())
    return {
        date.fromisoformat(h["date"]): h.get("name") or h.get("localName") or "Public holiday"
        for h in data
    }


def next_weekday(d: date, taken: set[date]) -> date:
    while d.weekday() >= 5 or d in taken:
        d += timedelta(days=1)
    return d


def proposed_closures(public_holidays: dict[date, str]) -> dict[date, str]:
    """Market closures implied by the public holidays of one year."""
    closures: dict[date, str] = {}
    for day in sorted(public_holidays):
        name = public_holidays[day]
        if day.weekday() >= 5:
            observed = next_weekday(day, set(public_holidays) | set(closures))
            closures[observed] = f"{name} observed ({day.strftime('%a')} {day.isoformat()})"
        else:
            closures[day] = name

    for day in sorted(closures):
        if day.weekday() == 1:  # Tuesday: bridge the Monday
            candidate, label = day - timedelta(days=1), "Bridge before"
        elif day.weekday() == 3:  # Thursday: bridge the Friday
            candidate, label = day + timedelta(days=1), "Bridge after"
        else:
            continue
        if candidate not in closures:
            closures[candidate] = f"{label} {closures[day]} (estimate)"
    return closures


def load_listed_dates(text: str) -> set[date]:
    data = yaml.safe_load(text) or {}
    return {date.fromisoformat(str(d)) for d in data.get("holidays", [])}


def insert_lines(text: str, year: int, new_lines: list[str]) -> str:
    """Insert ``new_lines`` at the end of the year's block, creating it if needed."""
    lines = text.rstrip("\n").split("\n")
    pattern = re.compile(rf'^\s*-\s*"?{year}-\d\d-\d\d')
    last = max((i for i, line in enumerate(lines) if pattern.match(line)), default=None)
    if last is None:
        lines += ["", f"  # ===== {year} =====", *new_lines]
    else:
        lines[last + 1 : last + 1] = new_lines
    return "\n".join(lines) + "\n"


def update_year(text: str, year: int, today: date) -> tuple[str, list[date]]:
    listed = load_listed_dates(text)
    closures = proposed_closures(fetch_public_holidays(year))
    added = sorted(d for d in closures if d not in listed and d >= today)
    if not added:
        print(f"  {year}: nothing new.")
        return text, []
    new_lines = [f'  - "{d.isoformat()}"  # {closures[d]} ({AUTO_TAG})' for d in added]
    print(f"  {year}: proposing {[d.isoformat() for d in added]}")
    return insert_lines(text, year, new_lines), added


def validate(added: list[date]) -> None:
    """Reload the packaged calendar and check every added date is a holiday."""
    sys.path.insert(0, str(SRC_DIR))
    from vn_market_calendar import HOSE

    calendar = HOSE()
    missing = [d.isoformat() for d in added if not calendar.is_holiday(d)]
    if missing:
        raise SystemExit(f"Validation failed, not picked up by HOSE calendar: {missing}")
    print(f"Validation OK: {len(added)} new closure day(s) loaded by the HOSE calendar.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Propose updates for vn_holidays.yaml")
    parser.add_argument("--years", nargs="*", type=int, help="Years to process")
    args = parser.parse_args()

    today = date.today()
    years = args.years or [today.year, today.year + 1]

    text = HOLIDAYS_FILE.read_text(encoding="utf-8")
    all_added: list[date] = []
    for year in years:
        print(f"Processing {year}...")
        try:
            text, added = update_year(text, year, today)
        except OSError as exc:
            raise SystemExit(f"Could not fetch public holidays for {year}: {exc}") from exc
        all_added += added

    if not all_added:
        print("No changes needed.")
        return

    HOLIDAYS_FILE.write_text(text, encoding="utf-8")
    print(f"{HOLIDAYS_FILE.relative_to(REPO_ROOT)} updated.")
    validate(all_added)


if __name__ == "__main__":
    main()
