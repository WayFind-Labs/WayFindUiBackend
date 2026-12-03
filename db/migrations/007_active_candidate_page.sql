-- Stable keyset pages over active found-child reports. Closed reports are excluded.
CREATE INDEX IF NOT EXISTS idx_found_reports_active_candidate_page
    ON found_child_reports (submitted_at DESC, case_reference DESC)
    WHERE status='recorded';
