-- Report-only journeys. These records are private and excluded from candidate search.
CREATE TABLE IF NOT EXISTS missing_child_reports (
    case_reference TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL UNIQUE,
    payload JSONB NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status TEXT NOT NULL DEFAULT 'recorded'
);

CREATE INDEX IF NOT EXISTS idx_missing_child_reports_submitted_at
    ON missing_child_reports (submitted_at DESC);

CREATE TABLE IF NOT EXISTS advance_child_registrations (
    case_reference TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL UNIQUE,
    payload JSONB NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status TEXT NOT NULL DEFAULT 'registered_safe'
);

CREATE INDEX IF NOT EXISTS idx_advance_child_registrations_submitted_at
    ON advance_child_registrations (submitted_at DESC);
