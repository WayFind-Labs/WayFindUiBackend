-- Non-identifying status history for the three durable report types.
CREATE TABLE IF NOT EXISTS case_status_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_kind TEXT NOT NULL CHECK (case_kind IN ('found', 'missing', 'registration')),
    case_reference TEXT NOT NULL,
    status TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_case_status_events_case
    ON case_status_events(case_kind, case_reference, event_id);

CREATE OR REPLACE FUNCTION record_wayfind_case_status() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        INSERT INTO case_status_events(case_kind, case_reference, status)
        VALUES (TG_ARGV[0], OLD.case_reference, 'removed');
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM NEW.status THEN
        INSERT INTO case_status_events(case_kind, case_reference, status)
        VALUES (TG_ARGV[0], NEW.case_reference, NEW.status);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS found_case_status_audit ON found_child_reports;
CREATE TRIGGER found_case_status_audit
    AFTER INSERT OR UPDATE OF status OR DELETE ON found_child_reports
    FOR EACH ROW EXECUTE FUNCTION record_wayfind_case_status('found');

DROP TRIGGER IF EXISTS missing_case_status_audit ON missing_child_reports;
CREATE TRIGGER missing_case_status_audit
    AFTER INSERT OR UPDATE OF status OR DELETE ON missing_child_reports
    FOR EACH ROW EXECUTE FUNCTION record_wayfind_case_status('missing');

DROP TRIGGER IF EXISTS registration_case_status_audit ON advance_child_registrations;
CREATE TRIGGER registration_case_status_audit
    AFTER INSERT OR UPDATE OF status OR DELETE ON advance_child_registrations
    FOR EACH ROW EXECUTE FUNCTION record_wayfind_case_status('registration');

-- Existing rows get a current-state baseline without inventing past events.
INSERT INTO case_status_events(case_kind, case_reference, status)
SELECT 'found', r.case_reference, r.status FROM found_child_reports r
WHERE NOT EXISTS (SELECT 1 FROM case_status_events e
                  WHERE e.case_kind='found' AND e.case_reference=r.case_reference);
INSERT INTO case_status_events(case_kind, case_reference, status)
SELECT 'missing', r.case_reference, r.status FROM missing_child_reports r
WHERE NOT EXISTS (SELECT 1 FROM case_status_events e
                  WHERE e.case_kind='missing' AND e.case_reference=r.case_reference);
INSERT INTO case_status_events(case_kind, case_reference, status)
SELECT 'registration', r.case_reference, r.status FROM advance_child_registrations r
WHERE NOT EXISTS (SELECT 1 FROM case_status_events e
                  WHERE e.case_kind='registration' AND e.case_reference=r.case_reference);
