"""Generate cleaning inspections.

Each set gets a routine clean every few days and a deep clean every couple
of months (a deep clean replaces that night's routine one). Cleaning happens
overnight, between the set's last arrival and its first departure, so it
never cancels a service. Deep cleans score higher on average.
"""

import numpy as np
import pandas as pd

from fleet_status_management.truth.common import as_of_end, simulation_days, time_in_window


def neighbour_service(set_services: pd.DataFrame, moment: pd.Timestamp, before: bool) -> str | None:
    """service_id of the set's last service ending before `moment`, or first one starting after it."""
    if before:
        earlier = set_services[set_services["sched_arrival"] <= moment]
        return earlier["service_id"].iloc[-1] if len(earlier) else None
    later = set_services[set_services["sched_departure"] >= moment]
    return later["service_id"].iloc[0] if len(later) else None


def generate_cleaning(trainsets: pd.DataFrame, services: pd.DataFrame, config: dict,
                      rng: np.random.Generator) -> pd.DataFrame:
    settings = config["cleaning"]
    end_of_as_of = as_of_end(config)
    days = simulation_days(config)
    low_score, high_score = settings["score_range"]

    ran = services[~services["cancelled"]]
    services_by_set = {set_id: df.sort_values("sched_departure") for set_id, df in ran.groupby("set_id")}

    rows = []
    for set_id in trainsets["set_id"]:
        # Random offsets so sets aren't all cleaned on the same nights.
        routine_offset = rng.integers(0, settings["routine_every_days"])
        deep_offset = rng.integers(0, settings["deep_every_days"])
        for day_no, day in enumerate(days):
            if (day_no - deep_offset) % settings["deep_every_days"] == 0:
                clean_type = "deep"
            elif (day_no - routine_offset) % settings["routine_every_days"] == 0:
                clean_type = "routine"
            else:
                continue

            started = time_in_window(day, settings["start_window"], rng)
            if started > end_of_as_of:
                continue
            completed = started + pd.Timedelta(hours=settings["duration_hours"][clean_type])
            if completed > end_of_as_of:
                completed = pd.NaT
            score = rng.normal(settings["score_mean"][clean_type], settings["score_sd"])
            set_services = services_by_set.get(set_id, ran.iloc[:0])  # spares may have none
            rows.append({
                "inspection_id": None,  # numbered below
                "last_service_id": neighbour_service(set_services, started, before=True),
                "next_service_id": (None if pd.isna(completed)
                                    else neighbour_service(set_services, completed, before=False)),
                "date_started": started,
                "date_completed": completed,
                "set_id": set_id,
                "type": clean_type,
                "score": int(np.clip(round(score), low_score, high_score)),
            })

    cleaning = pd.DataFrame(rows).sort_values(["date_started", "set_id"]).reset_index(drop=True)
    cleaning["inspection_id"] = [f"CL{i:05d}" for i in range(1, len(cleaning) + 1)]
    return cleaning
