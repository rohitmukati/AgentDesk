"""Load the evaluation dataset from JSONL and (optionally) sync it to LangSmith."""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, NamedTuple

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_DATA_FILE = DATA_DIR / "research_agent_v1.jsonl"
DEFAULT_DATASET_NAME = "research-agent-eval-v1"
_NAMESPACE = uuid.UUID("6f1d8e0a-3c52-4c0e-9d6a-5b7a1c2e4f10")

REQUIRED_REFERENCE_KEYS = {"expected_route"}
VALID_ROUTES = {"chat", "research", "any"}


def example_id(key: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, key)


def load_examples(path: Path | str = DEFAULT_DATA_FILE) -> list[dict[str, Any]]:
    """Read and validate the JSONL dataset. Raises ValueError with the offending line on bad data."""
    examples: list[dict[str, Any]] = []
    seen: set[str] = set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number}: invalid JSON ({exc})") from exc
        problems = []
        for field in ("key", "category", "inputs", "reference"):
            if field not in row:
                problems.append(f"missing '{field}'")
        if not problems:
            if not str(row["inputs"].get("query", "")).strip():
                problems.append("inputs.query is empty")
            if not REQUIRED_REFERENCE_KEYS <= set(row["reference"]):
                problems.append("reference.expected_route is required")
            elif row["reference"]["expected_route"] not in VALID_ROUTES:
                problems.append(f"expected_route must be one of {sorted(VALID_ROUTES)}")
            for field in ("ground_truth", "wrong_answers"):
                value = row["reference"].get(field)
                if value is not None and (not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value)):
                    problems.append(f"reference.{field} must be a non-empty list of non-empty strings")
            if row["key"] in seen:
                problems.append(f"duplicate key '{row['key']}'")
        if problems:
            raise ValueError(f"{path}:{number}: " + "; ".join(problems))
        seen.add(row["key"])
        if row["reference"]["expected_route"] == "research":
            # There is no router any more: research runs when the Deep Research switch is on (or the model delegates).
            # An example that expects research is therefore run with the switch on.
            row["inputs"].setdefault("research_mode", "deep")
        examples.append(row)
    if not examples:
        raise ValueError(f"{path}: no examples found")
    return examples


def select(examples: list[dict[str, Any]], categories: list[str] | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    chosen = [e for e in examples if not categories or e["category"] in categories]
    return chosen[:limit] if limit else chosen


def to_langsmith_examples(examples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": example_id(e["key"]),
            "inputs": e["inputs"],
            "outputs": e["reference"],
            "metadata": {"key": e["key"], "category": e["category"]},
            "split": e["category"],
        }
        for e in examples
    ]


class SyncReport(NamedTuple):
    created: int
    updated: int
    unchanged: int

    @property
    def total(self) -> int:
        return self.created + self.updated + self.unchanged

    def __str__(self) -> str:
        return f"{self.created} created, {self.updated} updated, {self.unchanged} unchanged"


def _differs(existing: Any, wanted: dict[str, Any]) -> bool:
    """True if the stored example no longer matches the file (inputs, reference outputs or our metadata keys)."""
    stored_meta = getattr(existing, "metadata", None) or {}
    return (
        (getattr(existing, "inputs", None) or {}) != wanted["inputs"]
        or (getattr(existing, "outputs", None) or {}) != wanted["outputs"]
        or any(stored_meta.get(key) != value for key, value in wanted["metadata"].items())
        or _split_changed(stored_meta, wanted.get("split"))
    )


def _split_changed(stored_meta: dict[str, Any], wanted_split: Any) -> bool:
    """LangSmith keeps an example's splits in ``metadata["dataset_split"]`` (a list)."""
    if "dataset_split" not in stored_meta or wanted_split is None:
        return False
    stored = stored_meta["dataset_split"]
    stored = [stored] if isinstance(stored, str) else list(stored or [])
    wanted = [wanted_split] if isinstance(wanted_split, str) else list(wanted_split)
    return sorted(stored) != sorted(wanted)


def sync_dataset(client: Any, name: str, examples: list[dict[str, Any]]) -> SyncReport:
    """Make the LangSmith dataset match the JSONL file."""
    if not client.has_dataset(dataset_name=name):
        client.create_dataset(
            name,
            description="Research agent regression set: routing, grounded research, comparisons, follow-ups, robustness.",
        )
    payload = to_langsmith_examples(examples)
    stored = {str(e.id): e for e in client.list_examples(dataset_name=name, example_ids=[p["id"] for p in payload])}

    to_create = [p for p in payload if str(p["id"]) not in stored]
    to_update = [p for p in payload if str(p["id"]) in stored and _differs(stored[str(p["id"])], p)]
    if to_create:
        client.create_examples(dataset_name=name, examples=to_create)
    if to_update:
        client.update_examples(dataset_name=name, updates=to_update)
    return SyncReport(len(to_create), len(to_update), len(payload) - len(to_create) - len(to_update))
