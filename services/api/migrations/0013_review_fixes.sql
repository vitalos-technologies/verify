-- Fixes from the independent review of 31 Dec 2026.

-- Each kind of trouble has its own counter, so a long outage cannot use up the tries meant for something else.
ALTER TABLE provider_events ADD COLUMN fetch_failures integer NOT NULL DEFAULT 0;
ALTER TABLE provider_events ADD COLUMN pending_polls integer NOT NULL DEFAULT 0;
ALTER TABLE provider_events ADD COLUMN unexpected_failures integer NOT NULL DEFAULT 0;

-- Which verification a stored answer belongs to, so that a deletion erases the stored answer as well.
ALTER TABLE idempotency_keys ADD COLUMN resource_id text;
CREATE INDEX idempotency_keys_resource_idx ON idempotency_keys (tenant_id, resource_id) WHERE resource_id IS NOT NULL;
