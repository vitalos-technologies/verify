-- Check by hand, second part (IMP-36 to IMP-39) and fixes from its independent review.
ALTER TABLE checks DROP CONSTRAINT checks_type_check;
ALTER TABLE checks ADD CONSTRAINT checks_type_check CHECK (type IN ('government_id','face_match','liveness','email',
  'phone','document','database','nfc','age','digital_id','date_of_birth_match','minimum_age',
  'document_looks_genuine','document_not_expired','same_face','photos_as_asked'));
ALTER TABLE evidence DROP CONSTRAINT evidence_kind_check;
ALTER TABLE evidence ADD CONSTRAINT evidence_kind_check
  CHECK (kind IN ('document_front','document_tilted','document_back','selfie'));

-- What each photo had to show; picked at random for every attempt.
ALTER TABLE attempts ADD COLUMN prompts jsonb NOT NULL DEFAULT '{}';

-- A photo that was taken again: kept as a row until the worker has erased the object, and never shown.
ALTER TABLE evidence ADD COLUMN replaced boolean NOT NULL DEFAULT false;
DROP INDEX evidence_one_live_per_kind;
CREATE UNIQUE INDEX evidence_one_live_per_kind ON evidence (tenant_id, attempt_id, kind)
  WHERE deleted_at IS NULL AND NOT replaced;
