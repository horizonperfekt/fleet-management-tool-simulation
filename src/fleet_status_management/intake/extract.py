"""Intake assistant: read each free-text report and turn it into structured records.

One LLM call per report classifies it (which record types it holds) and extracts
the fields of each record, following the schemas in schemas.py. Answers are cached
on disk, so a rerun costs nothing.

Run:  uv run python -m fleet_status_management.intake.extract [--limit N]
Reads data/sources/intake_reports.jsonl; writes data/intake/ (one file per record type).
"""

import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pandas as pd
import yaml
from dotenv import load_dotenv
from pydantic import ValidationError

from fleet_status_management.intake.schemas import (
    CleaningInspection, Delay, Fault, IntakeResult, MaintenanceEvent, strict_schema,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RETRIES = 4


def load_settings() -> dict:
    with open(PROJECT_ROOT / "pipeline.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def system_prompt(paths: dict) -> str:
    """Instructions plus the reference lists the assistant chooses from."""
    read = lambda key: pd.read_csv(PROJECT_ROOT / paths[key])
    fault_types = read("fault_types")
    exam_types = read("exam_types")
    stations = read("stations")
    taxonomy = "\n".join(f"{r['fault_type']}: {r['system']} - {r['description']}"
                         for r in fault_types.to_dict("records"))
    exams = "\n".join(f"{r['exam_type']}: {r['description']}" for r in exam_types.to_dict("records"))
    return f"""You file free-text reports from train staff into structured records for a fleet database.

A report can hold several records, of these types:
- fault: a defect found on a set or coach.
- maintenance_event: an exam or repair that started, finished or was cancelled.
  A report about a repair job (done, under way or cancelled) is a maintenance_event only, even
  when it describes what was wrong: that fault was already filed. Only when the writer reports
  finding a new problem (says when it was noticed) and that it was then fixed on the spot, it
  is a fault AND a completed repair.
  Example: "unit 113 C5 PA sorted, couldn't hear it before, job finished 23:31" is one
  maintenance_event (repair, completed), no fault.
- cleaning_inspection: a routine or deep clean of a set, with a score out of 10.
  A clean is never a maintenance_event. Dirt or stains noted during a clean belong to the
  cleaning_inspection, not a fault.
- delay: a train service delayed at a station.
  If the report also says which fault on which set caused it, that is a delay AND a fault.
  location = the station where the train was late, e.g. 'arrived Westbrook 16 late' -> Westbrook.

Rules:
- Only record what the report says. Never invent sets, coaches, trains, times or scores.
- Identifiers: a set (unit) is a 3-digit number, written e.g. 'Set 106', 'unit 106', 'train 106',
  'TS-106' or just '106'. A train service is 'T' + 3 digits, e.g. 'T082'. Coaches are
  e.g. 'coach 7', 'car 7', 'C7', 'the cafe'. Copy them exactly as written; null if not stated.
- Stations: always the exact name from the station list (correct misspellings).
- Times: the report's send time is given. Turn 'today', 'last night', 'at 0837' etc. into
  'YYYY-MM-DD HH:MM' using it.
- fault_type: pick the one code that matches the problem. If it could be two codes equally,
  use both.
- unclear: true if a record can't be filed without asking the writer, e.g. a fault, exam,
  repair or cleaning without the set, or a delay without the train. Then ask one short
  clarifying question. Still return the records with what is known.

Fault types (code: system - description):
{taxonomy}

Exam types:
{exams}

Stations: {", ".join(stations["location"])}
"""


def reference_values(paths: dict) -> dict[str, list[str]]:
    """Allowed values for the fields that must come from a reference list."""
    stations = pd.read_csv(PROJECT_ROOT / paths["stations"])["location"].tolist()
    fault_types = pd.read_csv(PROJECT_ROOT / paths["fault_types"])["fault_type"].tolist()
    return {"fault_type": fault_types, "origin": stations, "destination": stations, "location": stations}


def restrict_values(schema: dict, valid: dict[str, list[str]]) -> None:
    """Write the allowed values into the JSON schema, so the model can only pick from them."""
    for record in schema["properties"].values():
        fields = record.get("items", {}).get("properties", {})
        for name, allowed in valid.items():
            if name in fields:
                fields[name] = {"anyOf": [{"type": "string", "enum": allowed}, {"type": "null"}],
                                "description": fields[name].get("description", "")}


def check_values(result: IntakeResult, valid: dict[str, list[str]]) -> None:
    """The schema asks for listed values; this checks the answer really used them."""
    for field in ("faults", "maintenance_events", "delays", "cleaning_inspections"):
        for record in getattr(result, field):
            for name, allowed in valid.items():
                value = getattr(record, name, None)
                if value is not None and value not in allowed:
                    raise ValueError(f"{name} {value!r} is not in the list")


def user_prompt(report: dict) -> str:
    sent = pd.Timestamp(report["submitted_at"])
    return (f"Sent at: {sent:%Y-%m-%d %H:%M} ({sent:%A})\n"
            f"Writer's role: {report['reporter_role']}\n\n"
            f"Report:\n{report['text']}")


class Extractor:
    def __init__(self, settings: dict):
        self.cfg = settings["llm"]
        self.system = system_prompt(settings["paths"])
        self.valid = reference_values(settings["paths"])
        self.schema = strict_schema(IntakeResult)
        restrict_values(self.schema, self.valid)
        self.cache_dir = PROJECT_ROOT / settings["paths"]["cache_dir"]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        load_dotenv(PROJECT_ROOT / ".env")
        self.api_key = os.environ.get(self.cfg["api_key_env"])
        if not self.api_key:
            raise SystemExit(f"Set {self.cfg['api_key_env']} in .env")

    def cache_path(self, prompt: str) -> Path:
        key = json.dumps([self.cfg["model"], self.cfg["temperature"], self.cfg["reasoning_effort"],
                          self.system, self.schema, prompt], sort_keys=True)
        return self.cache_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.json"

    def extract(self, client: httpx.Client, report: dict) -> dict:
        """One report -> {'report_id', 'result' (IntakeResult as dict) or 'error'}."""
        prompt = user_prompt(report)
        path = self.cache_path(prompt)
        if path.exists():
            return {"report_id": report["report_id"], **json.loads(path.read_text(encoding="utf-8"))["answer"]}
        body = {
            "model": self.cfg["model"],
            "messages": [{"role": "system", "content": self.system},
                         {"role": "user", "content": prompt}],
            "temperature": self.cfg["temperature"],
            "max_tokens": self.cfg["max_tokens"],
            "reasoning": {"effort": self.cfg["reasoning_effort"]},
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "intake_result", "strict": True, "schema": self.schema}},
            "provider": {"require_parameters": True},   # only providers that enforce the schema
        }
        error = None
        for attempt in range(RETRIES):
            try:
                response = client.post("/chat/completions", json=body)
                if response.status_code == 429 or response.status_code >= 500:
                    raise httpx.HTTPStatusError("retryable", request=response.request, response=response)
                if response.status_code >= 400:   # a bad request won't get better by retrying
                    return {"report_id": report["report_id"], "error": f"{response.status_code}: {response.text[:300]}"}
                content = response.json()["choices"][0]["message"]["content"] or ""
                result = IntakeResult.model_validate_json(content)   # wrong shape -> ValidationError -> retry
                check_values(result, self.valid)                      # code not in a list -> ValueError -> retry
                answer = {"result": result.model_dump()}
                path.write_text(json.dumps({"prompt": prompt, "answer": answer}, ensure_ascii=False), encoding="utf-8")
                return {"report_id": report["report_id"], **answer}
            except (httpx.HTTPError, ValidationError, ValueError, KeyError) as e:
                error = f"{type(e).__name__}: {str(e)[:300]}"
                time.sleep(2 ** attempt)
        return {"report_id": report["report_id"], "error": error}   # not cached: retried on the next run

    def extract_all(self, reports: list[dict]) -> list[dict]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(base_url=self.cfg["base_url"], headers=headers, timeout=120) as client:
            with ThreadPoolExecutor(self.cfg["parallel_requests"]) as pool:
                answers = []
                for answer in pool.map(lambda r: self.extract(client, r), reports):
                    answers.append(answer)
                    if len(answers) % 100 == 0 or len(answers) == len(reports):
                        print(f"  extracted {len(answers)}/{len(reports)}")
                return answers


def write_outputs(answers: list[dict], out_dir: Path) -> None:
    """One CSV per record type (one row per record, with its report_id) plus a per-report summary."""
    out_dir.mkdir(parents=True, exist_ok=True)
    record_classes = {"faults": Fault, "maintenance_events": MaintenanceEvent,
                      "delays": Delay, "cleaning_inspections": CleaningInspection}
    rows: dict[str, list[dict]] = {field: [] for field in record_classes}
    summary = []
    for a in answers:
        if "error" in a:
            summary.append({"report_id": a["report_id"], "record_types": "", "unclear": None,
                            "clarifying_question": None, "error": a["error"]})
            continue
        result = IntakeResult.model_validate(a["result"])
        for field in rows:
            for n, record in enumerate(getattr(result, field), start=1):
                rows[field].append({"report_id": a["report_id"], "record_no": n, **record.model_dump()})
        summary.append({"report_id": a["report_id"], "record_types": "|".join(result.record_types()),
                        "unclear": result.unclear, "clarifying_question": result.clarifying_question,
                        "error": None})
    for field, records in rows.items():
        columns = ["report_id", "record_no", *record_classes[field].model_fields]
        pd.DataFrame(records, columns=columns).to_csv(out_dir / f"{field}.csv", index=False)
        print(f"{field}: {len(records)} records")
    pd.DataFrame(summary).to_csv(out_dir / "reports.csv", index=False)
    print(f"reports: {len(summary)} ({sum(s['error'] is not None for s in summary)} failed, "
          f"{sum(bool(s['unclear']) for s in summary)} unclear)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Intake assistant: free-text reports -> structured records.")
    parser.add_argument("--limit", type=int, help="only the first N reports (to try the prompt)")
    args = parser.parse_args()

    settings = load_settings()
    path = PROJECT_ROOT / settings["paths"]["sources_dir"] / "intake_reports.jsonl"
    reports = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if args.limit:
        reports = reports[:args.limit]
    answers = Extractor(settings).extract_all(reports)
    write_outputs(answers, PROJECT_ROOT / settings["paths"]["output_dir"])


if __name__ == "__main__":
    main()
