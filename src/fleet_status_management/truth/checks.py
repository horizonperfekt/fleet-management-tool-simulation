"""Sanity checks on the truth tables, and a summary to eyeball the whole fleet.

Hard checks (keys, links, dates) stop the run. Soft checks (does the data
look realistic?) only print a warning, since another seed or config can
legitimately land a bit differently.
"""

import numpy as np
import pandas as pd

EXAM_STATUSES = {"in progress", "cancelled", "completed"}


def check(condition: bool | np.bool_, message: str) -> None:
    """Stop with a clear message if a sanity check fails."""
    if not condition:
        raise ValueError(f"Check failed: {message}")


def soft_check(condition: bool | np.bool_, message: str) -> None:
    print(f"  {'ok  ' if condition else 'WARN'} {message}")


def links(child: pd.Series, parent: pd.Series) -> bool:
    """Every non-empty value in child exists in parent (a foreign key)."""
    return bool(child.dropna().isin(parent).all())


def check_fleet(trainsets: pd.DataFrame, coaches: pd.DataFrame) -> None:
    check(trainsets["set_id"].is_unique, "set_id is unique")
    check(coaches["coach_id"].is_unique, "coach_id is unique")
    check(coaches.groupby("set_id").size().equals(trainsets.set_index("set_id")["n_coaches"]),
          "each set has n_coaches coaches")


def check_services(services: pd.DataFrame, trainsets: pd.DataFrame, config: dict) -> None:
    sets_per_service = config["services"]["sets_required_per_service"]
    check(not services.duplicated(["service_id", "set_id"]).any(), "service_id + set_id is unique")
    check(links(services["set_id"], trainsets["set_id"]), "every set_id exists in trainset")
    check((services.groupby("service_id").size() == sets_per_service).all(),
          f"every service has {sets_per_service} sets")
    check(links(services["planned_set_id"], trainsets.loc[~trainsets["is_spare"], "set_id"]),
          "the timetable only uses non-spare sets")
    covered = services["set_id"] != services["planned_set_id"]
    check(services.loc[covered, "set_id"].isin(trainsets.loc[trainsets["is_spare"], "set_id"]).all(),
          "only spares take over another set's service")
    check(not services.loc[covered, "cancelled"].any(), "covered services ran")

    by_set = services.sort_values(["set_id", "sched_departure"])
    previous = by_set.groupby("set_id")[["sched_arrival"]].shift()
    check((previous["sched_arrival"].isna() | (by_set["sched_departure"] > previous["sched_arrival"])).all(),
          "a set never runs two services at once")
    # The timetable is continuous per planned set (a set in the depot, or a
    # spare, is moved empty to where it's needed).
    by_plan = services.sort_values(["planned_set_id", "sched_departure"])
    previous = by_plan.groupby("planned_set_id")[["destination"]].shift()
    check((previous["destination"].isna() | (by_plan["origin"] == previous["destination"])).all(),
          "each timetabled service starts where the previous one ended")
    ran = services[~services["cancelled"]]
    check(ran[["actual_departure", "actual_arrival"]].notna().all().all(), "services that ran have actual times")
    check(services.loc[services["cancelled"], ["actual_departure", "actual_arrival"]].isna().all().all(),
          "cancelled services have no actual times")
    check((ran["actual_departure"] >= ran["sched_departure"]).all()
          and (ran["actual_arrival"] >= ran["sched_arrival"]).all(), "nothing runs early")
    check((services.groupby("service_id")["cancelled"].nunique() == 1).all(),
          "both sets of a service are cancelled together")


def check_maintenance(exam_schedule: pd.DataFrame, defects: pd.DataFrame, events: pd.DataFrame,
                      trainsets: pd.DataFrame, coaches: pd.DataFrame, services: pd.DataFrame,
                      exam_types: pd.DataFrame, fault_types: pd.DataFrame) -> None:
    check(exam_schedule["exam_id"].is_unique, "exam_id is unique")
    check(defects["defect_id"].is_unique, "defect_id is unique")
    check(events["record_id"].is_unique, "record_id is unique")
    check(links(exam_schedule["exam_type"], exam_types["exam_type"]), "exam_type exists in exam_types")
    check(links(defects["fault_type"], fault_types["fault_type"]), "fault_type exists in fault_types")
    check(links(defects["coach_id"], coaches["coach_id"]), "defect coach_id exists in coaches")
    check(links(events["exam_id"], exam_schedule["exam_id"]), "event exam_id exists in exam_schedule")
    check(links(events["defect_id"], defects["defect_id"]), "event defect_id exists in defects")
    check(links(defects["previous_maintenance_id"], events["record_id"]),
          "previous_maintenance_id exists in maintenance_event")
    for table in (exam_schedule, defects, events):
        check(links(table["set_id"], trainsets["set_id"]), "set_id exists in trainset")

    coach_set = coaches.set_index("coach_id")["set_id"]
    with_coach = defects.dropna(subset=["coach_id"])
    check((with_coach["coach_id"].map(coach_set) == with_coach["set_id"]).all(), "a defect's coach is in its set")
    coach_level = defects["fault_type"].map(fault_types.set_index("fault_type")["coach_level"])
    check((defects["coach_id"].notna() == coach_level).all(), "coach_id filled exactly for coach-level faults")

    check((events["exam_id"].notna() != events["defect_id"].notna()).all(),
          "each event is either an exam or a repair")
    check(((events["type"] == "exam") == events["exam_id"].notna()).all(), "event type matches exam/defect")
    check(events["execution_status"].isin(EXAM_STATUSES).all(), "execution_status is valid")
    check((events["end_date"].notna() == (events["execution_status"] == "completed")).all(),
          "only completed events have an end date")
    check((events["end_date"].isna() | (events["end_date"] > events["start_date"])).all(),
          "events end after they start")
    repairs = events.dropna(subset=["defect_id"])
    check(repairs["defect_id"].is_unique, "one repair event per defect")
    raised = repairs["defect_id"].map(defects.set_index("defect_id")["raised_date"])
    check((repairs["start_date"] >= raised).all(), "repairs start after the defect is raised")
    check(((exam_schedule["task_raised_date"] <= exam_schedule["due_date"])
           & (exam_schedule["task_raised_date"] <= exam_schedule["planned_date"])).all(),
          "exam tasks are raised before due and planned dates")

    started = events[events["execution_status"] != "cancelled"]
    pairs = services[~services["cancelled"]].merge(started, on="set_id")
    end = pairs["end_date"].fillna(pd.Timestamp("2100-01-01"))
    check(not ((pairs["sched_departure"] < end) & (pairs["sched_arrival"] > pairs["start_date"])).any(),
          "no set runs a service while in maintenance")


def check_delays_complaints_cleaning(delays: pd.DataFrame, complaints: pd.DataFrame,
                                     cleaning: pd.DataFrame, services: pd.DataFrame,
                                     coaches: pd.DataFrame, defects: pd.DataFrame) -> None:
    check(not delays.duplicated(["service_id", "location"]).any(), "delay service_id + location is unique")
    ran_ids = services.loc[~services["cancelled"], "service_id"]
    check(links(delays["service_id"], ran_ids), "delays are on services that ran")
    check(links(delays["caused_by_defect_id"], defects["defect_id"]), "delay defect exists")
    check(((delays["cause_category"] == "fleet faults") == delays["caused_by_defect_id"].notna()).all(),
          "fault delays (and only those) point to a defect")

    check(complaints["complaint_id"].is_unique, "complaint_id is unique")
    check(links(complaints["service_id"], ran_ids), "complaints are on services that ran")
    check(links(complaints["coach_id"], coaches["coach_id"]), "complaint coach exists")
    check(links(complaints["caused_by_defect_id"], defects["defect_id"]), "complaint defect exists")
    coach_set = complaints["coach_id"].map(coaches.set_index("coach_id")["set_id"])
    on_service = set(zip(services["service_id"], services["set_id"]))
    check(all((s, c) in on_service for s, c in zip(complaints["service_id"], coach_set) if pd.notna(c)),
          "a complaint's coach was on that service")

    check(cleaning["inspection_id"].is_unique, "inspection_id is unique")
    check(links(cleaning["last_service_id"], services["service_id"])
          and links(cleaning["next_service_id"], services["service_id"]), "cleaning services exist")


def overdue_exams(exam_schedule: pd.DataFrame, events: pd.DataFrame, exam_types: pd.DataFrame,
                  as_of: pd.Timestamp) -> pd.DataFrame:
    """Latest exam per set and type that's past due + tolerance and not completed."""
    latest = exam_schedule.sort_values("due_date").groupby(["set_id", "exam_type"]).tail(1)
    completed = events.loc[events["execution_status"] == "completed", "exam_id"]
    tolerance = pd.to_timedelta(latest["exam_type"].map(exam_types.set_index("exam_type")["tolerance_days"]),
                                unit="D")
    return latest[~latest["exam_id"].isin(completed) & (latest["due_date"] + tolerance < as_of)]


def summarise(tables: dict[str, pd.DataFrame], exam_types: pd.DataFrame, fault_types: pd.DataFrame,
              config: dict) -> None:
    """Print a per-set overview and the soft checks: does the truth look realistic?"""
    trainsets, services, defects = tables["trainset"], tables["service"], tables["defects"]
    events, exam_schedule = tables["maintenance_event"], tables["exam_schedule"]
    delays, complaints = tables["delays"], tables["complaints"]
    as_of = pd.Timestamp(config["simulation"]["as_of"])
    weeks = (as_of - pd.Timestamp(config["simulation"]["start_date"])).days / 7 + 1 / 7

    repaired = events.loc[events["execution_status"] == "completed", "defect_id"]
    overdue = overdue_exams(exam_schedule, events, exam_types, as_of)
    complaint_set = complaints["coach_id"].map(tables["coaches"].set_index("coach_id")["set_id"])

    per_set = trainsets.set_index("set_id")[["is_spare", "reliability_factor", "start_mileage_km"]].copy()
    per_set["defects"] = defects.groupby("set_id").size()
    per_set["per_week"] = (per_set["defects"] / weeks).round(2)
    per_set["repeats"] = defects.dropna(subset=["previous_maintenance_id"]).groupby("set_id").size()
    per_set["open_defects"] = defects[~defects["defect_id"].isin(repaired)].groupby("set_id").size()
    per_set["overdue_exams"] = overdue.groupby("set_id").size()
    per_set["maint_cancels"] = (services[services["cancel_reason"] == "maintenance"]
                                .groupby("set_id")["service_id"].nunique())
    covered = services[services["set_id"] != services["planned_set_id"]]
    per_set["spare_cover"] = covered.groupby("planned_set_id").size()   # services a spare ran for it
    per_set["covered_for_others"] = covered.groupby("set_id").size()    # services it ran as a spare
    # Fault delays count against the set with the defect (not its pair partner).
    fault_delays = delays.merge(defects[["defect_id", "set_id"]],
                                left_on="caused_by_defect_id", right_on="defect_id")
    per_set["fault_delay_min"] = fault_delays.groupby("set_id")["minutes"].sum()
    per_set["complaints_named"] = complaint_set.value_counts()
    per_set = per_set.fillna(0).astype({c: int for c in per_set.columns
                                        if c not in ("is_spare", "reliability_factor", "per_week")})
    print("\nPer set (complaints_named = complaints naming a coach of the set):")
    print(per_set.sort_values("reliability_factor", ascending=False).to_string())

    ft = fault_types.set_index("fault_type")
    print("\nDefects by system:")
    print(defects["fault_type"].map(ft["system"]).value_counts().to_string())
    print("\nDefects by severity:", defects["severity_score"].value_counts().sort_index().to_dict())
    print("Maintenance events:", events.groupby(["type", "execution_status"]).size().to_dict())
    print("Cancelled services:", services.drop_duplicates("service_id")["cancel_reason"].value_counts().to_dict(),
          f"of {services['service_id'].nunique()}")
    print("Delays by cause:", delays["cause_category"].value_counts().to_dict())
    print("Complaints by topic:", complaints["topic"].value_counts().to_dict())
    print("Cleaning by type:", tables["cleaning_inspection"]["type"].value_counts().to_dict())

    print("\nDoes it look realistic?")
    n_bad = config["fleet"]["reliability"]["bad_actors"]
    bad_actors = set(per_set["reliability_factor"].nlargest(n_bad).index)
    soft_check(bad_actors == set(per_set["defects"].nlargest(n_bad).index),
               f"the {n_bad} bad actors have the most defects")
    repeat_share = per_set["repeats"].sum() / per_set["defects"].sum()
    soft_check(0.05 <= repeat_share <= 0.25, f"some repeat faults ({repeat_share:.0%} of defects)")
    soft_check(0 < len(overdue["set_id"].unique()) <= len(trainsets) // 2,
               f"some sets overdue ({overdue['set_id'].nunique()} sets, {len(overdue)} exams)")
    open_now = per_set["open_defects"].sum()
    soft_check(0 < open_now < per_set["defects"].sum() * 0.1, f"some defects still open ({open_now})")
    cancel_share = services.drop_duplicates("service_id")["cancelled"].mean()
    soft_check(cancel_share < 0.05, f"cancellations stay modest ({cancel_share:.1%} of services)")
    delayed_share = delays["service_id"].nunique() / services.loc[~services["cancelled"], "service_id"].nunique()
    soft_check(0.1 <= delayed_share <= 0.4, f"a realistic share of services delayed ({delayed_share:.0%})")
    top_system = defects["fault_type"].map(ft["system"]).value_counts().index[0]
    soft_check(top_system in {"doors", "toilets", "hvac"}, f"doors/toilets/hvac lead the fault list ({top_system})")
