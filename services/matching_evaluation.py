"""Offline retrieval metrics for reviewed, consented case-pair fixtures."""

from __future__ import annotations

from services.matching_evidence import score_evidence


def evaluate_groups(groups: list[dict], *, k: int = 5) -> dict:
    if k < 1:
        raise ValueError("k must be positive")
    reciprocal_ranks = []
    recall_sum = 0.0
    total_candidates = 0
    for group in groups:
        missing = group["missing_child"]
        candidates = group["found_candidates"]
        relevant = set(group["relevant_found_references"])
        references = [candidate["case_reference"] for candidate in candidates]
        if not relevant or len(set(references)) != len(references):
            raise ValueError("Each group needs a relevant reference and unique candidates")
        if not relevant.issubset(references):
            raise ValueError("Relevant references must be in the candidate pool")
        scored = [(candidate,
                   score_evidence(missing, candidate["child"])) for candidate in candidates]
        ranked = [candidate for candidate, _ in sorted(scored, key=lambda item: (
            -(item[1]["support_points"] - item[1]["conflict_points"]),
            item[0]["case_reference"],
        ))]
        positions = [index + 1 for index, candidate in enumerate(ranked)
                     if candidate["case_reference"] in relevant]
        first = min(positions)
        recall_sum += sum(position <= k for position in positions) / len(relevant)
        reciprocal_ranks.append(1 / first)
        total_candidates += len(candidates)
    count = len(groups)
    return {
        "groups": count,
        "candidate_rows": total_candidates,
        "recall_at_k": recall_sum / count if count else None,
        "mean_reciprocal_rank": sum(reciprocal_ranks) / count if count else None,
        "k": k,
        "evidence_version": "triage-v1",
        "dataset_claim": "Only as valid as the reviewed labels and candidate pool",
    }
