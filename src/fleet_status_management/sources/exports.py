"""Structured exports: tables as other systems would export them.

Each system has its own reference numbers, codes, ID and date formats, and
misses a few records. Each export comes with answer-key rows linking its own
reference back to the truth.
"""

import numpy as np
import pandas as pd

from fleet_status_management.sources.common import (
    coach_position, format_date, format_set, keep_share,
)

PRIORITY_BY_SEVERITY = {3: "P1", 2: "P2", 1: "P3"}


def legacy_code_lookup(codes: dict) -> dict[str, str]:
    """taxonomy fault_type -> legacy code."""
    return {fault_type: code for code, info in codes.items() for fault_type in info["fault_types"]}


def fault_codes(settings: dict) -> pd.DataFrame:
    """The fault system's own code list (what an analyst would get alongside the log)."""
    codes = settings["exports"]["fault_log"]["codes"]
    return pd.DataFrame({"code": list(codes), "description": [c["description"] for c in codes.values()]})


def fault_log(truth: dict, fault_types: pd.DataFrame, settings: dict,
              rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per defect (most of them): legacy code, unit, car, priority, open/closed."""
    cfg = settings["exports"]["fault_log"]
    code_of = legacy_code_lookup(cfg["codes"])
    repairs = truth["maintenance_event"].dropna(subset=["defect_id"]).set_index("defect_id")

    defects = truth["defects"].sort_values("raised_date")
    defects = keep_share(defects, settings["exports"]["coverage"], rng)
    rows, key = [], []
    for n, d in enumerate(defects.to_dict("records"), start=1):
        repair = repairs.loc[d["defect_id"]] if d["defect_id"] in repairs.index else None
        if repair is None:
            status, closed = "OPEN", ""
        elif repair["execution_status"] == "completed":
            status, closed = "CLOSED", format_date(repair["end_date"], cfg["date_format"])
        else:
            status, closed = "IN WORK", ""
        code = "XX99" if rng.random() < cfg["misc_code_share"] else code_of[d["fault_type"]]
        position = coach_position(d["coach_id"])
        fault_ref = f"F{n:06d}"
        rows.append({
            "fault_ref": fault_ref,
            "unit": format_set(d["set_id"], cfg["set_format"]),
            "car": "" if position is None else str(position),
            "fault_code": code,
            "description": fault_types.loc[d["fault_type"], "description"].upper(),
            "raised": format_date(d["raised_date"], cfg["date_format"]),
            "priority": PRIORITY_BY_SEVERITY[d["severity_score"]],
            "status": status,
            "closed": closed,
        })
        key.append({"fault_ref": fault_ref, "defect_id": d["defect_id"],
                    "repair_record_id": None if repair is None else repair["record_id"]})
    return pd.DataFrame(rows), pd.DataFrame(key)


def exam_schedule(truth: dict, settings: dict, rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per exam task (most of them), with the status of its latest event."""
    cfg = settings["exports"]["exam_schedule"]
    events = truth["maintenance_event"].dropna(subset=["exam_id"]).sort_values("start_date")
    latest = events.groupby("exam_id").tail(1).set_index("exam_id")  # a rebooked exam: the rebooking
    status_names = {"completed": "COMPLETE", "in progress": "IN PROGRESS", "cancelled": "CANCELLED"}

    exams = keep_share(truth["exam_schedule"].sort_values("task_raised_date"),
                       settings["exports"]["coverage"], rng)
    rows, key = [], []
    for n, e in enumerate(exams.to_dict("records"), start=1):
        event = latest.loc[e["exam_id"]] if e["exam_id"] in latest.index else None
        task_no = f"WO{n:05d}"
        rows.append({
            "task_no": task_no,
            "unit": format_set(e["set_id"], cfg["set_format"]),
            "exam": cfg["exam_names"][e["exam_type"]],
            "raised": format_date(e["task_raised_date"], cfg["date_format"]),
            "due": format_date(e["due_date"], cfg["date_format"]),
            "planned": format_date(e["planned_date"], cfg["date_format"]),
            "campaign": e["campaign_category"].upper(),
            "critical": "Y" if e["is_critical"] else "N",
            "status": "OPEN" if event is None else status_names[event["execution_status"]],
            "completed": "" if event is None else format_date(event["end_date"], cfg["date_format"]),
        })
        key.append({"task_no": task_no, "exam_id": e["exam_id"]})
    return pd.DataFrame(rows), pd.DataFrame(key)


def delay_log(truth: dict, settings: dict, rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per logged delay: train, station code, minutes, cause code, unit for fleet delays."""
    cfg = settings["exports"]["delay_log"]
    services = truth["service"].drop_duplicates("service_id").set_index("service_id")
    defect_set = truth["defects"].set_index("defect_id")["set_id"]

    delays = truth["delays"].merge(services[["sched_departure", "train_service"]],
                                   left_on="service_id", right_index=True).sort_values("sched_departure")
    delays = delays[delays["minutes"] >= cfg["min_minutes"]]
    delays = keep_share(delays, settings["exports"]["coverage"], rng)
    rows, key = [], []
    for n, d in enumerate(delays.to_dict("records"), start=1):
        unit = ""
        if isinstance(d["caused_by_defect_id"], str) and rng.random() < cfg["unit_known_share"]:
            unit = format_set(defect_set[d["caused_by_defect_id"]], cfg["set_format"])
        incident = f"DL{n:05d}"
        rows.append({
            "incident": incident,
            "date": format_date(d["sched_departure"], cfg["date_format"]),
            "train": d["train_service"],
            "location": cfg["station_codes"][d["location"]],
            "minutes": d["minutes"],
            "cause_code": cfg["cause_codes"][d["cause_category"]],
            "unit": unit,
        })
        key.append({"incident": incident, "service_id": d["service_id"], "location": d["location"]})
    return pd.DataFrame(rows), pd.DataFrame(key)
