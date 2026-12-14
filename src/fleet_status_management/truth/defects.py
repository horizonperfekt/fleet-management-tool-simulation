"""Generate defects and their repair maintenance events.

Defects appear at a weekly rate x the set's reliability_factor, fault type
weighted by frequency_weight. Each defect gets exactly one repair event:
  - urgent (breakdown-critical or severity 3): the set finishes its current
    run and is taken out of service within hours
  - otherwise fixed tonight in the depot, or deferred to a later night
Some fixes don't hold: the same fault comes back on the same set/coach, with
previous_maintenance_id pointing to the repair that didn't hold.
"""

import numpy as np
import pandas as pd

from fleet_status_management.truth.common import (
    as_of_end, random_days, random_hours, simulation_days, time_in_window,
)

RAISED_WINDOW = ["05:00", "23:00"]           # when defects get reported
SAME_NIGHT_MIN_WAIT = pd.Timedelta(minutes=30)
AFTER_RUN_WAIT = pd.Timedelta(minutes=15)    # urgent repair starts after the set's run ends


def pick_severity(default: int, override_share: float, rng: np.random.Generator) -> int:
    """Default severity, sometimes one higher or lower (kept within 1-3)."""
    if rng.random() < override_share:
        return int(np.clip(default + rng.choice([-1, 1]), 1, 3))
    return int(default)


def running_service_end(set_services: pd.DataFrame, moment: pd.Timestamp) -> pd.Timestamp | None:
    """Scheduled arrival of the service the set is running at `moment`, if any."""
    running = set_services[(set_services["sched_departure"] <= moment)
                           & (set_services["sched_arrival"] > moment)]
    return running["sched_arrival"].iloc[0] if len(running) else None


def generate_defects(trainsets: pd.DataFrame, coaches: pd.DataFrame, services: pd.DataFrame,
                     fault_types: pd.DataFrame, config: dict,
                     rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (defects, repair events). Temporary ids: defects "D1", events "R1"."""
    faults = config["faults"]
    repair = faults["repair"]
    night_window = config["depot"]["night_window"]
    end_of_as_of = as_of_end(config)
    days = simulation_days(config)
    days = days[days < end_of_as_of]

    fault_info = fault_types.set_index("fault_type")
    weights = fault_types["frequency_weight"] / fault_types["frequency_weight"].sum()
    ran = services[~services["cancelled"]]
    services_by_set = {set_id: df for set_id, df in ran.groupby("set_id")}
    coaches_by_set = {set_id: df for set_id, df in coaches.groupby("set_id")}

    # Worklist of defects to process: base defects first, repeats are appended.
    todo = []
    for set_id, factor in zip(trainsets["set_id"], trainsets["reliability_factor"]):
        rate_per_day = faults["base_rate_per_set_per_week"] / 7 * factor
        for day, n in zip(days, rng.poisson(rate_per_day, size=len(days))):
            for _ in range(n):
                todo.append({
                    "set_id": set_id,
                    "coach_id": None,  # chosen below
                    "raised_date": time_in_window(day, RAISED_WINDOW, rng),
                    "previous_maintenance_id": None,
                    "fault_type": str(rng.choice(fault_types["fault_type"], p=weights)),
                })

    defect_rows, event_rows = [], []
    for defect in todo:  # the list grows while looping when a fault repeats
        info = fault_info.loc[defect["fault_type"]]
        set_id, raised = defect["set_id"], defect["raised_date"]

        if info["coach_level"] and defect["coach_id"] is None:
            candidates = coaches_by_set[set_id]
            if isinstance(info["allowed_coach_types"], str):  # empty = any coach
                candidates = candidates[candidates["type"].isin(info["allowed_coach_types"].split("|"))]
            defect["coach_id"] = str(rng.choice(candidates["coach_id"]))

        severity = pick_severity(info["default_severity"], faults["severity_override_share"], rng)
        defect_id = f"D{len(defect_rows) + 1}"
        defect_rows.append({
            **defect,
            "defect_id": defect_id,
            "severity_score": severity,
            "breakdown_critical": bool(info["breakdown_critical"]),
        })

        # When the repair starts.
        if info["breakdown_critical"] or severity == 3:
            start = raised + random_hours(repair["urgent_start_hours"], rng)
            run_end = running_service_end(services_by_set.get(set_id, ran.iloc[:0]), raised)
            if run_end is not None and start < run_end + AFTER_RUN_WAIT:
                start = run_end + AFTER_RUN_WAIT
        elif rng.random() < repair["immediate_share"]:
            start = max(time_in_window(raised, night_window, rng), raised + SAME_NIGHT_MIN_WAIT)
        else:
            start = time_in_window(raised + random_days(repair["deferred_days"], rng), night_window, rng)

        if start > end_of_as_of:  # still open: no repair yet
            continue
        end = start + random_hours(repair["duration_hours"], rng)
        finished = end <= end_of_as_of
        record_id = f"R{len(event_rows) + 1}"
        event_rows.append({
            "set_id": set_id,
            "record_id": record_id,
            "exam_id": None,
            "defect_id": defect_id,
            "start_date": start,
            "end_date": end if finished else pd.NaT,
            "execution_status": "completed" if finished else "in progress",
            "type": "repair",
        })

        # Some fixes don't hold: the same fault comes back on the same coach.
        if finished and rng.random() < faults["repeats"]["share"]:
            comes_back = end.normalize() + random_days(faults["repeats"]["gap_days"], rng)
            comes_back = time_in_window(comes_back, RAISED_WINDOW, rng)
            if comes_back <= end_of_as_of:
                todo.append({
                    "set_id": set_id,
                    "coach_id": defect["coach_id"],
                    "raised_date": comes_back,
                    "previous_maintenance_id": record_id,
                    "fault_type": defect["fault_type"],
                })

    return pd.DataFrame(defect_rows), pd.DataFrame(event_rows)
