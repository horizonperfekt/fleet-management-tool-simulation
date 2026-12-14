"""Generate passenger complaints.

NOT USED by the pipeline (out of scope for v1, see the plan). Kept because
removing it would change the random draws and so the rest of the generated data.

Four kinds, all on services that ran:
  - about a passenger-visible fault that was active on one of the sets
  - about a delay (more delay minutes, more complaints)
  - about cleanliness (more likely after a low cleaning score)
  - unrelated background (staff, other)
Passengers name their coach only some of the time. Fault and fault-delay
complaints keep caused_by_defect_id, so linking can be scored later.
"""

import numpy as np
import pandas as pd

# Passenger-facing topic for each fault system (what a passenger would complain about).
TOPIC_BY_SYSTEM = {
    "doors": "doors",
    "hvac": "temperature",
    "toilets": "toilets",
    "passenger_info": "information",
    "lighting": "lighting",
    "interior": "seats and interior",
    "catering": "catering",
    "bogie": "ride comfort",
    "power": "power and lighting",
}
TOPIC_BY_FAULT = {"INT-03": "wifi and power", "INT-04": "wifi and power"}
UNRELATED_TOPICS = ["staff", "other"]
SUBMIT_DELAY_HOURS = [0.25, 72]  # after arrival
CLEANLINESS_REFERENCE_SCORE = 7  # rate in config is at this score


def topic_for(fault_type: str, system: str) -> str:
    return TOPIC_BY_FAULT.get(fault_type, TOPIC_BY_SYSTEM.get(system, "other"))


def generate_complaints(services: pd.DataFrame, coaches: pd.DataFrame, defects: pd.DataFrame,
                        events: pd.DataFrame, delays: pd.DataFrame, cleaning: pd.DataFrame,
                        fault_types: pd.DataFrame, config: dict,
                        rng: np.random.Generator) -> pd.DataFrame:
    settings = config["complaints"]
    ran = services[~services["cancelled"]].copy()
    coaches_by_set = {set_id: df["coach_id"].to_numpy() for set_id, df in coaches.groupby("set_id")}
    sets_of_service = ran.groupby("service_id")["set_id"].apply(list)
    arrival = ran.drop_duplicates("service_id").set_index("service_id")["actual_arrival"]

    rows = []

    def add(service_id, set_ids, topic, defect_id=None, coach_id=None):
        """coach_id = the coach the complaint is about if known; else a random coach on the service."""
        if rng.random() < settings["coach_known_share"]:
            if coach_id is None:
                coach_id = str(rng.choice(np.concatenate([coaches_by_set[s] for s in set_ids])))
        else:
            coach_id = None
        hours = rng.uniform(*SUBMIT_DELAY_HOURS)
        rows.append({
            "complaint_id": None,  # numbered below
            "service_id": service_id,
            "coach_id": coach_id,
            "submitted_at": arrival[service_id] + pd.Timedelta(minutes=round(hours * 60)),
            "topic": topic,
            "caused_by_defect_id": defect_id,
        })

    # 1. Active passenger-visible faults: raised before departure, not yet fixed.
    visible = defects.merge(fault_types[["fault_type", "system", "passenger_visible"]], on="fault_type")
    visible = visible[visible["passenger_visible"]]
    fixed_at = events.dropna(subset=["defect_id"]).set_index("defect_id")["end_date"]
    visible["fixed_at"] = visible["defect_id"].map(fixed_at)
    active = ran.merge(visible, on="set_id")
    active = active[(active["raised_date"] <= active["sched_departure"])
                    & (active["fixed_at"].isna() | (active["fixed_at"] > active["sched_departure"]))]
    complain = rng.random(len(active)) < settings["per_visible_fault_per_service"]
    for row in active[complain].to_dict("records"):
        coach = row["coach_id"] if isinstance(row["coach_id"], str) else str(rng.choice(coaches_by_set[row["set_id"]]))
        add(row["service_id"], [row["set_id"]], topic_for(row["fault_type"], row["system"]), row["defect_id"], coach)

    # 2. Delays: each delay point brings Poisson(minutes x rate) complaints.
    for delay in delays.to_dict("records"):
        defect_id = delay["caused_by_defect_id"] if isinstance(delay["caused_by_defect_id"], str) else None
        for _ in range(rng.poisson(delay["minutes"] * settings["per_delay_minute"])):
            add(delay["service_id"], sets_of_service[delay["service_id"]], "delay", defect_id)

    # 3. Cleanliness, per set: rate scales with the set's latest cleaning score.
    done = cleaning.dropna(subset=["date_completed"]).sort_values("date_completed")
    ran = ran.sort_values("sched_departure")
    ran = pd.merge_asof(ran, done[["set_id", "date_completed", "score"]],
                        left_on="sched_departure", right_on="date_completed", by="set_id")
    score = ran["score"].fillna(CLEANLINESS_REFERENCE_SCORE)
    rate = settings["cleanliness_rate_per_set_service"] * (11 - score) / (11 - CLEANLINESS_REFERENCE_SCORE)
    for row in ran[rng.random(len(ran)) < rate].to_dict("records"):
        add(row["service_id"], [row["set_id"]], "cleanliness", coach_id=None)

    # 4. Unrelated background complaints, per service.
    for service_id, set_ids in sets_of_service.items():
        for _ in range(rng.poisson(settings["unrelated_rate_per_service"])):
            add(service_id, set_ids, str(rng.choice(UNRELATED_TOPICS)))

    complaints = pd.DataFrame(rows).sort_values(["submitted_at", "service_id"]).reset_index(drop=True)
    complaints["complaint_id"] = [f"CP{i:05d}" for i in range(1, len(complaints) + 1)]
    return complaints
