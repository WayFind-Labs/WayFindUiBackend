-- Triage evidence contains no reporter contact or child image/vector.
CREATE TABLE IF NOT EXISTS private_match_evaluations (
    missing_reference TEXT NOT NULL REFERENCES missing_child_reports(case_reference) ON DELETE CASCADE,
    found_reference TEXT NOT NULL REFERENCES found_child_reports(case_reference) ON DELETE CASCADE,
    evidence_version TEXT NOT NULL,
    evidence JSONB NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'dismissed', 'verified')),
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (missing_reference, found_reference, evidence_version)
);

CREATE INDEX IF NOT EXISTS idx_private_match_evaluations_pending
    ON private_match_evaluations(evaluated_at DESC)
    WHERE review_status='pending';
