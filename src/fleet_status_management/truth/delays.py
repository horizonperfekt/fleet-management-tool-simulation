"""Generate delays and apply them to the services' actual times.

Fault delays: each defect causes a delay with chance delay_risk (from
fault_types). If the set is running a service when the fault appears, the
delay is at the next stop; otherwise at the origin of its next service
(the fault holds the departure).
Non-fault delays: a share of services get 1-3 delay points from operations,
infrastructure or external causes.

One delay per service and location (the table key); a second delay at the
same place is dropped.
Actual departure = scheduled + delay at the origin.
Actual arrival = scheduled + all delay minutes on the service (no recovery).
"""

import numpy as np
import pandas as pd


NEXT_SERVICE_WINDOW = pd.Timedelta(hours=12)  # fault found before a run delays it if it's this soon
EXTRA_POINT_CHANCE = 0.25                      # each extra delay point on a delayed service


def line_stops(config: dict) -> dict[tuple[str, str], list[str]]:
    """(origin, destination) -> stops in running order, both directions."""
    stops = {}
    for line in config["services"]["lines"]:
        forward = line["stops"]
        stops[(forward[0], forward[-1])] = forward
        stops[(forward[-1], forward[0])] = forward[::-1]
    return stops


def generate_delays(services: pd.DataFrame, defects: pd.DataFrame, fault_types: pd.DataFrame,
                    config: dict, rng: np.random.Generator) -> pd.DataFrame:
    settings = config["delays"]
    stops_of = line_stops(config)
    delay_risk = fault_types.set_index("fault_type")["delay_risk"]

    ran = services[~services["cancelled"]]
    services_by_set = {set_id: df.sort_values("sched_departure") for set_id, df in ran.groupby("set_id")}
    rows, used = [], set()  # used = (service_id, location) already delayed

    def add(service_id, location, minutes, cause, defect_id=None):
        if (service_id, location) in used:
            return
        used.add((service_id, location))
        rows.append({
            "service_id": service_id,
            "location": location,
            "minutes": int(minutes),
            "cause_category": cause,
            "caused_by_defect_id": defect_id,
        })

    # Fault delays, oldest defect first.
    for defect in defects.sort_values("raised_date").to_dict("records"):
        if rng.random() >= delay_risk[defect["fault_type"]]:
            continue
        set_services = services_by_set.get(defect["set_id"], ran.iloc[:0])  # spares may have none
        raised = defect["raised_date"]
        running = set_services[(set_services["sched_departure"] <= raised)
                               & (set_services["sched_arrival"] > raised)]
        if len(running):
            service = running.iloc[0]
            stops = stops_of[(service["origin"], service["destination"])]
            share_done = (raised - service["sched_departure"]) / (service["sched_arrival"] - service["sched_departure"])
            stop_index = min(len(stops) - 1, 1 + int(share_done * (len(stops) - 1)))
        else:
            upcoming = set_services[(set_services["sched_departure"] > raised)
                                    & (set_services["sched_departure"] <= raised + NEXT_SERVICE_WINDOW)]
            if not len(upcoming):
                continue
            service = upcoming.iloc[0]
            stops = stops_of[(service["origin"], service["destination"])]
            stop_index = 0
        minutes = rng.integers(settings["fault_minutes"][0], settings["fault_minutes"][1] + 1)
        add(service["service_id"], stops[stop_index], minutes, "fleet faults", defect["defect_id"])

    # Non-fault delays, per service (not per set).
    causes = list(settings["cause_weights"])
    cause_weights = np.array(list(settings["cause_weights"].values()))
    cause_weights = cause_weights / cause_weights.sum()
    for service in ran.drop_duplicates("service_id").to_dict("records"):
        if rng.random() >= settings["non_fault_rate_per_service"]:
            continue
        stops = stops_of[(service["origin"], service["destination"])]
        n_points = 1 + rng.binomial(settings["max_points_per_service"] - 1, EXTRA_POINT_CHANCE)
        for location in rng.choice(stops, size=min(n_points, len(stops)), replace=False):
            minutes = rng.integers(settings["non_fault_minutes"][0], settings["non_fault_minutes"][1] + 1)
            add(service["service_id"], str(location), minutes, str(rng.choice(causes, p=cause_weights)))

    return pd.DataFrame(rows)


def apply_delays(services: pd.DataFrame, delays: pd.DataFrame) -> pd.DataFrame:
    """Fill actual_departure / actual_arrival from the delays (both set rows of a service)."""
    services = services.copy()
    at_origin = delays.merge(services[["service_id", "origin"]].drop_duplicates(), on="service_id")
    departure_minutes = (at_origin[at_origin["location"] == at_origin["origin"]]
                         .groupby("service_id")["minutes"].sum())
    total_minutes = delays.groupby("service_id")["minutes"].sum()

    late_departure = pd.to_timedelta(services["service_id"].map(departure_minutes).fillna(0), unit="min")
    late_arrival = pd.to_timedelta(services["service_id"].map(total_minutes).fillna(0), unit="min")
    ran = ~services["cancelled"]
    services.loc[ran, "actual_departure"] = services.loc[ran, "sched_departure"] + late_departure[ran]
    services.loc[ran, "actual_arrival"] = services.loc[ran, "sched_arrival"] + late_arrival[ran]
    return services
