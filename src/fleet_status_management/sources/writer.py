"""Turn a report's facts into free text: an LLM via OpenRouter, or a plain template.

Every LLM answer is cached on disk by a hash of the model and prompt, so a
rerun with the same settings costs nothing and gives the same text.
"""

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from dotenv import load_dotenv

from fleet_status_management.sources.common import PROJECT_ROOT

SYSTEM_PROMPT = ("You write realistic, synthetic messages for a training dataset about a passenger "
                 "train fleet. Output only the message itself: no preamble, no quotes, no sign-off "
                 "unless it fits the writer.")
RETRIES = 4
# The writer sometimes copies the send time we give it as context: "Sent at 09:32 on 03 Sep 2026."
SENT_AT_LINE = re.compile(r"^\s*sent at \d{1,2}:\d{2}(?:,| on) \d{1,2} \w+ \d{4}[.:]?\s*"
                          r"|\s*sent at \d{1,2}:\d{2}(?:,| on) \d{1,2} \w+ \d{4}\.?\s*$", re.IGNORECASE)


def build_prompt(role_description: str, facts: list[str], is_complaint: bool, sent_at) -> str:
    what = ("Write a complaint from " if is_complaint
            else "Write the message this person types into the fleet reporting tool. The writer is ")
    rules = [
        "Include every fact, but describe problems in your own words (don't copy the wording).",
        "Refer to trains and coaches exactly as written in the facts.",
        "Don't add other faults, train numbers, IDs or times.",
        "Write times the way this person naturally would: the message is timestamped, so the date "
        "can be left out or said as 'today', 'yesterday', 'last night'.",
        "1 to 4 sentences." if not is_complaint else "2 to 6 sentences.",
    ]
    return (what + role_description + f"\nThe message is sent at {sent_at:%H:%M on %d %b %Y}."
            + "\n\nFacts:\n" + "\n".join(f"- {f}" for f in facts)
            + "\n\nRules:\n" + "\n".join(f"- {r}" for r in rules))


def clean(text: str) -> str:
    return SENT_AT_LINE.sub("", text)


def template_text(facts: list[str]) -> str:
    """Offline stand-in: the facts joined up, labels removed."""
    return ". ".join(f.split(": ", 1)[-1] for f in facts if not f.startswith(("You may", "Mood"))) + "."


class Writer:
    def __init__(self, settings: dict):
        self.cfg = settings["llm"]
        self.cache_dir = PROJECT_ROOT / settings["paths"]["llm_cache_dir"]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.api_key = None
        if self.cfg["enabled"]:
            load_dotenv(PROJECT_ROOT / ".env")
            self.api_key = os.environ.get(self.cfg["api_key_env"])
            if not self.api_key:
                raise SystemExit(f"Set {self.cfg['api_key_env']} in .env, or llm.enabled: false in sources.yaml")

    def cache_path(self, prompt: str) -> Path:
        settings = f"{self.cfg['model']}|{self.cfg['temperature']}|{self.cfg['reasoning']}"
        digest = hashlib.sha256(f"{settings}\n{SYSTEM_PROMPT}\n{prompt}".encode()).hexdigest()
        return self.cache_dir / f"{digest[:32]}.json"

    def call_llm(self, client: httpx.Client, prompt: str) -> str:
        path = self.cache_path(prompt)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["text"]
        body = {
            "model": self.cfg["model"],
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": prompt}],
            "temperature": self.cfg["temperature"],
            "max_tokens": self.cfg["max_tokens"],
            "reasoning": {"enabled": self.cfg["reasoning"]},
        }
        for attempt in range(RETRIES):
            try:
                response = client.post("/chat/completions", json=body)
                if response.status_code == 429 or response.status_code >= 500:
                    raise httpx.HTTPStatusError("retryable", request=response.request, response=response)
                response.raise_for_status()
                text = (response.json()["choices"][0]["message"]["content"] or "").strip().strip('"')
                if not text:
                    raise ValueError("empty answer")
                path.write_text(json.dumps({"prompt": prompt, "text": text}, ensure_ascii=False), encoding="utf-8")
                return text
            except (httpx.HTTPError, ValueError, KeyError):
                if attempt == RETRIES - 1:
                    raise
                time.sleep(2 ** attempt)
        raise RuntimeError("unreachable: the last attempt either returns or raises")

    def write_all(self, prompts: list[str], facts: list[list[str]]) -> list[str]:
        if not self.cfg["enabled"]:
            return [template_text(f) for f in facts]
        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(base_url=self.cfg["base_url"], headers=headers, timeout=120) as client:
            with ThreadPoolExecutor(self.cfg["parallel_requests"]) as pool:
                done = 0
                texts = []
                for text in pool.map(lambda p: self.call_llm(client, p), prompts):
                    texts.append(clean(text))
                    done += 1
                    if done % 100 == 0 or done == len(prompts):
                        print(f"  written {done}/{len(prompts)}")
                return texts
