"""Deterministic triage evidence, never an identity or probability estimate."""

from __future__ import annotations

import re
from datetime import datetime


_COMMON = {"the", "a", "an", "and", "in", "at", "near", "child", "shirt", "road", "street", "area"}


def _tokens(value: str | list[str] | None) -> set[str]:
    if isinstance(value, list):
        value = " ".join(value)
    return {part for part in re.findall(r"[a-z0-9]+", (value or "").lower())
            if len(part) > 2 and part not in _COMMON}


def _age_range(value: object) -> tuple[int, int] | None:
    if not isinstance(value, dict):
        return None
    exact = value.get("exact")
    low = exact if exact is not None else value.get("min")
    high = exact if exact is not None else value.get("max")
    if isinstance(low, int) and isinstance(high, int) and 0 <= low <= high <= 18:
        return low, high
    return None


def _time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except ValueError:
        return None


def score_evidence(missing: dict, found: dict, *, face_cosine: float | None = None) -> dict:
    """Return measured support and conflicts. Missing values never count as a mismatch."""
    items: list[dict] = []

    def add(name: str, result: str, weight: int) -> None:
        items.append({"signal": name, "result": result, "weight": weight})

    age = missing.get("age")
    found_age = _age_range(found.get("approx_age"))
    if isinstance(age, int) and 0 <= age <= 18 and found_age:
        distance = max(found_age[0] - age, age - found_age[1], 0)
        add("age", "supports" if distance <= 1 else "conflicts" if distance >= 4 else "uncertain",
            2 if distance <= 1 else -2 if distance >= 4 else 0)
    else:
        add("age", "unavailable", 0)

    for signal, missing_key, found_key, weight in (
        ("clothing", "clothing", "clothing", 1),
        ("identifying_features", "identifying_features", "identifying_features", 2),
        ("location", "last_seen_location", "found_location", 1),
    ):
        left, right = _tokens(missing.get(missing_key)), _tokens(found.get(found_key))
        add(signal, "supports" if left & right else "uncertain" if left and right else "unavailable",
            weight if left & right else 0)

    last_seen, found_at = _time(missing.get("last_seen_at")), _time(found.get("found_at"))
    if last_seen and found_at:
        hours = (found_at - last_seen).total_seconds() / 3600
        add("time", "conflicts" if hours < -1 else "supports" if 0 <= hours <= 24 else "uncertain",
            -2 if hours < -1 else 1 if 0 <= hours <= 24 else 0)
    else:
        add("time", "unavailable", 0)

    if face_cosine is None:
        add("face", "unavailable", 0)
    elif -1 <= face_cosine <= 1:
        # No child-specific calibration exists. Expose a raw model signal only.
        add("face", "uncalibrated", 0)
    else:
        raise ValueError("Invalid face cosine similarity")

    return {
        "evidence_version": "triage-v1",
        "support_points": sum(max(item["weight"], 0) for item in items),
        "conflict_points": sum(-min(item["weight"], 0) for item in items),
        "signals": items,
        "face_cosine": round(face_cosine, 6) if face_cosine is not None else None,
        "decision": "human_review_required",
        "calibrated_probability": None,
    }
