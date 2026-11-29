"""Load Flagsmith environment documents and turn them into evaluation contexts.

Input is the JSON produced by `flagsmith environment document` (the local-evaluation
environment document). Mapping to an evaluation context uses the official Flagsmith
Python SDK mapper, so we do not re-implement Flagsmith's data model.

Fail closed: anything we cannot evaluate faithfully raises Unsupported.
"""
from __future__ import annotations

import json
from typing import Any

from flagsmith.mappers import map_environment_document_to_context


class Unsupported(Exception):
    """The input uses something this tool does not model. We refuse instead of guessing."""


REQUIRED_TOP = ("api_key", "name", "feature_states", "project")


def load_document(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise Unsupported(f"{path}: cannot read JSON ({exc})") from exc
    return validate_document(doc, path)


def validate_document(doc: Any, label: str = "document") -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise Unsupported(f"{label}: expected a JSON object")
    missing = [k for k in REQUIRED_TOP if k not in doc]
    if missing:
        raise Unsupported(f"{label}: missing keys {missing}; is this `flagsmith environment document` output?")
    if doc.get("identity_overrides"):
        raise Unsupported(
            f"{label}: identity overrides are present. This version does not model them, "
            "so results would be unreliable."
        )
    if "segments" not in doc.get("project", {}):
        raise Unsupported(f"{label}: project.segments missing")
    for fs in _all_feature_states(doc):
        for key in ("enabled", "feature", "feature_state_value"):
            if key not in fs:
                raise Unsupported(f"{label}: a feature state is missing '{key}'")
        if not (fs.get("django_id") or fs.get("featurestate_uuid")):
            raise Unsupported(
                f"{label}: feature '{fs['feature'].get('name')}' has neither django_id nor featurestate_uuid; "
                "the bucketing seed is unknown"
            )
    _reject_flag_dependencies(doc, label)
    return doc


def _all_feature_states(doc: dict[str, Any]):
    yield from doc["feature_states"]
    for seg in doc["project"]["segments"]:
        yield from seg.get("feature_states") or []


def _walk_rules(rules):
    for rule in rules:
        for cond in rule.get("conditions", []) or []:
            yield cond
        yield from _walk_rules(rule.get("rules", []) or [])


def _reject_flag_dependencies(doc: dict[str, Any], label: str) -> None:
    for seg in doc["project"]["segments"]:
        for cond in _walk_rules(seg.get("rules", [])):
            prop = cond.get("property_") or cond.get("property") or ""
            if prop.startswith("$.flags"):
                raise Unsupported(
                    f"{label}: segment '{seg['name']}' depends on another flag's value; not modelled"
                )


def to_context(doc: dict[str, Any]) -> dict[str, Any]:
    return map_environment_document_to_context(doc)  # official SDK mapping
