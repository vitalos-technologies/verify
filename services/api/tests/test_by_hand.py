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
    ("passport", ["document_front", "selfie"]), ("driving_licence", ["document_front", "document_back", "selfie"]),
    ("identity_card", ["document_front", "document_back", "selfie"])])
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


def test_photo_is_sealed_rewritten_and_replaceable(client, make_tenant, owner):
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
    assert old["deleted_at"] and not new["deleted_at"]
    assert not store.exists(old["storage_key"]) and store.exists(new["storage_key"])
    from vv.evidence import list_for_session
    with client.app.state.vv.db.tenant_tx(t.id) as conn:  # a reviewer sees only the photo that counts
        assert [i["id"] for i in list_for_session(conn, t.id, created["session"]["id"])] == [new["id"]]


@pytest.mark.parametrize("data,code", [
    (b"not a picture", "photo_invalid"), (b"\xff\xd8\xff\xe0broken", "photo_invalid"),
    (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "photo_invalid"), (picture(fmt="GIF"), "photo_invalid"),
    (picture(fmt="TIFF"), "photo_invalid"), (picture()[:-400], None), (picture(size=(200, 900)), "photo_too_small"),
    (picture(size=(6000, 5000)), "photo_too_large")])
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
    assert len(rows) == 2 and {r["kept"].days for r in rows} == {30}
    r = client.post("/v1/deletions", headers={**t.headers, **idem()}, json={
        "subject_id": "worker-ref-001", "reason": "Erasure", "controller_authorisation_reference": "C-1"})
    drain(worker, 2)
    assert not any(client.app.state.vv.store.exists(x["storage_key"]) for x in rows)
    state = client.get(f"/v1/deletions/{r.json()['id']}", headers=t.headers).json()
    assert state["pending_targets"] == ["backups"]  # no supplier to wait for


def test_nobody_can_answer_after_the_photos_expired(client, case, reviewer, worker, owner):
    reviewer.look()
    owner.execute("UPDATE evidence SET expires_at = now() - interval '1 second' WHERE session_id = %s", (case[1],))
    assert reviewer.answer().json()["code"] == "evidence_unavailable"
    drain(worker, 1)
    assert reviewer.answer().json()["code"] == "evidence_unavailable"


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
