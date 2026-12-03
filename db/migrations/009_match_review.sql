-- A potential match is a human triage decision, never verified identity.
ALTER TABLE private_match_evaluations
    DROP CONSTRAINT IF EXISTS private_match_evaluations_review_status_check;
ALTER TABLE private_match_evaluations
    ADD CONSTRAINT private_match_evaluations_review_status_check
    CHECK (review_status IN ('pending', 'dismissed', 'potential'));

CREATE TABLE IF NOT EXISTS private_match_review_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    missing_reference TEXT NOT NULL,
    found_reference TEXT NOT NULL,
    evidence_version TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('dismissed', 'potential')),
    reviewer_role TEXT NOT NULL DEFAULT 'admin' CHECK (reviewer_role = 'admin'),
    decided_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (missing_reference, found_reference, evidence_version)
        REFERENCES private_match_evaluations(missing_reference, found_reference, evidence_version)
        ON DELETE CASCADE
);
