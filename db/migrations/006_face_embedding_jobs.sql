-- Durable, retryable work that never contains image bytes or vectors.
CREATE TABLE IF NOT EXISTS private_face_embedding_jobs (
    asset_id UUID PRIMARY KEY REFERENCES private_media_assets(asset_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_token UUID,
    leased_until TIMESTAMPTZ,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_private_face_embedding_jobs_pending
    ON private_face_embedding_jobs(next_attempt_at)
    WHERE status='pending';
