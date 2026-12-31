"""Check by hand (IMP-32 to IMP-35): photos from the applicant, answers from a reviewer. Drawn test pictures only."""

from __future__ import annotations

import io
from dataclasses import replace

import psycopg
import pytest
from conftest import APP_DSN, create_body, drain, idem
from fastapi.testclient import TestClient
from PIL import Image
from test_at24_evidence import _browser, _member

from vv.admin import ADULT_POLICY, BY_HAND_POLICY, DEV_POLICY
from vv.domain.by_hand import QUESTIONS, contradicts
from vv.domain.policy import CheckView, PolicyInvalid, evaluate, validate_definition

YES = {t: "yes" for t in QUESTIONS}
WHY = {"reason": "Checking the photos of this case"}
SECRET = "GPS-CANARY-51.5007"


def picture(color="white", size=(900, 600), fmt="JPEG", **save) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt, **save)
    return out.getvalue()


def start(client, t, document_type="passport", **over) -> dict:
    body = create_body(policy_id="adult_identity_by_hand", document_type=document_type,
                       **{"expected_date_of_birth": "1990-01-01", **over})
    r = client.post("/v1/verifications", json=body, headers={**t.headers, **idem()})
    assert r.status_code == 201, r.text
    return r.json()


def open_link(client, created) -> dict:
    token = created["hosted_url"].rsplit("/", 1)[1]
    view = client.post("/applicant/exchange", json={"token": token}).json()
    assert client.post("/applicant/notice", json={"notice_version": view["notice_version"]}).status_code == 200
    return view


def put(client, attempt, kind, data=None):
    return client.put(f"/applicant/attempts/{attempt}/photos/{kind}", content=data or picture())


def send(client) -> str:
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    for kind in client.get("/applicant/session").json()["photos_needed"]:
        assert put(client, attempt, kind).status_code == 200
    r = client.post(f"/applicant/attempts/{attempt}/submitted")
    assert r.status_code == 200 and r.json()["status"] == "submitted"
    return attempt


class Reviewer:
    def __init__(self, client, t, role="reviewer", subject=None):
        self.b = _browser(client.app, t.id, subject or _member(t, role)[0])

    def claim(self, sid):
        self.sid = sid
        self.review = next(i for i in self.b.get("/console/reviews").json()["items"] if i["session_id"] == sid)
        r = self.b.post(f"/console/reviews/{self.review['id']}/claim")
        self.review = r.json()
        return r

    def look(self, date=True, photos=True):
        items = [i for i in self.b.get(f"/console/verifications/{self.sid}/evidence").json()["items"] if i["available"]]
        for i in items if photos else []:
            path = self.b.post(f"/console/evidence/{i['id']}/reveal", json=WHY).json()["download_path"]
            assert self.b.get(path).headers["content-type"] == "image/jpeg"
        if date:
            r = self.b.post(f"/console/verifications/{self.sid}/expected-date-of-birth/reveal", json=WHY)
            assert r.json() == {"expected_date_of_birth": "1990-01-01"}
        return items

    def answer(self, outcome="approved", **changed):
        revision = self.b.get(f"/console/verifications/{self.sid}").json()["revision"]
        return self.b.post(f"/console/reviews/{self.review['id']}/answers", json={
            "expected_revision": revision, "lock_version": self.review["lock_version"], "outcome": outcome,
            "reason": "Looked at every photo", "answers": {**YES, **changed}})


@pytest.fixture()
def case(client, make_tenant):
    t = make_tenant(policy=BY_HAND_POLICY)
    created = start(client, t)
    open_link(client, created)
    send(client)
    return t, created["session"]["id"]


@pytest.fixture()
def reviewer(client, case):
    r = Reviewer(client, case[0])
    r.claim(case[1])
    yield r
    r.b.__exit__(None, None, None)


def view(client, t, sid):
    return client.get(f"/v1/verifications/{sid}", headers=t.headers).json()


# ------------------------------------------------------------------ rules
def test_the_engine_never_decides():
    for result in ("pass", "fail", "inconclusive", None):
        checks = [CheckView(t, t, result) for t in QUESTIONS] if result else []
        for used in (0, 5):
            assert evaluate(BY_HAND_POLICY, checks, quality_retries_used=used).outcome == "review_required"


def test_policy_class_is_closed_and_the_floor_for_others_stays():
    validate_definition(BY_HAND_POLICY)
    q = BY_HAND_POLICY["required_checks"]
    bad = [dict(BY_HAND_POLICY, required_checks=[*q, "liveness"]), dict(BY_HAND_POLICY, required_checks=q[1:]),
           dict(BY_HAND_POLICY, required_checks=[*q, "face_match"]), dict(BY_HAND_POLICY, minimum_age=17),
           dict(BY_HAND_POLICY, method="automatic"), {k: v for k, v in BY_HAND_POLICY.items() if k != "method"},
           dict(DEV_POLICY, required_checks=[*DEV_POLICY["required_checks"], "same_face"]),
           dict(ADULT_POLICY, required_checks=["government_id", "face_match", "date_of_birth_match", "minimum_age"])]
    for definition in bad:
        with pytest.raises(PolicyInvalid):
            validate_definition(definition)


@pytest.mark.parametrize("dob,age,expected_age,minimum,bad", [
    ("yes", "yes", 36, 18, False), ("yes", "no", 36, 18, True), ("yes", "cannot_tell", 36, 18, True),
    ("yes", "yes", 20, 21, True), ("yes", "no", 20, 21, False), ("no", "no", 36, 18, False),
    ("cannot_tell", "yes", 36, 18, False)])
def test_age_must_follow_from_a_matching_date(dob, age, expected_age, minimum, bad):
    assert contradicts({"date_of_birth_match": dob, "minimum_age": age}, expected_age, minimum) is bad


# ------------------------------------------------------------------ the whole way
def test_one_reviewer_answers_and_approves(client, case, reviewer, owner):
    t, sid = case
    v = view(client, t, sid)
    assert v["state"] == "review_required" and v["decision"]["reason_codes"] == ["review.by_hand"]
    assert {c["type"] for c in v["checks"]} == set(QUESTIONS) and {c["result"] for c in v["checks"]} == {"not_run"}
    reviewer.look()
    r = reviewer.answer()
    assert r.status_code == 200, r.text
    v = view(client, t, sid)
    assert v["state"] == "approved"
    assert (v["decision"]["method"], v["decision"]["actor_type"]) == ("evidence_review", "reviewer")
    assert {c["type"]: (c["result"], c["reasons"][0], c["made_by"]) for c in v["checks"]} == {
        t: ("pass", codes["yes"], "person") for t, codes in QUESTIONS.items()}
    assert not {"liveness", "face_match", "government_id"} & {c["type"] for c in v["checks"]}
    assert all("provider_version" not in c for c in v["checks"])
    providers = {r["provider"] for r in owner.execute("SELECT provider FROM checks WHERE session_id = %s", (sid,))}
    assert providers == {"reviewer"}


def test_machine_answers_are_not_marked_as_a_persons(client, worker, make_tenant):
    from test_expectations import _adult, _run
    t = make_tenant(policy=ADULT_POLICY)
    v, _ = _run(client, worker, t, _adult(client, t), "all_pass")
    assert v["state"] == "approved" and all("made_by" not in c for c in v["checks"])


@pytest.mark.parametrize("changed", [{t: a} for t in QUESTIONS for a in ("no", "cannot_tell") if t != "minimum_age"])
def test_anything_but_yes_cannot_be_approved(client, case, reviewer, owner, changed):
    t, sid = case
    reviewer.look()
    r = reviewer.answer(**changed)
    assert (r.status_code, r.json()["code"]) == (422, "answers_do_not_allow")
    assert owner.execute("SELECT count(*) AS n FROM checks WHERE session_id = %s", (sid,)).fetchone()["n"] == 0
    assert reviewer.answer("declined", **changed).status_code == 200
    v = view(client, t, sid)
    kind, answer = next(iter(changed.items()))
    check = next(c for c in v["checks"] if c["type"] == kind)
    assert v["state"] == "declined" and check["reasons"] == [QUESTIONS[kind][answer]]


def test_answers_need_eyes_on_everything(client, case, reviewer):
    r = reviewer.answer()
    assert (r.status_code, r.json()["code"]) == (409, "evidence_not_seen")
    reviewer.look(date=False)
    assert reviewer.answer().json()["code"] == "evidence_not_seen"
    other = Reviewer(client, case[0], "administrator")  # somebody else's look does not count
    other.sid = case[1]
    other.look()
    assert reviewer.answer().json()["code"] == "evidence_not_seen"
    reviewer.look(photos=False)
    assert reviewer.answer().status_code == 200
    other.b.__exit__(None, None, None)


def test_every_question_and_no_other(client, case, reviewer):
    reviewer.look()
    good = dict(YES)
    revision = view(client, *case)["revision"]
    body = {"expected_revision": revision, "lock_version": reviewer.review["lock_version"], "outcome": "approved",
            "reason": "Looked at every photo"}
    path = f"/console/reviews/{reviewer.review['id']}/answers"
    for answers, status in [({}, 422), ({k: v for k, v in good.items() if k != "same_face"}, 422),
                            ({**good, "liveness": "yes"}, 422), ({**good, "same_face": "maybe"}, 400)]:
        assert reviewer.b.post(path, json={**body, "answers": answers}).status_code == status, answers
    assert reviewer.b.post(path, json={**body, "answers": good, "lock_version": 99}).status_code == 409
    assert reviewer.b.post(path, json={**body, "answers": good, "expected_revision": 99}).status_code == 409
    assert reviewer.answer(minimum_age="no", outcome="declined").json()["code"] == "answers_contradict"


def test_there_is_no_way_around_the_answers(client, case, reviewer):
    t, sid = case
    v = view(client, t, sid)
    body = {"expected_revision": v["revision"], "outcome": "approved", "reason": "Trust me, it is fine",
            "evidence_ids": ["chk_x"]}
    for method in ("evidence_review", "alternative_method"):
        r = client.post(f"/v1/verifications/{sid}/decisions", json={**body, "method": method},
                        headers={**t.headers, **idem()})
        assert r.status_code == 409, r.text
        r = reviewer.b.post(f"/console/reviews/{reviewer.review['id']}/decision",
                            json={**body, "method": method, "lock_version": reviewer.review["lock_version"]})
        assert (r.status_code, r.json()["code"]) == (409, "answers_required")
    assert view(client, t, sid)["state"] == "review_required"


def test_an_api_key_cannot_answer(client, case):
    t, sid = case
    body = {"expected_revision": view(client, t, sid)["revision"], "outcome": "declined", "reason": "Not our person",
            "evidence_ids": ["chk_x"], "method": "evidence_review"}
    r = client.post(f"/v1/verifications/{sid}/decisions", json=body, headers={**t.headers, **idem()})
    assert (r.status_code, r.json()["code"]) == (409, "answers_required")


def test_answers_belong_to_the_claiming_reviewer(client, case, reviewer):
    other = Reviewer(client, case[0], "administrator")
    other.sid, other.review = case[1], reviewer.review
    other.look()
    assert other.answer().json()["code"] == "lease_required"
    developer = _browser(client.app, case[0].id, _member(case[0], "developer")[0])
    assert developer.post(f"/console/reviews/{reviewer.review['id']}/answers", json={
        "expected_revision": 1, "lock_version": 1, "outcome": "approved", "reason": "x" * 10, "answers": YES
    }).status_code == 403
    for b in (other.b, developer):
        b.__exit__(None, None, None)


def test_other_policies_have_no_answers(client, worker, make_tenant, settings):
    from conftest import applicant_ready, create_session, run_capture
    t = make_tenant()
    created = create_session(client, t)
    applicant_ready(client, created["hosted_url"], settings)
    run_capture(client, "liveness_inconclusive")
    drain(worker)
    r = Reviewer(client, t)
    r.claim(created["session"]["id"])
    assert r.answer().json()["code"] == "not_by_hand"
    r.b.__exit__(None, None, None)


def test_another_try_brings_new_photos_and_new_answers(client, case, reviewer, owner):
    t, sid = case
    first = reviewer.look()
    assert reviewer.answer("action_required", document_looks_genuine="cannot_tell").status_code == 200
    assert view(client, t, sid)["state"] == "action_required"
    link = client.post(f"/v1/verifications/{sid}/links", headers={**t.headers, **idem()}).json()
    open_link(client, link)
    send(client)
    reviewer.claim(sid)
    assert reviewer.answer().json()["code"] == "evidence_not_seen"  # the new photos were not opened yet
    assert len(reviewer.look()) == len(first) * 2
    assert reviewer.answer().status_code == 200
    v = view(client, t, sid)
    assert v["state"] == "approved" and {c["result"] for c in v["checks"]} == {"pass"}
    charged = owner.execute("SELECT count(*) AS n FROM usage_events WHERE session_id = %s AND charge_type = "
                            "'completed_verification'", (sid,)).fetchone()["n"]
    assert charged == 1


# ------------------------------------------------------------------ photos
@pytest.mark.parametrize("document_type,needed", [
    ("passport", ["document_front", "document_tilted", "selfie"]),
    ("driving_licence", ["document_front", "document_tilted", "document_back", "selfie"]),
    ("identity_card", ["document_front", "document_tilted", "document_back", "selfie"])])
def test_photos_needed_and_order_free(client, make_tenant, document_type, needed):
    t = make_tenant(policy=BY_HAND_POLICY)
    seen = open_link(client, start(client, t, document_type))
    assert (seen["checked_by"], seen["photos_needed"], seen["photos_received"]) == ("person", needed, [])
    assert seen["required_steps"] == []
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    submit = f"/applicant/attempts/{attempt}/submitted"
    for kind in reversed(needed):
        assert client.post(submit).json()["code"] == "photos_missing"
        assert put(client, attempt, kind).status_code == 200
    # A reload continues the same attempt with the photos that are already there.
    assert client.post("/applicant/attempts").json()["attempt_id"] == attempt
    assert client.get("/applicant/session").json()["photos_received"] == sorted(needed)
    assert client.post(submit).status_code == client.post(submit).status_code == 200  # a second click is harmless
    assert put(client, attempt, "selfie").status_code == 409  # sent is sent


def test_photo_is_sealed_rewritten_and_replaceable(client, make_tenant, worker, owner):
    t = make_tenant(policy=BY_HAND_POLICY)
    created = start(client, t)
    open_link(client, created)
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    exif = Image.Exif()
    exif[0x010E] = SECRET
    exif[0x0112] = 6  # lying on its side
    raw = picture("red", exif=exif) + SECRET.encode()
    assert SECRET.encode() in raw
    assert put(client, attempt, "document_front", raw).status_code == 200
    store = client.app.state.vv.store

    def rows():
        return owner.execute("SELECT * FROM evidence WHERE attempt_id = %s ORDER BY created_at", (attempt,)).fetchall()
    from vv.evidence import _aad
    [row] = rows()
    kept = store.get(row["storage_key"], _aad(t.id, row["id"]))
    assert SECRET.encode() not in kept
    image = Image.open(io.BytesIO(kept))
    assert image.size == (600, 900) and not image.getexif()  # upright, without hidden data
    on_disk = store._path(row["storage_key"]).read_bytes()
    assert not on_disk.startswith(b"\xff\xd8") and b"JFIF" not in on_disk
    assert put(client, attempt, "document_front", picture("blue")).status_code == 200
    old, new = rows()
    assert old["replaced"] and not new["replaced"]
    drain(worker, 1)
    assert not store.exists(old["storage_key"]) and store.exists(new["storage_key"])
    from vv.evidence import list_for_session
    with client.app.state.vv.db.tenant_tx(t.id) as conn:  # a reviewer sees only the photo that counts
        assert [i["id"] for i in list_for_session(conn, t.id, created["session"]["id"])] == [new["id"]]


@pytest.mark.parametrize("data,code", [
    (b"not a picture", "photo_invalid"), (b"\xff\xd8\xff\xe0broken", "photo_invalid"),
    (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "photo_invalid"), (picture(fmt="GIF"), "photo_invalid"),
    (picture(fmt="TIFF"), "photo_invalid"), (picture()[:-400], None), (picture(size=(200, 900)), "photo_too_small"),
    (picture(size=(6000, 5000)), "photo_too_large"),
    (picture(size=(300, 9000)), "photo_too_small")])
def test_only_real_photos(client, make_tenant, owner, data, code):
    t = make_tenant(policy=BY_HAND_POLICY)
    open_link(client, start(client, t))
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    r = put(client, attempt, "selfie", data)
    assert r.status_code == 422 and r.json()["code"] == (code or "photo_invalid")
    assert owner.execute("SELECT count(*) AS n FROM evidence WHERE attempt_id = %s", (attempt,)).fetchone()["n"] == 0


def test_upload_limits_and_boundaries(client, make_tenant):
    t = make_tenant(policy=BY_HAND_POLICY)
    created = start(client, t)
    open_link(client, created)
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    assert put(client, attempt, "document_back").status_code == 404  # a passport has no back
    assert put(client, attempt, "passport").status_code == 404
    assert put(client, attempt, "selfie", b"\xff\xd8" + b"0" * (10 * 1024 * 1024)).status_code == 413
    with TestClient(client.app) as stranger:
        assert put(stranger, attempt, "selfie").status_code == 401
        open_link(stranger, start(client, t, ref="somebody-else"))
        assert put(stranger, attempt, "selfie").status_code == 404
    codes = [put(client, attempt, "selfie").status_code for _ in range(26)]
    assert 429 in codes


def test_photos_are_erased_with_the_person(client, case, worker, owner):
    t, sid = case
    rows = owner.execute("SELECT storage_key, expires_at - created_at AS kept FROM evidence WHERE session_id = %s",
                         (sid,)).fetchall()
    assert len(rows) == 3 and {r["kept"].days for r in rows} == {30}
    r = client.post("/v1/deletions", headers={**t.headers, **idem()}, json={
        "subject_id": "worker-ref-001", "reason": "Erasure", "controller_authorisation_reference": "C-1"})
    drain(worker, 2)
    assert not any(client.app.state.vv.store.exists(x["storage_key"]) for x in rows)
    state = client.get(f"/v1/deletions/{r.json()['id']}", headers=t.headers).json()
    assert state["pending_targets"] == ["backups"]  # no supplier to wait for
    assert view(client, t, sid)["state"] == "cancelled"


def test_nobody_can_answer_after_the_photos_expired(client, case, reviewer, worker, owner):
    """The case ends as not decided and not charged, instead of waiting in the queue for ever."""
    reviewer.look()
    owner.execute("UPDATE evidence SET expires_at = now() - interval '1 second' WHERE session_id = %s", (case[1],))
    drain(worker, 1)
    assert reviewer.answer().status_code == 409
    assert view(client, *case)["state"] == "expired"
    assert reviewer.b.get("/console/reviews").json()["items"] == []
    ledger = owner.execute("SELECT sum(amount_minor) AS n FROM usage_events WHERE session_id = %s", (case[1],))
    assert ledger.fetchone()["n"] == 0
    r = client.post(f"/v1/verifications/{case[1]}/links", headers={**case[0].headers, **idem()})
    assert r.json()["code"] == "check_already_submitted"


# ------------------------------------------------------------------ off outside development
def test_off_outside_development(settings, make_tenant, monkeypatch):
    from vv.api.app import create_app
    from vv.by_hand import ByHandCapture
    for environment in ("staging", "production"):
        with pytest.raises(RuntimeError):
            ByHandCapture(environment)
    monkeypatch.setenv("VV_EVIDENCE_BUCKET", "synthetic-bucket")
    monkeypatch.setenv("VV_EVIDENCE_KMS_KEY_ID", "synthetic-key")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    t = make_tenant(policy=BY_HAND_POLICY)
    app = create_app(replace(settings, environment="staging", app_dsn=APP_DSN))
    with TestClient(app) as c:
        r = c.post("/v1/verifications", headers={**t.headers, **idem()}, json=create_body(
            policy_id="adult_identity_by_hand", expected_date_of_birth="1990-01-01"))
        assert (r.status_code, r.json()["code"]) == (422, "policy.unsupported_region")


def test_real_countries_are_refused(client, make_tenant):
    t = make_tenant(policy=BY_HAND_POLICY)
    for country in ("GB", "IE"):
        r = client.post("/v1/verifications", headers={**t.headers, **idem()}, json=create_body(
            policy_id="adult_identity_by_hand", expected_date_of_birth="1990-01-01", country=country))
        assert r.status_code == 422


def test_append_only_answers(case, client, reviewer):
    reviewer.look()
    reviewer.answer()
    with psycopg.connect(APP_DSN) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, false)", (case[0].id,))
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE checks SET result = 'pass' WHERE session_id = %s", (case[1],))


# ------------------------------------------------------------------ findings of the independent review
def _progressive_bomb(scans: int = 3000) -> bytes:
    data = picture(size=(5000, 5000), progressive=True)
    last = data.rindex(b"\xff\xda")
    return data[:-2] + data[last:-2] * scans + data[-2:]


def test_a_file_made_to_keep_the_decoder_busy_is_stopped():
    from time import monotonic

    from vv import photo_decode, photos
    from vv.errors import ApiError
    start_ = monotonic()
    with pytest.raises(ApiError):
        photos.clean(_progressive_bomb())  # too many passes: refused before decoding
    assert monotonic() - start_ < 3
    assert _progressive_bomb(photo_decode.MAX_SCANS - 20).startswith(b"\xff\xd8")
    assert photos.clean(picture(progressive=True)).startswith(b"\xff\xd8")


def test_decoder_sees_no_secrets_and_busy_is_said(monkeypatch):
    from vv import photos
    from vv.errors import ApiError
    seen = {}
    real = photos.subprocess.run

    def run(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)
    monkeypatch.setattr(photos.subprocess, "run", run)
    photos.clean(picture())
    assert seen["env"] == {} and seen["timeout"] <= 10
    monkeypatch.setattr(photos._slots, "acquire", lambda timeout: False)
    with pytest.raises(ApiError) as e:
        photos.clean(picture())
    assert (e.value.status, e.value.code) == (503, "photos_busy") and e.value.headers["Retry-After"]


def test_16_bit_grey_and_damaged_camera_data():
    from vv import photos
    out = io.BytesIO()
    Image.new("I;16", (900, 600), 30000).save(out, "PNG")
    assert 100 < Image.open(io.BytesIO(photos.clean(out.getvalue()))).convert("L").getpixel((5, 5)) < 135
    raw = picture()
    broken = raw[:2] + b"\xff\xe1\x00\x14Exif\x00\x00II*\x00\xff\xff\xff\xff\x01\x02\x03\x04" + raw[2:]
    assert photos.clean(broken).startswith(b"\xff\xd8")


@pytest.fixture()
def appeal(client, case, reviewer):
    """The reviewer said "no" once and declined; an administrator holds the appeal."""
    reviewer.look()
    assert reviewer.answer("declined", same_face="no").status_code == 200
    a = Reviewer(client, case[0], "administrator")
    a.sid = case[1]
    made = a.b.post(f"/console/verifications/{case[1]}/appeals", json={"summary": "It really is this person"}).json()
    a.appeal = made["id"]
    assert a.b.post(f"/console/appeals/{a.appeal}/claim").status_code == 200
    yield a
    a.b.__exit__(None, None, None)


def _appeal_answers(a, outcome="approved", **changed):
    revision = a.b.get(f"/console/verifications/{a.sid}").json()["revision"]
    return a.b.post(f"/console/appeals/{a.appeal}/answers", json={
        "expected_revision": revision, "outcome": outcome, "reason": "Looked at every photo again",
        "answers": {**YES, **changed}})


def test_an_appeal_cannot_approve_without_looking(client, case, appeal):
    t, sid = case
    v = view(client, t, sid)
    for method in ("evidence_review", "alternative_method"):
        r = appeal.b.post(f"/console/appeals/{appeal.appeal}/resolve", json={
            "expected_revision": v["revision"], "outcome": "approved", "method": method,
            "reason": "Trust me, it is fine", "evidence_ids": [v["checks"][0]["id"]]})
        assert (r.status_code, r.json()["code"]) == (409, "answers_required")
    assert _appeal_answers(appeal).json()["code"] == "evidence_not_seen"  # the first reviewer's look does not count
    appeal.look()
    assert _appeal_answers(appeal, same_face="cannot_tell").json()["code"] == "answers_do_not_allow"
    assert _appeal_answers(appeal, "action_required").json()["code"] == "outcome_not_possible"
    assert view(client, t, sid)["state"] == "declined"
    assert _appeal_answers(appeal).status_code == 200
    v = view(client, t, sid)
    assert v["state"] == "approved" and {c["result"] for c in v["checks"]} == {"pass"}


def test_an_appeal_can_be_turned_down(client, case, appeal):
    v = view(client, *case)
    r = appeal.b.post(f"/console/appeals/{appeal.appeal}/resolve", json={
        "expected_revision": v["revision"], "outcome": "declined", "method": "evidence_review",
        "reason": "The first answer was right", "evidence_ids": [v["checks"][0]["id"]]})
    assert r.status_code == 200 and view(client, *case)["state"] == "declined"


def test_all_yes_and_declined_does_not_become_an_open_door(client, case, reviewer):
    reviewer.look()
    assert reviewer.answer("declined").status_code == 200
    a = Reviewer(client, case[0], "administrator")
    v = view(client, *case)
    made = a.b.post(f"/console/verifications/{case[1]}/appeals", json={"summary": "Please look again"}).json()
    a.b.post(f"/console/appeals/{made['id']}/claim")
    r = a.b.post(f"/console/appeals/{made['id']}/resolve", json={
        "expected_revision": v["revision"], "outcome": "approved", "method": "evidence_review",
        "reason": "All answers were yes", "evidence_ids": [v["checks"][0]["id"]]})
    assert (r.status_code, r.json()["code"]) == (409, "answers_required")
    a.b.__exit__(None, None, None)


def test_a_photo_that_could_not_be_opened_was_not_seen(client, case, reviewer, monkeypatch):
    store = client.app.state.vv.store
    items = reviewer.look(photos=False) or reviewer.b.get(f"/console/verifications/{case[1]}/evidence").json()["items"]
    real = store.get
    monkeypatch.setattr(store, "get", lambda *a: (_ for _ in ()).throw(OSError("gone")))
    with TestClient(client.app, raise_server_exceptions=False):
        for i in items:
            path = reviewer.b.post(f"/console/evidence/{i['id']}/reveal", json=WHY).json()["download_path"]
            with pytest.raises(OSError):
                reviewer.b.get(path)
    monkeypatch.setattr(store, "get", real)
    assert reviewer.answer().json()["code"] == "evidence_not_seen"


def test_storage_trouble_leaves_no_orphan(client, make_tenant, owner, monkeypatch):
    t = make_tenant(policy=BY_HAND_POLICY)
    open_link(client, start(client, t))
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    store, kept = client.app.state.vv.store, []
    real = store.put
    monkeypatch.setattr(store, "put", lambda key, *a: (kept.append(key), real(key, *a)))
    monkeypatch.setattr("vv.by_hand.live_photos", lambda *a: (_ for _ in ()).throw(OSError("database gone")))
    with pytest.raises(OSError):
        put(client, attempt, "selfie")
    assert kept and not any(store.exists(k) for k in kept)
    assert owner.execute("SELECT count(*) AS n FROM evidence WHERE attempt_id = %s", (attempt,)).fetchone()["n"] == 0


def test_submit_and_deletion_at_the_same_time(client, make_tenant):
    from concurrent.futures import ThreadPoolExecutor
    t = make_tenant(policy=BY_HAND_POLICY)
    with TestClient(client.app, raise_server_exceptions=False) as api, ThreadPoolExecutor(2) as pool:
        for i in range(25):
            ref = f"race-{i}"
            with TestClient(client.app, raise_server_exceptions=False) as person:
                open_link(person, start(client, t, ref=ref))
                attempt = person.post("/applicant/attempts").json()["attempt_id"]
                with client.app.state.vv.db.tenant_tx(t.id) as conn:
                    from vv import evidence
                    sid = conn.execute("SELECT session_id FROM attempts WHERE id = %s", (attempt,)).fetchone()
                    for kind in ("document_front", "document_tilted", "selfie"):
                        evidence.store(conn, client.app.state.vv.store, tenant_id=t.id, session_id=sid["session_id"],
                                       attempt_id=attempt, kind=kind, data=b"x", content_type="image/jpeg")
                sent = pool.submit(person.post, f"/applicant/attempts/{attempt}/submitted")
                gone = pool.submit(api.post, "/v1/deletions", headers={**t.headers, **idem()}, json={
                    "subject_id": ref, "reason": "Erasure", "controller_authorisation_reference": "C-1"})
                assert gone.result().status_code == 202, gone.result().text
                assert sent.result().status_code in (200, 401, 409), sent.result().text
            assert view(client, t, sid["session_id"])["state"] == "cancelled"


def test_a_late_start_does_not_reopen_sent_photos(client, make_tenant, owner, monkeypatch):
    from vv.by_hand import ByHandCapture
    t = make_tenant(policy=BY_HAND_POLICY)
    open_link(client, start(client, t))
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    for kind in ("document_front", "document_tilted", "selfie"):
        put(client, attempt, kind)
    real = ByHandCapture.create_attempt

    def slow(self, **kw):
        assert client.post(f"/applicant/attempts/{attempt}/submitted").status_code == 200
        return real(self, **kw)
    monkeypatch.setattr(ByHandCapture, "create_attempt", slow)
    client.post("/applicant/attempts")
    assert owner.execute("SELECT state FROM attempts WHERE id = %s", (attempt,)).fetchone()["state"] == "completed"


def test_export_says_who_checked(client, case, reviewer):
    import csv
    import re
    from datetime import UTC, datetime
    reviewer.look()
    reviewer.answer()
    o = _browser(client.app, case[0].id, case[0].owner_subject)
    text = o.get("/console/exports/verifications.csv", params={"period": f"{datetime.now(UTC):%Y-%m}"}).text
    row = next(csv.DictReader(io.StringIO(text)))
    assert (row["checked_by"], row["same_face"], row["face_match"], row["liveness"]) == ("person", "pass", "", "")
    assert not re.search(r"\b1990\b", text)  # as a value; a random id may contain these digits
    o.__exit__(None, None, None)


# ------------------------------------------------------------------ prompts (IMP-36)
def test_prompts_change_and_the_reviewer_sees_them(client, make_tenant):
    t = make_tenant(policy=BY_HAND_POLICY)
    seen = []
    for i in range(12):
        with TestClient(client.app) as person:
            created = start(client, t, ref=f"p{i}")
            opened = open_link(person, created)
            assert "prompts" not in str(opened)  # shown only when the camera is opened
            a = person.post("/applicant/attempts").json()
            assert person.post("/applicant/attempts").json()["prompts"] == a["prompts"]  # a reload changes nothing
            assert set(a["prompts"]) == {"document_tilted", "selfie"}
            seen.append(str(a["prompts"]))
    assert len(set(seen)) > 6
    r = Reviewer(client, t)
    with TestClient(client.app) as person:
        created = start(client, t, ref="shown")
        open_link(person, created)
        asked = person.post("/applicant/attempts").json()["prompts"]
        send(person)
    r.claim(created["session"]["id"])
    shown = {i["kind"]: i["prompt"] for i in r.look()}
    assert shown == {"document_front": None, **asked}
    r.b.__exit__(None, None, None)


# ------------------------------------------------------------------ help with the text (IMP-37, IMP-38)
def _aid(r, **body):
    return r.b.post(f"/console/reviews/{r.review['id']}/aids", json=body)


def test_machine_lines_help_and_nothing_typed_is_kept(client, case, reviewer, owner, caplog):
    import logging

    from test_document_text import passport
    from test_expectations import _dump
    caplog.set_level(logging.INFO, logger="vv")
    body = {"kind": "machine_lines", "text": passport(surname="CANARYSON", number="CN7654321"),
            "surname": "Canaryson", "given_names": "Anna Maria"}
    r = _aid(reviewer, **body)
    assert r.status_code == 200 and set(r.json()["findings"].values()) == {"agrees"}
    wrong = _aid(reviewer, **{**body, "text": passport(surname="CANARYSON", birth="850505", number="CN7654321")})
    assert wrong.json()["findings"]["date_of_birth"] == "look_again"
    bad = _aid(reviewer, **{**body, "text": "CANARYSON"})
    assert (bad.status_code, bad.json()["code"]) == (422, "text_unreadable")
    assert view(client, *case)["state"] == "review_required"  # it decides nothing
    everything = _dump(owner, case[0].id) + "\n".join(m.getMessage() for m in caplog.records) + r.text + bad.text
    for typed in ("CANARYSON", "Canaryson", "CN7654321", "900101", "Anna Maria"):
        assert typed not in everything
    audits = [a["reason"] for a in owner.execute("SELECT reason FROM audit_events WHERE object_id = %s AND action = "
                                                 "'review.aid.machine_lines' ORDER BY created_at", (case[1],))]
    assert audits == ["agrees", "look_again"]
    assert _aid(reviewer, kind="driver_number", text="MORGA705116SM9IJ").json()["code"] == "aid_not_applicable"
    assert _aid(reviewer, kind="licence_service", agreed=True).json()["code"] == "aid_not_applicable"


def test_licence_help_and_the_official_record(client, make_tenant, owner):
    t = make_tenant(policy=BY_HAND_POLICY)
    created = start(client, t, "driving_licence")
    open_link(client, created)
    send(client)
    r = Reviewer(client, t)
    assert r.b.post("/console/reviews/rev_x/aids", json={"kind": "licence_service", "agreed": True}).status_code == 404
    r.claim(created["session"]["id"])
    out = _aid(r, kind="driver_number", text="MORGA951010SM9IJ", surname="Morgan", given_names="Sarah Meredyth")
    assert out.json() == {"findings": {"surname": "agrees", "date_of_birth": "agrees", "initials": "agrees"}}
    assert _aid(r, kind="licence_service").json()["code"] == "aid_incomplete"
    for agreed, finding in ((True, "agrees"), (False, "look_again")):
        assert _aid(r, kind="licence_service", agreed=agreed).json() == {"findings": {"official_record": finding}}
    assert _aid(r, kind="machine_lines", text="x").json()["code"] == "aid_not_applicable"
    from test_expectations import _dump
    assert "MORGA" not in _dump(owner, t.id)
    other = Reviewer(client, t, "administrator")
    other.review = r.review
    assert _aid(other, kind="licence_service", agreed=True).json()["code"] == "lease_required"
    for b in (r.b, other.b):
        b.__exit__(None, None, None)


# ------------------------------------------------------------------ second independent review
def _expire(owner, worker, table, column, value):
    owner.execute(f"UPDATE {table} SET expires_at = now() - interval '1 second' WHERE {column} = %s", (value,))  # noqa: S608
    drain(worker, 1)


def test_photos_of_an_earlier_try_do_not_close_the_case(client, case, reviewer, worker, owner):
    t, sid = case
    first = owner.execute("SELECT id FROM attempts WHERE session_id = %s", (sid,)).fetchone()["id"]
    reviewer.look()
    assert reviewer.answer("action_required", same_face="cannot_tell").status_code == 200
    open_link(client, client.post(f"/v1/verifications/{sid}/links", headers={**t.headers, **idem()}).json())
    second = send(client)
    reviewer.claim(sid)
    _expire(owner, worker, "evidence", "attempt_id", first)
    assert view(client, t, sid)["state"] == "review_required"
    reviewer.look()
    _expire(owner, worker, "evidence", "attempt_id", second)
    assert view(client, t, sid)["state"] == "expired"


def test_the_case_ends_when_the_expected_date_is_gone(client, case, worker, owner):
    _expire(owner, worker, "expected_dates", "session_id", case[1])
    assert view(client, *case)["state"] == "expired"


def test_photos_sent_after_the_expected_date_is_gone(client, make_tenant, worker, owner):
    t = make_tenant(policy=BY_HAND_POLICY)
    created = start(client, t)
    open_link(client, created)
    _expire(owner, worker, "expected_dates", "session_id", created["session"]["id"])
    attempt = client.post("/applicant/attempts").json()["attempt_id"]
    for kind in client.get("/applicant/session").json()["photos_needed"]:
        assert put(client, attempt, kind).status_code == 200
    assert client.post(f"/applicant/attempts/{attempt}/submitted").status_code == 200
    assert view(client, t, created["session"]["id"])["state"] == "expired"


def test_erasing_and_closing_happen_together(client, case, worker, owner, monkeypatch):
    from vv import evidence
    with monkeypatch.context() as m:
        m.setattr("vv.by_hand.close_unanswerable", lambda *a, **kw: (_ for _ in ()).throw(OSError("stopped")))
        owner.execute("UPDATE evidence SET expires_at = now() - interval '1 second' WHERE session_id = %s", (case[1],))
        with pytest.raises(OSError):
            evidence.expire(worker.db, worker.store)
    assert owner.execute("SELECT count(*) AS n FROM evidence WHERE session_id = %s AND deleted_at IS NOT NULL",
                         (case[1],)).fetchone()["n"] == 0
    drain(worker, 1)
    assert view(client, *case)["state"] == "expired"


@pytest.mark.parametrize("who", ["deletion", "expiry"])
def test_an_answer_never_blocks_deletion_or_expiry(client, make_tenant, worker, owner, who):
    """The review waits for the session, not the other way round: whoever comes second gets a plain answer."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from vv import review
    from vv.by_hand import close_unanswerable
    from vv.errors import ApiError
    t = make_tenant(policy=BY_HAND_POLICY)
    r, st = Reviewer(client, t), client.app.state.vv
    with ThreadPoolExecutor(2) as pool:
        for i in range(12):
            created = start(client, t, ref=f"answer-{i}")
            sid = created["session"]["id"]
            open_link(client, created)
            send(client)
            r.claim(sid)
            r.look()
            member = owner.execute("SELECT assignee FROM reviews WHERE session_id = %s", (sid,)).fetchone()["assignee"]
            revision = view(client, t, sid)["revision"]

            def answer(i=i, member=member, revision=revision):
                time.sleep((i % 6) * 0.001)
                try:
                    with st.db.tenant_tx(t.id) as conn:
                        review.answer_by_hand(conn, t.id, r.review["id"], member, {
                            "expected_revision": revision, "lock_version": r.review["lock_version"], "answers": YES,
                            "outcome": "approved", "reason": "Looked at every photo"},
                            data_key=st.settings.data_key, request_id="req_race")
                    return "answered"
                except ApiError as exc:
                    return exc.code

            def other(i=i, sid=sid):
                if who == "deletion":
                    return client.post("/v1/deletions", headers={**t.headers, **idem()}, json={
                        "subject_id": f"answer-{i}", "reason": "Erasure",
                        "controller_authorisation_reference": "C-1"}).status_code
                with worker.db.tenant_tx(t.id) as conn:
                    close_unanswerable(conn, t.id, sid, deleted=True)
                return 202
            first, second = pool.submit(answer), pool.submit(other)
            assert second.result() == 202
            assert first.result() in ("answered", "revision.stale", "lease_required", "evidence_unavailable")
    r.b.__exit__(None, None, None)


def test_a_large_png_is_not_mistaken_for_a_trap():
    import os

    from vv import photos
    noisy = Image.frombytes("RGB", (1700, 1600), os.urandom(1700 * 1600 * 3))
    out = io.BytesIO()
    noisy.save(out, "PNG")
    assert out.getvalue().count(b"\xff\xda") > 64
    assert photos.clean(out.getvalue()).startswith(b"\xff\xd8")
