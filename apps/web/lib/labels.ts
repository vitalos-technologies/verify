export const STATE_LABEL: Record<string, string> = {
  approved: "Verified", declined: "Not verified", review_required: "Needs review", action_required: "Retry requested",
  created: "Sent", in_progress: "In progress", processing: "Processing", expired: "Expired", cancelled: "Cancelled", error: "Provider delay",
};
export const STATE_TONE: Record<string, string> = { approved: "good", declined: "bad", review_required: "warn", action_required: "warn", error: "warn" };
export const CHECK_LABEL: Record<string, string> = {
  government_id: "Government ID", face_match: "Face match", liveness: "Liveness", email: "Email ownership", phone: "Phone ownership",
  date_of_birth_match: "Date of birth matches", minimum_age: "Minimum age",
  document_looks_genuine: "Document looks genuine", document_not_expired: "Document still valid", same_face: "Same face", photos_as_asked: "Photos taken as asked",
};
export const RESULT_LABEL: Record<string, string> = { pass: "Passed", fail: "Failed", inconclusive: "Review needed", error: "Provider error", not_run: "Pending" };
export const RESULT_TONE: Record<string, string> = { pass: "good", fail: "bad", inconclusive: "warn", error: "warn" };
export const REASON_TEXT: Record<string, string> = {
  "liveness.inconclusive": "Liveness was inconclusive.", "liveness.suspected_attack": "Possible spoofing was flagged.",
  "liveness.failed": "Liveness did not pass.", "face.no_match": "The selfie did not match the document photo.",
  "capture.low_quality": "Image quality may have affected the result.", "evidence.missing": "A required check is missing.",
  "document.expired": "The document has expired.", "document.authenticity_failed": "Document authenticity did not pass.",
  "date_of_birth.mismatch": "The document shows another date of birth.", "date_of_birth.not_known": "The date of birth could not be compared.",
  "age.below_minimum": "The document shows someone below the minimum age.", "age.not_known": "The age could not be read.",
  "document.looks_wrong": "The document does not look genuine.", "document.not_confirmed": "It is not clear if the document is genuine.",
  "document.expiry_not_known": "The expiry date is not clear.", "photos.not_as_asked": "The photos do not show what was asked.", "photos.not_confirmed": "It is not clear if the photos show what was asked.",
  "face.looks_different": "The faces look different.", "face.not_confirmed": "It is not clear if it is the same face.",
  "document.unsupported": "Unsupported document.", "provider.unavailable": "The provider was unavailable.",
};
export const METHOD_LABEL: Record<string, string> = { automated: "Automated", evidence_review: "Evidence review", alternative_method: "Alternative method" };
