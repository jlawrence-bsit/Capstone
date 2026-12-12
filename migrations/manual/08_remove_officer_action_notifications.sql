-- Removes stored notifications that only recorded an officer's own actions (data only, no schema change). Safe to run more than once.
-- Notifications no longer record what an officer did themselves; remove the ones already stored.
DELETE FROM notifications WHERE event_trigger IN ('EVENT_CREATED', 'EVENT_SUBMITTED');
