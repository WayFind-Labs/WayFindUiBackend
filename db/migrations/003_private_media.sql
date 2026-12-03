-- Private child image references. Raw or decrypted bytes never enter Neon.
CREATE TABLE IF NOT EXISTS private_media_assets (
    asset_id UUID PRIMARY KEY,
    case_kind TEXT NOT NULL CHECK (case_kind IN ('found', 'missing', 'registration')),
    case_reference TEXT NOT NULL,
    image_kind TEXT NOT NULL CHECK (image_kind IN ('face', 'finger')),
    object_key TEXT NOT NULL UNIQUE,
    encryption_version INTEGER NOT NULL,
    key_id TEXT NOT NULL,
    nonce BYTEA NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    acknowledgement_version TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_private_media_case
    ON private_media_assets(case_kind, case_reference)
    WHERE deleted_at IS NULL;
