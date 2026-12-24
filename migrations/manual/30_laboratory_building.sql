-- Laboratories: the room and the building are kept apart (laboratories.room was "Room / Building"). A laboratory saved
-- before keeps what it had in room; nothing is moved.
BEGIN;

ALTER TABLE laboratories ADD COLUMN IF NOT EXISTS building VARCHAR(255);

COMMIT;
