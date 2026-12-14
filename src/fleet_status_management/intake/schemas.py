"""What the intake assistant returns for one report: zero or more records of each type.

Each record type is one Pydantic class. The same classes are (1) turned into the JSON
schema the LLM must follow and (2) used to check its answer: a missing field or a
wrong value fails validation and the call is retried.

Sets, coaches and trains are kept as written ("Set 106", "coach 7", "the cafe");
turning them into warehouse ids is a rule-based step in dbt, like for the exports.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")   # no fields beyond the ones listed


class Fault(Record):
    set_ref: str | None = Field(description="The set/unit exactly as written, e.g. 'Set 106', 'unit 106'. null if not stated.")
    coach_ref: str | None = Field(description="The coach exactly as written, e.g. 'coach 7', 'C7', 'the cafe'. null if not stated.")
    fault_type: str | None = Field(description="One fault_type code from the taxonomy, or null if the problem fits none or several equally.")
    problem: str = Field(description="The problem in a few words.")
    noticed_at: str | None = Field(description="When the problem was noticed, 'YYYY-MM-DD HH:MM'. null if not stated.")


class MaintenanceEvent(Record):
    set_ref: str | None = Field(description="The set/unit exactly as written. null if not stated.")
    job: Literal["exam", "repair"]
    exam_type: Literal["E1", "E2", "E3"] | None = Field(description="For exams: the exam type. null for repairs or if not stated.")
    fault_type: str | None = Field(description="For repairs: the fault_type code of what was repaired. null for exams.")
    coach_ref: str | None = Field(description="For repairs: the coach exactly as written. null if not stated.")
    status: Literal["completed", "in_progress", "cancelled"]
    at: str | None = Field(description="Finish time if completed, start time if in progress, planned start if cancelled; 'YYYY-MM-DD HH:MM'.")


# NOT USED downstream (intake delays are out of scope for v1): still extracted and scored in step 10,
# but the mart takes delays from the delay log. Kept so the assistant still recognises delay reports.
# (A comment, not a docstring: a docstring would change the schema and the cache key.)
class Delay(Record):
    train_ref: str | None = Field(description="Train number exactly as written, e.g. 'T012'. null if not stated.")
    service_date: str | None = Field(description="Date of the train's journey, 'YYYY-MM-DD'.")
    departure_time: str | None = Field(description="Scheduled departure time of the train, 'HH:MM'. null if not stated.")
    origin: str | None = Field(description="Station the train started from (a station name from the list). null if not stated.")
    destination: str | None = Field(description="Station the train was going to (a station name from the list). null if not stated.")
    location: str | None = Field(description="Station where the delay happened (a station name from the list).")
    minutes: int | None = Field(description="Minutes of delay.")
    cause_category: Literal["fleet faults", "operations", "infrastructure", "external"] | None


class CleaningInspection(Record):
    set_ref: str | None = Field(description="The set/unit exactly as written. null if not stated.")
    clean_type: Literal["routine", "deep"] | None
    status: Literal["completed", "in_progress"]
    at: str | None = Field(description="Finish time if completed, start time if in progress; 'YYYY-MM-DD HH:MM'.")
    score: int | None = Field(description="Cleanliness score out of 10. null if not stated.")


class IntakeResult(Record):
    faults: list[Fault]
    maintenance_events: list[MaintenanceEvent]
    delays: list[Delay]
    cleaning_inspections: list[CleaningInspection]
    unclear: bool = Field(description="true if a record can't be filed without asking: e.g. the set (or train, for a delay) isn't stated.")
    clarifying_question: str | None = Field(description="If unclear: one short question to the writer. Otherwise null.")

    def record_types(self) -> list[str]:
        names = {"faults": "fault", "maintenance_events": "maintenance_event",
                 "delays": "delay", "cleaning_inspections": "cleaning_inspection"}
        return [name for field, name in names.items() if getattr(self, field)]


def strict_schema(model: type[BaseModel]) -> dict:
    """The model's JSON schema with every $ref written out in place (some providers don't follow $refs)."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def inline(node: object) -> object:
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(defs[node["$ref"].split("/")[-1]])
            return {k: inline(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [inline(v) for v in node]
        return node

    result = inline(schema)
    assert isinstance(result, dict)
    return result
