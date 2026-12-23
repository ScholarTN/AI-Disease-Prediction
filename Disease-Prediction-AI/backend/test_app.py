import os

import mongomock
import pymongo
import pytest

os.environ["MONGODB_URI"] = "mongodb://test"
os.environ["DOCTOR_INVITE_CODE"] = "invite"
pymongo.MongoClient = lambda *a, **k: mongomock.MongoClient()

import app as backend  # noqa: E402

HIGH = dict(age="52", gender="male", bmi="33.2", glucose="210", blood_pressure="150", family_history="1")


@pytest.fixture
def client():
    for name in ("users", "predictions", "sessions"):
        backend.db[name].delete_many({})
    backend.limiter.reset()
    return backend.app.test_client()


def sign_in(client, email="p@example.com", **extra):
    body = {"email": email, "password": "password1", **extra}
    assert client.post("/register", json=body).status_code == 200
    res = client.post("/login", json=body)
    assert res.status_code == 200, res.json
    return {"Authorization": "Bearer " + res.json["token"]}


def doctor(client):
    return sign_in(client, "d@example.com", role="doctor", workId="W1", inviteCode="invite")


def test_high_risk_is_reported_as_high_everywhere(client):
    patient, doc = sign_in(client), doctor(client)
    assert client.post("/predict", json=HIGH, headers=patient).json["prediction"] == "very high"
    assert client.get("/logs", headers=patient).json["logs"][0]["prediction"] == "very high"
    summary = client.get("/admin-summary", headers=doc).json["summary"]
    assert (summary["high_risk_cases"], summary["total_users"]) == (1, 1)
    report = client.get("/download?type=csv", headers=doc).text
    assert "Very high Risk" in report and ",male," in report
    assert client.get("/download?type=pdf", headers=doc).data.startswith(b"%PDF")


def test_doctor_signup_needs_invite(client):
    for invite in ({}, {"inviteCode": "wrong"}):
        body = dict(email="x@example.com", password="password1", role="doctor", workId="F", **invite)
        assert client.post("/register", json=body).status_code == 403


def test_doctor_login_needs_work_id(client):
    doctor(client)
    res = client.post("/login", json={"email": "d@example.com", "password": "password1"})
    assert res.status_code == 401


def test_unverified_legacy_doctor_is_blocked(client):
    headers = doctor(client)
    backend.users_collection.update_one({"role": "doctor"}, {"$unset": {"verified": ""}})
    assert client.get("/all-records", headers=headers).status_code == 403


def test_patients_cannot_read_doctor_routes(client):
    headers = sign_in(client)
    for path in ("/all-records", "/admin-summary", "/download"):
        assert client.get(path, headers=headers).status_code == 403
        assert client.get(path).status_code == 401


def test_operator_injection_is_rejected(client):
    sign_in(client)
    assert client.post("/login", json={"email": {"$ne": ""}, "password": "password1"}).status_code == 400


def test_bad_registrations(client):
    for email, password in (("<img src=x onerror=alert(1)>", "password1"), ("a@example.com", "short")):
        assert client.post("/register", json={"email": email, "password": password}).status_code == 400


@pytest.mark.parametrize("field,value", [("glucose", "nan"), ("glucose", "-5"), ("age", "abc"), ("bmi", ""),
                                         ("gender", ""), ("family_history", "")])
def test_bad_measurements(client, field, value):
    assert client.post("/predict", json={**HIGH, field: value}, headers=sign_in(client)).status_code == 400


def test_logout_and_expiry_end_the_session(client):
    headers = sign_in(client)
    client.post("/logout", headers=headers)
    assert client.get("/logs", headers=headers).status_code == 401
    token = client.post("/login", json={"email": "p@example.com", "password": "password1"}).json["token"]
    backend.sessions_collection.update_many({}, {"$set": {"expires_at": backend.now()}})
    assert client.get("/logs", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_login_is_rate_limited(client):
    codes = [client.post("/login", json={"email": "p@example.com", "password": "x"}).status_code for _ in range(11)]
    assert codes[9] == 401 and codes[10] == 429


def test_delete_account_removes_everything(client):
    headers = sign_in(client)
    client.post("/predict", json=HIGH, headers=headers)
    assert client.delete("/account", headers=headers).status_code == 200
    assert all(backend.db[n].count_documents({}) == 0 for n in ("users", "predictions", "sessions"))
