-- Import & Export History: the files themselves, so that they can be downloaded on every computer and phone and not only on
-- the computer that imported or exported them. The files that a computer still has in uploads/transfer_history are added
-- by the system when Import & Export History is opened there.
-- Adds one table only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS transfer_files (
    transfer_id BIGINT PRIMARY KEY REFERENCES transfer_history(transfer_id) ON DELETE CASCADE,
    body BYTEA NOT NULL
);
ALTER TABLE transfer_files ENABLE ROW LEVEL SECURITY;

COMMIT;
