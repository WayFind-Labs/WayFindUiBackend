-- Preserve only a non-identifying reference and outcome after case removal.
CREATE TABLE IF NOT EXISTS report_only_closures (
    case_kind TEXT NOT NULL CHECK (case_kind IN ('missing', 'registration')),
    case_reference TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('reunited', 'closed', 'withdrawn')),
    closed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (case_kind, case_reference)
);
