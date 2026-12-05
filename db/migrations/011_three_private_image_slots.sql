-- Keep legacy finger rows readable while new reports use one face and two hand slots.
ALTER TABLE private_media_assets
    DROP CONSTRAINT IF EXISTS private_media_assets_image_kind_check;

ALTER TABLE private_media_assets
    ADD CONSTRAINT private_media_assets_image_kind_check
    CHECK (image_kind IN ('face', 'finger', 'left_hand', 'right_hand'));

CREATE UNIQUE INDEX IF NOT EXISTS idx_private_media_one_active_slot
    ON private_media_assets(case_kind, case_reference, image_kind)
    WHERE deleted_at IS NULL AND image_kind IN ('face', 'left_hand', 'right_hand');
