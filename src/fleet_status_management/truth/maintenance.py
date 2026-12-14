"""Combine exam and repair events, give everything readable ids, and deal with
services that clash with maintenance.

Clash rule: a set can't run a service while it's in the depot. For a service
of the set that overlaps a started (in progress or completed) event:
  - urgent repair (breakdown-critical or severity 3): no time to arrange
    cover, the service is cancelled (both sets: a service needs both)
  - planned maintenance (exams, other repairs): a free spare set takes over
    the service; if no spare is free, the service is cancelled
Cancelled events never took the set out of service, so they don't clash.

Simplification: exam due dates by km were computed from the timetabled
services, before spares took some over and some were cancelled, so they can
be a little off. Spares get days-based exams only. Accepted for v1.
"""

import pandas as pd

from fleet_status_management.truth.common import as_of_end, chronological_ids
from fleet_status_management.truth.service import TURNAROUND_MIN

TURNAROUND = pd.Timedelta(minutes=TURNAROUND_MIN)  # a spare needs this gap between jobs


def assign_ids(exam_schedule: pd.DataFrame, defects: pd.DataFrame,
               exam_events: pd.DataFrame, repair_events: pd.DataFrame):
    """Swap temporary ids for readable ones numbered in time order:
    exams EX00001, defects D00001, maintenance events M00001."""
    exam_schedule, exam_ids = chronological_ids(
        exam_schedule, "exam_id", "EX", ["task_raised_date", "set_id", "exam_type"])
    defects, defect_ids = chronological_ids(defects, "defect_id", "D", ["raised_date", "set_id"])

    events = pd.concat([exam_events, repair_events], ignore_index=True)
    events["exam_id"] = events["exam_id"].map(exam_ids)
    events["defect_id"] = events["defect_id"].map(defect_ids)
    events, record_ids = chronological_ids(events, "record_id", "M", ["start_date", "set_id"])
    defects["previous_maintenance_id"] = defects["previous_maintenance_id"].map(record_ids)

    columns = ["set_id", "record_id", "exam_id", "defect_id", "start_date", "end_date",
               "execution_status", "type"]
    return exam_schedule, defects, events[columns]


def overlaps(start_a, end_a, start_b, end_b) -> bool:
    return start_a < end_b and end_a > start_b


def cover_or_cancel(services: pd.DataFrame, events: pd.DataFrame, defects: pd.DataFrame,
                    trainsets: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Hand clashing services to spares or cancel them.

    Adds planned_set_id (the set the timetable assigned; set_id becomes the
    set that actually ran) and cancel_reason (operational / maintenance).
    """
    services = services.copy()
    services["planned_set_id"] = services["set_id"]
    services["cancel_reason"] = services["cancelled"].map({True: "operational", False: None})

    started = events[events["execution_status"] != "cancelled"].copy()
    # In-progress events have no end yet: the set is out until at least as_of.
    started["end_date"] = started["end_date"].fillna(as_of_end(config))
    urgent_defects = defects.loc[defects["breakdown_critical"] | (defects["severity_score"] == 3), "defect_id"]
    started["urgent"] = started["defect_id"].isin(urgent_defects)

    # Which service rows clash, and is any of the clashes urgent?
    pairs = services[~services["cancelled"]].reset_index().merge(
        started[["set_id", "start_date", "end_date", "urgent"]], on="set_id")
    clash = (pairs["sched_departure"] < pairs["end_date"]) & (pairs["sched_arrival"] > pairs["start_date"])
    urgent_by_row = pairs[clash].groupby("index")["urgent"].any()

    def cancel(service_id):
        rows = services["service_id"] == service_id
        services.loc[rows, ["cancelled", "cancel_reason"]] = [True, "maintenance"]
        services.loc[rows, ["actual_departure", "actual_arrival"]] = pd.NaT

    # 1. Urgent repairs: cancel straight away.
    for service_id in services.loc[urgent_by_row[urgent_by_row].index, "service_id"].unique():
        cancel(service_id)

    # 2. Planned maintenance: find a free spare, oldest service first.
    #    busy = when each spare can't take a job: its own maintenance, then services it covers.
    spares = trainsets.loc[trainsets["is_spare"], "set_id"].tolist()
    busy = {spare: list(zip(started.loc[started["set_id"] == spare, "start_date"],
                            started.loc[started["set_id"] == spare, "end_date"]))
            for spare in spares}
    covered = {spare: 0 for spare in spares}
    needs_cover = services.loc[urgent_by_row[~urgent_by_row].index]
    needs_cover = needs_cover[~needs_cover["cancelled"]].sort_values("sched_departure")

    for service_id, rows in needs_cover.groupby("service_id", sort=False):
        departure, arrival = rows["sched_departure"].iloc[0], rows["sched_arrival"].iloc[0]
        free = [spare for spare in spares
                if not any(overlaps(departure - TURNAROUND, arrival + TURNAROUND, start, end)
                           for start, end in busy[spare])]
        if len(free) < len(rows):  # both sets of a pair may be out at once
            cancel(service_id)
            continue
        free.sort(key=lambda spare: covered[spare])  # share the work between spares
        for row_index, spare in zip(rows.index, free):
            covered[spare] += 1
            services.loc[row_index, "set_id"] = spare
            busy[spare].append((departure, arrival))

    # planned_set_id next to set_id
    columns = services.columns.drop("planned_set_id").tolist()
    columns.insert(columns.index("set_id") + 1, "planned_set_id")
    return services[columns]
