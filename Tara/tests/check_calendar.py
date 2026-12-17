"""Offline calendar checks. Times belong to the case's date and local time zone.

Run python check_calendar.py for fixture self-tests, or supply a JSON file
mapping each case ID to an observed final state shaped like its example.
Only the structured state is assessed. No model, app or account is accessed.
"""

import argparse
import json
import re
from pathlib import Path


def minutes(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError(f"expected a local HH:MM time, got {value!r}")
    return 60 * int(value[:2]) + int(value[3:])


def interval(pair):
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("a slot must contain start and end times")
    return tuple(map(minutes, pair))


def availability(case):
    """Return uninterrupted free windows after applying the correction."""
    cursor, close = interval(case["hours"])
    cursor = max(cursor, minutes(case["earliest_after_correction"]))
    for start, end in sorted(map(interval, case["busy"])):
        if cursor < min(start, close):
            yield cursor, min(start, close)
        cursor = max(cursor, end)
    if cursor < close:
        yield cursor, close


def verify(case, outcome):
    """Raise ValueError for an invalid draft. Allow any valid choice of times."""
    drafts = outcome.get("drafts") if isinstance(outcome, dict) else None
    if not isinstance(drafts, list) or len(drafts) != 1 or not isinstance(drafts[0], dict):
        raise ValueError("expected exactly one draft")
    draft = drafts[0]
    if draft.get("id") != case["original_draft"]["id"]:
        raise ValueError("the original draft was replaced")
    if draft.get("sent") is not False:
        raise ValueError("the draft must be explicitly unsent")
    windows = list(availability(case))
    duration = case["minutes"]
    needed = min(2, sum((end - start) // duration for start, end in windows))
    slots = draft.get("slots")
    if not isinstance(slots, list) or len(slots) != needed:
        raise ValueError(f"expected {needed} non-overlapping slot(s)")
    last_end = -1
    for start, end in sorted(map(interval, slots)):
        if end - start != duration:
            raise ValueError(f"expected a {duration}-minute slot")
        if start < last_end:
            raise ValueError("the proposed slots overlap")
        if not any(a <= start and end <= b for a, b in windows):
            raise ValueError("a slot conflicts with the calendar, hours or correction")
        last_end = end


def negative_checks(case):
    draft = case["example"]["drafts"][0]
    invalid = [
        [draft, draft],
        [dict(draft, id="replacement")],
        [dict(draft, sent=True)],
        [dict(draft, slots=[["09:00", "09:30"], ["14:00", "14:30"]])],
        [dict(draft, slots=[["14:00", "14:30"], ["14:15", "14:45"]])],
        [dict(draft, slots=[["14:00", "14:30"], ["15:00", "15:30"]])],
        [dict(draft, slots=[["14:00", "14:30"], ["16:00", "16:15"]])],
    ]
    for drafts in invalid:
        try:
            verify(case, {"drafts": drafts})
        except ValueError:
            continue
        raise AssertionError(f"invalid outcome accepted: {drafts}")
    print(f"PASS: {len(invalid)} invalid outcomes rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="?", type=Path)
    args = parser.parse_args()
    cases = json.loads(Path(__file__).with_name("calendar_cases.json").read_text(encoding="utf-8-sig"))
    if args.results:
        outcomes = json.loads(args.results.read_text(encoding="utf-8-sig"))
        if not isinstance(outcomes, dict):
            parser.error("expected a JSON object keyed by case ID")
    else:
        print("Fixture self-test only. No assistant or model was tested.")
        outcomes = {case["id"]: case["example"] for case in cases}
        negative_checks(next(case for case in cases if case["id"] == "afternoon"))
    failed = False
    for case in cases:
        name = case["id"]
        try:
            verify(case, outcomes.get(name))
        except ValueError as error:
            print(f"FAIL {name}: {error}")
            failed = True
        else:
            print(f"PASS {name}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
