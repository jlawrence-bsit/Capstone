-- Appearance & Branding: the uploaded system logo and login background themselves, so that every device shows them and not
-- only the computer they were uploaded on. An image uploaded before this is added by the system the next time a page is
-- opened on the computer that has its file.
-- Adds one table only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS appearance_images (
    kind VARCHAR(20) PRIMARY KEY,
    path VARCHAR(500) NOT NULL,
    body BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_appearance_image_kind CHECK (kind IN ('logo', 'background'))
);
ALTER TABLE appearance_images ENABLE ROW LEVEL SECURITY;

COMMIT;
