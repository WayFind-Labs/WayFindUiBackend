from services.matching_evidence import score_evidence


def test_missing_values_never_create_confidence_or_conflict():
    result = score_evidence({}, {})
    assert result["support_points"] == result["conflict_points"] == 0
    assert all(signal["result"] == "unavailable" for signal in result["signals"])
    assert result["calibrated_probability"] is None


def test_supported_and_conflicting_signals_remain_separate():
    result = score_evidence(
        {"age": 8, "clothing": "Blue jeans", "last_seen_location": "Bahria University",
         "last_seen_at": "2026-12-04T09:00:00+05:00"},
        {"approx_age": {"exact": 8}, "clothing": ["blue jeans"],
         "found_location": "Bahria University", "found_at": "2026-12-04T10:00:00+05:00"},
    )
    assert result["support_points"] == 5
    assert result["conflict_points"] == 0
    assert result["decision"] == "human_review_required"
    conflict = score_evidence({"age": 3, "last_seen_at": "2026-12-04T12:00:00+05:00"},
                              {"approx_age": {"exact": 11}, "found_at": "2026-12-04T09:00:00+05:00"})
    assert conflict["conflict_points"] == 4
    assert conflict["support_points"] == 0


def test_overlap_of_generic_words_does_not_support_candidate():
    result = score_evidence({"clothing": "a shirt", "last_seen_location": "near the road"},
                            {"clothing": ["shirt"], "found_location": "road"})
    assert result["support_points"] == 0


def test_face_similarity_is_uncalibrated_and_never_identity_decision():
    result = score_evidence({}, {}, face_cosine=0.93)
    assert result["face_cosine"] == 0.93
    assert result["support_points"] == 0
    assert result["calibrated_probability"] is None
