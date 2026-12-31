-- Check by hand (IMP-32 to IMP-35): the applicant sends photos and a person answers each question.
ALTER TABLE checks DROP CONSTRAINT checks_type_check;
ALTER TABLE checks ADD CONSTRAINT checks_type_check CHECK (type IN ('government_id','face_match','liveness','email',
  'phone','document','database','nfc','age','digital_id','date_of_birth_match','minimum_age',
  'document_looks_genuine','document_not_expired','same_face'));

ALTER TABLE evidence DROP CONSTRAINT evidence_kind_check;
ALTER TABLE evidence ADD CONSTRAINT evidence_kind_check CHECK (kind IN ('document_front','document_back','selfie'));
-- A photo can be taken again before it is sent: only one live object per kind.
ALTER TABLE evidence DROP CONSTRAINT evidence_tenant_id_attempt_id_kind_key;
CREATE UNIQUE INDEX evidence_one_live_per_kind ON evidence (tenant_id, attempt_id, kind) WHERE deleted_at IS NULL;
