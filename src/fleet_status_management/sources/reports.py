"""Decide which free-text reports get written, by whom, and what they must say.

Each report is a "spec": the kind of report, the reporter's role, when it was
submitted, the truth records it's about, and whether the set is mentioned.
The facts (the bullet list the writer turns into text) are rendered from the
spec at the end, so a spec can still be changed (mixed, missing set) first.

Kinds and the truth records each one describes (the answer key):
  fault         -> a defect
  maintenance   -> a maintenance event (exam or repair, started/done/cancelled)
  delay         -> a delay (cause given only in general terms)
  cleaning      -> a cleaning inspection
  fault+repair  -> a defect and its repair ("found it, fixed it")
  delay+fault   -> a delay and the defect that caused it
  complaint     -> a passenger complaint (its own output file)
"""

from collections.abc import Mapping

import numpy as np
import pandas as pd

from fleet_status_management.sources.common import coach_position, set_number

TIME = "%H:%M on %d %b %Y"
URGENT_NOTE = "Impact: serious, the train may have to come out of service"


def minutes(low: float, high: float, rng: np.random.Generator) -> pd.Timedelta:
    return pd.Timedelta(minutes=round(rng.uniform(low, high)))


def pick_role(weights: Mapping[str, float], rng: np.random.Generator) -> str:
    roles = list(weights)
    p = np.array(list(weights.values()))
    return str(rng.choice(roles, p=p / p.sum()))


class ReportBuilder:
    def __init__(self, truth: dict, fault_types: pd.DataFrame, exam_types: pd.DataFrame,
                 settings: dict, rng: np.random.Generator):
        self.truth = truth
        self.fault_types = fault_types
        self.exam_types = exam_types
        self.cfg = settings["reports"]
        self.rng = rng
        self.coach_type = truth["coaches"].set_index("coach_id")["type"]
        self.services = truth["service"].drop_duplicates("service_id").set_index("service_id")
        self.defects = truth["defects"].set_index("defect_id")
        self.events = truth["maintenance_event"]
        self.repair_of = self.events.dropna(subset=["defect_id"]).set_index("defect_id")
        self.exam_type_of = truth["exam_schedule"].set_index("exam_id")["exam_type"]
        self.event_by_id = self.events.set_index("record_id")
        self.cleaning_by_id = truth["cleaning_inspection"].set_index("inspection_id")
        self.complaint_by_id = truth["complaints"].set_index("complaint_id")
        self.delay_by_key = truth["delays"].set_index(["service_id", "location"])
        self.specs: list[dict] = []

    # ---------- choosing what gets reported ----------

    def sample(self, df: pd.DataFrame, share) -> pd.DataFrame:
        return df[self.rng.random(len(df)) < share]  # share: one number or one per row

    def pick_some(self, items: list[dict], n: int) -> list[dict]:
        """n different items, at random."""
        return [items[i] for i in self.rng.choice(len(items), size=n, replace=False)]

    def add(self, kind, role, submitted_at, records, set_id):
        spec = {"uid": len(self.specs), "kind": kind, "role": role, "submitted_at": submitted_at,
                "records": records, "set_id": set_id, "set_shown": True, "duplicate_of": None}
        self.specs.append(spec)
        return spec

    def fault_role(self, defect) -> str:
        if bool(self.fault_types.loc[defect["fault_type"], "passenger_visible"]):
            return pick_role({"crew": 0.5, "inspector": 0.25, "driver": 0.25}, self.rng)
        return pick_role({"driver": 0.5, "depot_staff": 0.3, "inspector": 0.2}, self.rng)

    def build(self) -> list[dict]:
        share = self.cfg["share"]

        for defect_id, d in self.sample(self.defects, share["fault"]).iterrows():
            self.add("fault", self.fault_role(d), d["raised_date"] + minutes(0, 30, self.rng),
                     {"defect": defect_id}, d["set_id"])

        for e in self.sample(self.events, share["maintenance"]).to_dict("records"):
            status = e["execution_status"]
            when = e["end_date"] if status == "completed" else e["start_date"]
            role = "control" if status == "cancelled" and self.rng.random() < 0.5 else "depot_staff"
            self.add("maintenance", role, when + minutes(0, 60, self.rng), {"event": e["record_id"]}, e["set_id"])

        delays = self.truth["delays"]
        delay_share = np.where(delays["cause_category"] == "fleet faults", share["delay_fleet_fault"], share["delay"])
        for d in self.sample(delays, delay_share).to_dict("records"):
            service = self.services.loc[d["service_id"]]
            self.add("delay", pick_role({"driver": 0.5, "control": 0.5}, self.rng),
                     service["actual_arrival"] + minutes(0, 60, self.rng),
                     {"delay": (d["service_id"], d["location"])}, None)

        for c in self.sample(self.truth["cleaning_inspection"], share["cleaning"]).to_dict("records"):
            when = c["date_started"] if pd.isna(c["date_completed"]) else c["date_completed"]
            self.add("cleaning", pick_role({"inspector": 0.6, "depot_staff": 0.4}, self.rng),
                     when + minutes(0, 60, self.rng), {"cleaning": c["inspection_id"]}, c["set_id"])

        n_reports = len(self.specs)
        self.make_mixed(round(self.cfg["mixed_share"] * n_reports))
        self.make_duplicates(round(self.cfg["duplicate_share"] * n_reports))
        self.hide_sets(round(self.cfg["missing_set_share"] * n_reports))

        # Complaints: NOT USED by the pipeline (out of scope for v1). Kept because they share
        # the random sequence with the reports: removing them would change every report.
        for c in self.sample(self.truth["complaints"], share["complaint"]).to_dict("records"):
            self.add("complaint", "passenger", c["submitted_at"], {"complaint": c["complaint_id"]}, None)
        return self.specs

    def make_mixed(self, n: int) -> None:
        """Turn some single reports into two-record ones."""
        within = pd.Timedelta(hours=self.cfg["mixed_repair_within_hours"])

        def fixed_soon(spec):
            defect_id = spec["records"]["defect"]
            if defect_id not in self.repair_of.index:
                return False
            repair = self.repair_of.loc[defect_id]
            return (repair["execution_status"] == "completed"
                    and repair["start_date"] - self.defects.loc[defect_id, "raised_date"] <= within)

        def fault_delay(spec):
            return isinstance(self.delay_row(spec)["caused_by_defect_id"], str)

        repair_pool = [s for s in self.specs if s["kind"] == "fault" and fixed_soon(s)]
        delay_pool = [s for s in self.specs if s["kind"] == "delay" and fault_delay(s)]
        n_repair = min(len(repair_pool), max(n // 2, n - len(delay_pool)))
        n_delay = min(len(delay_pool), n - n_repair)

        for spec in self.pick_some(repair_pool, n_repair):
            repair = self.repair_of.loc[spec["records"]["defect"]]
            spec.update(kind="fault+repair",
                        role=pick_role({"depot_staff": 0.6, "inspector": 0.4}, self.rng),
                        submitted_at=repair["end_date"] + minutes(0, 60, self.rng))
            spec["records"]["event"] = repair["record_id"]
        for spec in self.pick_some(delay_pool, n_delay):
            defect_id = self.delay_row(spec)["caused_by_defect_id"]
            spec.update(kind="delay+fault", role="driver", set_id=self.defects.loc[defect_id, "set_id"])
            spec["records"]["defect"] = defect_id

    def make_duplicates(self, n: int) -> None:
        """A second person reports a fault that's already been reported."""
        pool = [s for s in self.specs if s["kind"] in ("fault", "fault+repair")]
        for original in self.pick_some(pool, min(n, len(pool))):
            defect_id = original["records"]["defect"]
            defect = self.defects.loc[defect_id]
            roles = {"crew": 1.0, "driver": 1.0, "inspector": 1.0, "depot_staff": 1.0}
            roles.pop(original["role"], None)
            copy = self.add("fault", pick_role(roles, self.rng),
                            defect["raised_date"] + minutes(10, 180, self.rng),
                            {"defect": defect_id}, defect["set_id"])
            copy["duplicate_of"] = original["uid"]

    def hide_sets(self, n: int) -> None:
        """The reporter forgets to say which set: the assistant should ask."""
        pool = [s for s in self.specs
                if s["kind"] in ("fault", "maintenance", "cleaning", "fault+repair")]
        for spec in self.pick_some(pool, min(n, len(pool))):
            spec["set_shown"] = False

    # ---------- rendering facts ----------

    def delay_row(self, spec) -> pd.Series:
        service_id, location = spec["records"]["delay"]
        return self.delay_by_key.loc[(service_id, location)]

    def set_ref(self, set_id: str) -> str:
        return str(self.rng.choice(self.cfg["set_forms"])).format(n=set_number(set_id))

    def coach_ref(self, coach_id) -> str | None:
        position = coach_position(coach_id)
        if position is None:
            return None
        if self.coach_type[coach_id] == "cafe" and self.rng.random() < 0.5:
            return str(self.rng.choice(self.cfg["cafe_forms"]))
        return str(self.rng.choice(self.cfg["coach_forms"])).format(pos=position)

    def train_lines(self, spec) -> list[str]:
        if spec["set_shown"]:
            return [f"Train: {self.set_ref(spec['set_id'])}"]
        return ["Train: leave out which train or set it is, and don't mention that it's missing"]

    def fault_lines(self, defect_id) -> list[str]:
        d = self.defects.loc[defect_id]
        lines = []
        coach = self.coach_ref(d["coach_id"])
        if coach:
            lines.append(f"Coach: {coach}")
        lines.append(f"Problem: {self.fault_types.loc[d['fault_type'], 'description']}")
        lines.append(f"Noticed at: {d['raised_date']:{TIME}}")
        if d["breakdown_critical"] or d["severity_score"] == 3:
            lines.append(URGENT_NOTE)
        return lines

    def journey(self, service_id) -> str:
        s = self.services.loc[service_id]
        return (f"{s['train_service']}, the {s['sched_departure']:%H:%M} {s['origin']} to "
                f"{s['destination']} on {s['sched_departure']:%d %b %Y}")

    def facts(self, spec) -> list[str]:
        kind, records = spec["kind"], spec["records"]

        if kind in ("fault", "fault+repair"):
            lines = self.train_lines(spec) + self.fault_lines(records["defect"])
            if kind == "fault+repair":
                end = self.repair_of.loc[records["defect"], "end_date"]
                lines.append(f"Fixed: on the spot (by the writer or a colleague), finished at {end:{TIME}}")
            return lines

        if kind == "maintenance":
            e = self.event_by_id.loc[records["event"]]
            if e["type"] == "exam":
                exam_type = self.exam_type_of[e["exam_id"]]
                job = f"{exam_type} exam ({self.exam_types.loc[exam_type, 'description']})"
            else:
                d = self.defects.loc[e["defect_id"]]
                coach = self.coach_ref(d["coach_id"])
                job = f"repair: {self.fault_types.loc[d['fault_type'], 'description']}" + (f", {coach}" if coach else "")
            if e["execution_status"] == "completed":
                status = f"finished at {e['end_date']:{TIME}}"
            elif e["execution_status"] == "in progress":
                status = f"started at {e['start_date']:{TIME}}, still in progress"
            else:
                status = f"cancelled, it was due to start at {e['start_date']:{TIME}}"
            return self.train_lines(spec) + [f"Job: {job}", f"Status: {status}"]

        if kind in ("delay", "delay+fault"):
            d = self.delay_row(spec)
            lines = [f"Service: {self.journey(records['delay'][0])}",
                     f"Delay: {d['minutes']} minutes at {records['delay'][1]}"]
            if kind == "delay+fault":
                defect = self.defects.loc[records["defect"]]
                coach = self.coach_ref(defect["coach_id"])
                lines.append(f"Cause: {self.fault_types.loc[defect['fault_type'], 'description']} on "
                             f"{self.set_ref(defect['set_id'])}" + (f", {coach}" if coach else ""))
            elif d["cause_category"] == "fleet faults":
                lines.append("Cause: a problem with the train (no details)")
            else:
                lines.append(f"Cause: {self.rng.choice(self.cfg['non_fault_reasons'][d['cause_category']])}")
            return lines

        if kind == "cleaning":
            c = self.cleaning_by_id.loc[records["cleaning"]]
            done = (f"finished at {c['date_completed']:{TIME}}" if pd.notna(c["date_completed"])
                    else f"started at {c['date_started']:{TIME}}, not finished yet")
            return self.train_lines(spec) + [
                f"Clean: {c['type']} clean, {done}",
                f"Score: {c['score']}/10",
                "You may mention one or two things that were clean or dirty, matching the score",
            ]

        if kind == "complaint":
            c = self.complaint_by_id.loc[records["complaint"]]
            s = self.services.loc[c["service_id"]]
            lines = [f"Mood: {self.rng.choice(self.cfg['passenger_moods'])}",
                     f"Journey: the {s['sched_departure']:%H:%M} {s['origin']} to {s['destination']} "
                     f"on {s['sched_departure']:%d %b %Y}"]
            position = coach_position(c["coach_id"])
            if position:
                lines.append(f"Coach: {position}")
            topic = c["topic"]
            if isinstance(c["caused_by_defect_id"], str) and topic != "delay":
                fault = self.fault_types.loc[self.defects.loc[c["caused_by_defect_id"], "fault_type"], "description"]
                lines.append(f"About: {fault} (as a passenger experienced it)")
            elif topic == "delay":
                late = round((s["actual_arrival"] - s["sched_arrival"]).total_seconds() / 60)
                lines.append(f"About: the train arrived {late} minutes late")
            elif topic == "cleanliness":
                lines.append("About: the train was dirty")
            elif topic == "staff":
                lines.append("About: rude or unhelpful staff (make up a plausible situation)")
            else:
                lines.append("About: something other than faults, delays, cleanliness or staff "
                             "(make one up, e.g. ticketing or seat reservations)")
            return lines
        raise ValueError(kind)

    def answer_key(self, spec) -> dict:
        records = spec["records"]
        types = {"fault": ["fault"], "maintenance": ["maintenance_event"], "delay": ["delay"],
                 "cleaning": ["cleaning_inspection"], "fault+repair": ["fault", "maintenance_event"],
                 "delay+fault": ["delay", "fault"], "complaint": ["complaint"]}[spec["kind"]]
        delay = records.get("delay")
        return {
            "record_types": types,
            "set_id": spec["set_id"],
            "set_mentioned": spec["set_shown"] and spec["set_id"] is not None,
            "defect_id": records.get("defect"),
            "maintenance_record_id": records.get("event"),
            "service_id": delay[0] if delay else None,
            "location": delay[1] if delay else None,
            "inspection_id": records.get("cleaning"),
            "complaint_id": records.get("complaint"),
        }
