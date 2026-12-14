"""
Make the hand-check sheet: ~50 reports and complaints, each next to what its
answer key says in plain words, with columns to tick.

    uv run python -m fleet_status_management.sources.review_sheet

Writes evaluation/review_sheet.csv (opens in Excel). It's kept outside data/
so it's committed: your ticks are hand work. It won't overwrite a sheet that
already exists.
"""

import json

import numpy as np
import pandas as pd

from fleet_status_management.sources.common import (
    PROJECT_ROOT, coach_position, load_fault_types, load_settings, load_truth,
)

SHEET = PROJECT_ROOT / "evaluation" / "review_sheet.csv"
SEED = 50
TIME = "%H:%M %d %b"
# How many to pick of each kind (complaints, then each report kind), 50 in all.
# Complaint rows can be skipped: complaints are out of scope for v1.
PICKS = {"fault": 5, "maintenance": 7, "delay": 6, "cleaning": 6, "fault+repair": 6,
         "delay+fault": 5, "complaint": 7}
DUPLICATES = 3    # extra fault reports that repeat an earlier one
HIDDEN_SET = 5    # extra reports that don't name the set


def read_jsonl(path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


class Describer:
    """Truth records in plain words."""

    def __init__(self, truth: dict, fault_types: pd.DataFrame):
        self.fault_types = fault_types
        self.defects = truth["defects"].set_index("defect_id")
        self.events = truth["maintenance_event"].set_index("record_id")
        self.exam_type = truth["exam_schedule"].set_index("exam_id")["exam_type"]
        self.services = truth["service"].drop_duplicates("service_id").set_index("service_id")
        self.delays = truth["delays"].set_index(["service_id", "location"])
        self.cleaning = truth["cleaning_inspection"].set_index("inspection_id")
        self.complaints = truth["complaints"].set_index("complaint_id")

    def coach(self, coach_id) -> str:
        position = coach_position(coach_id)
        return f", coach {position}" if position else ""

    def fault(self, defect_id) -> str:
        d = self.defects.loc[defect_id]
        return (f"FAULT: {self.fault_types.loc[d['fault_type'], 'description']}{self.coach(d['coach_id'])}, "
                f"noticed {d['raised_date']:{TIME}}")

    def event(self, record_id) -> str:
        e = self.events.loc[record_id]
        if e["type"] == "exam":
            job = f"{self.exam_type[e['exam_id']]} exam"
        else:
            d = self.defects.loc[e["defect_id"]]
            job = f"repair of {self.fault_types.loc[d['fault_type'], 'description']}"
        if e["execution_status"] == "completed":
            when = f"finished {e['end_date']:{TIME}}"
        elif e["execution_status"] == "in progress":
            when = f"started {e['start_date']:{TIME}}, in progress"
        else:
            when = f"cancelled (was due {e['start_date']:{TIME}})"
        return f"MAINTENANCE: {job}, {when}"

    def delay(self, service_id, location) -> str:
        d = self.delays.loc[(service_id, location)]
        s = self.services.loc[service_id]
        return (f"DELAY: {s['train_service']} {s['sched_departure']:%H:%M %d %b} {s['origin']}-{s['destination']}, "
                f"{d['minutes']} min at {location}, cause {d['cause_category']}")

    def clean(self, inspection_id) -> str:
        c = self.cleaning.loc[inspection_id]
        when = (f"finished {c['date_completed']:{TIME}}" if pd.notna(c["date_completed"])
                else f"started {c['date_started']:{TIME}}, not finished")
        return f"CLEANING: {c['type']}, score {c['score']}/10, {when}"

    def complaint(self, complaint_id) -> str:
        c = self.complaints.loc[complaint_id]
        s = self.services.loc[c["service_id"]]
        return (f"COMPLAINT: {s['sched_departure']:%H:%M %d %b} {s['origin']}-{s['destination']}"
                f"{self.coach(c['coach_id'])}, topic {c['topic']}")

    def expected(self, key: dict) -> str:
        parts = []
        if key["set_id"]:
            parts.append(f"set {key['set_id']}" if key["set_mentioned"]
                         else f"set NOT mentioned (truth: {key['set_id']}) -> assistant should ask")
        if key["defect_id"]:
            parts.append(self.fault(key["defect_id"]))
        if key["maintenance_record_id"]:
            parts.append(self.event(key["maintenance_record_id"]))
        if key["service_id"]:
            parts.append(self.delay(key["service_id"], key["location"]))
        if key["inspection_id"]:
            parts.append(self.clean(key["inspection_id"]))
        if key["complaint_id"]:
            parts.append(self.complaint(key["complaint_id"]))
        if key.get("duplicate_of"):
            parts.append(f"DUPLICATE of {key['duplicate_of']} (same fault)")
        return " | ".join(parts)


def main() -> None:
    if SHEET.exists():
        raise SystemExit(f"{SHEET.relative_to(PROJECT_ROOT)} already exists; delete it first to make a new one")
    settings = load_settings()
    out_dir = PROJECT_ROOT / settings["paths"]["output_dir"]
    key_dir = PROJECT_ROOT / settings["paths"]["answer_key_dir"]
    describer = Describer(load_truth(settings), load_fault_types())
    rng = np.random.default_rng(SEED)

    reports = {r["report_id"]: r for r in read_jsonl(out_dir / "intake_reports.jsonl")}
    complaints = {c["complaint_ref"]: c for c in read_jsonl(out_dir / "complaints.jsonl")}
    report_keys = read_jsonl(key_dir / "intake_reports_key.jsonl")
    complaint_keys = read_jsonl(key_dir / "complaints_key.jsonl")
    for key in complaint_keys:
        key["kind"] = "complaint"

    def pick(pool: list[dict], n: int, taken: set) -> list[dict]:
        pool = [k for k in pool if (k.get("report_id") or k["complaint_ref"]) not in taken]
        chosen = [pool[i] for i in rng.choice(len(pool), size=min(n, len(pool)), replace=False)]
        taken.update(k.get("report_id") or k["complaint_ref"] for k in chosen)
        return chosen

    taken: set = set()
    plain = [k for k in report_keys if k["set_mentioned"] or not k["set_id"]]
    chosen = pick([k for k in report_keys if k["duplicate_of"]], DUPLICATES, taken)
    chosen += pick([k for k in report_keys if k["set_id"] and not k["set_mentioned"]], HIDDEN_SET, taken)
    for kind, n in PICKS.items():
        pool = complaint_keys if kind == "complaint" else [k for k in plain if k["kind"] == kind and not k["duplicate_of"]]
        chosen += pick(pool, n, taken)

    rows = []
    for key in sorted(chosen, key=lambda k: k.get("report_id") or k["complaint_ref"]):
        if key["kind"] == "complaint":
            source = complaints[key["complaint_ref"]]
            ref, role, sent = key["complaint_ref"], "passenger", source["received_at"]
        else:
            source = reports[key["report_id"]]
            ref, role, sent = key["report_id"], source["reporter_role"], source["submitted_at"]
        rows.append({"ref": ref, "kind": key["kind"], "role": role, "sent": sent, "text": source["text"],
                     "answer_key_says": describer.expected(key), "ok": "", "note": ""})

    SHEET.parent.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(SHEET, index=False, encoding="utf-8-sig")  # -sig: Excel reads it as UTF-8
    print(f"{len(rows)} rows -> {SHEET.relative_to(PROJECT_ROOT)}")
    print(pd.Series([r["kind"] for r in rows]).value_counts().to_string())


if __name__ == "__main__":
    main()
