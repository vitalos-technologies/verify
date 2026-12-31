-- Expected date of birth, minimum age, return addresses and fresh links (IMP-21 to IMP-25).

-- Two comparison results next to the supplier's checks. 'age' stays reserved for age assurance (M11).
ALTER TABLE checks DROP CONSTRAINT checks_type_check;
ALTER TABLE checks ADD CONSTRAINT checks_type_check CHECK (type IN ('government_id','face_match','liveness','email',
  'phone','document','database','nfc','age','digital_id','date_of_birth_match','minimum_age'));

-- Addresses a customer registered beforehand; a verification can only point at one of these (no open redirect).
CREATE TABLE return_addresses (
  tenant_id   text NOT NULL REFERENCES tenants(id),
  id          text NOT NULL,
  url         text NOT NULL,
  name        text NOT NULL,
  created_by  text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  disabled_at timestamptz,
  PRIMARY KEY (tenant_id, id)
);
CREATE UNIQUE INDEX return_addresses_active_url ON return_addresses (tenant_id, url) WHERE disabled_at IS NULL;

ALTER TABLE sessions ADD COLUMN requested_checks text[] NOT NULL DEFAULT '{}';
ALTER TABLE sessions ADD COLUMN minimum_age integer CHECK (minimum_age BETWEEN 18 AND 99);
ALTER TABLE sessions ADD COLUMN return_address_id text;
ALTER TABLE sessions ADD COLUMN reopened_count integer NOT NULL DEFAULT 0;
ALTER TABLE sessions ADD COLUMN links_created integer NOT NULL DEFAULT 1;
ALTER TABLE sessions ADD FOREIGN KEY (tenant_id, return_address_id) REFERENCES return_addresses(tenant_id, id);

-- The expected date of birth, sealed (AES-256-GCM) and erased on the evidence clock or on deletion.
CREATE TABLE expected_dates (
  tenant_id       text NOT NULL,
  session_id      text NOT NULL,
  sealed          bytea,
  idempotency_key text,
  expires_at      timestamptz NOT NULL,
  erased_at       timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, session_id),
  FOREIGN KEY (tenant_id, session_id) REFERENCES sessions(tenant_id, id),
  CHECK ((sealed IS NULL) = (erased_at IS NOT NULL))
);
CREATE INDEX expected_dates_expiry_idx ON expected_dates (expires_at) WHERE erased_at IS NULL;

ALTER TABLE return_addresses ENABLE ROW LEVEL SECURITY;
ALTER TABLE expected_dates ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON return_addresses
  USING (tenant_id = vv_current_tenant()) WITH CHECK (tenant_id = vv_current_tenant());
CREATE POLICY tenant_isolation ON expected_dates
  USING (tenant_id = vv_current_tenant()) WITH CHECK (tenant_id = vv_current_tenant());
CREATE POLICY worker_scan ON expected_dates FOR SELECT TO vv_worker
  USING (vv_current_tenant() IS NULL AND erased_at IS NULL AND expires_at < now());
GRANT SELECT, INSERT, UPDATE ON return_addresses, expected_dates TO vv_app, vv_worker;
