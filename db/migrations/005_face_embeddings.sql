-- Biometric vectors are encrypted and never included in report receipts.
CREATE TABLE IF NOT EXISTS private_face_embeddings (
    asset_id UUID PRIMARY KEY REFERENCES private_media_assets(asset_id) ON DELETE CASCADE,
    model_id TEXT NOT NULL,
    vector_format TEXT NOT NULL,
    dimension INTEGER NOT NULL CHECK (dimension = 128),
    ciphertext BYTEA NOT NULL,
    nonce BYTEA NOT NULL,
    key_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_private_face_embeddings_model
    ON private_face_embeddings(model_id);
