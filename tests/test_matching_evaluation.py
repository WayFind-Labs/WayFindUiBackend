import pytest

from services.matching_evaluation import evaluate_groups


def test_recall_metric_detects_lost_candidate_under_missing_data():
    groups = [{
        "missing_child": {"age": 8, "clothing": "blue jeans"},
        "found_candidates": [
            {"case_reference": "FOUND-A", "child": {"approx_age": {"exact": 8},
                                                    "clothing": ["blue jeans"]}},
            {"case_reference": "FOUND-B", "child": {"approx_age": {"exact": 8}}},
        ],
        "relevant_found_references": ["FOUND-B"],
    }]
    result = evaluate_groups(groups, k=1)
    assert result["recall_at_k"] == 0
    assert result["mean_reciprocal_rank"] == 0.5
    assert result["dataset_claim"]


def test_evaluation_requires_reviewed_pair_within_pool():
    with pytest.raises(ValueError):
        evaluate_groups([{"missing_child": {}, "found_candidates": [],
                          "relevant_found_references": ["FOUND-X"]}])
    assert evaluate_groups([])["recall_at_k"] is None
