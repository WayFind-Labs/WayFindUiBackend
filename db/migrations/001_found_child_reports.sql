-- MVP found-child intake; run once before enabling submissions.
CREATE TABLE IF NOT EXISTS found_child_reports (
    case_reference TEXT PRIMARY KEY,
    submission_id TEXT UNIQUE,
    payload JSONB NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'recorded'
);

CREATE INDEX IF NOT EXISTS idx_found_child_reports_submitted_at
    ON found_child_reports (submitted_at DESC);

CREATE TABLE IF NOT EXISTS found_report_closures (
    case_reference TEXT PRIMARY KEY,
    outcome TEXT NOT NULL CHECK (outcome IN ('relocated', 'reunited')),
    closed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
