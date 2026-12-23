import os

import mongomock
import pymongo
import pytest

# Set TEST_MONGODB_URI to run these against a real, disposable MongoDB server.
REAL_SERVER = os.environ.get("TEST_MONGODB_URI")
os.environ["MONGODB_URI"] = REAL_SERVER or "mongodb://test"
os.environ["MONGODB_DB"] = "healthai_tests"
os.environ["RATELIMIT_STORAGE_URI"] = "memory://"
os.environ["ADMIN_EMAIL"] = "owner@example.com"
os.environ["ADMIN_PASSWORD"] = "a-long-admin-password"
if not REAL_SERVER:
    pymongo.MongoClient = lambda *a, **k: mongomock.MongoClient()

import app as backend  # noqa: E402

HIGH = dict(age="52", gender="male", bmi="33.2", glucose="210", blood_pressure="150", family_history="1")


@pytest.fixture
def client():
    for name in ("users", "predictions", "sessions", "doctors"):
        backend.db[name].delete_many({})
    backend.limiter.reset()
    return backend.app.test_client()


def sign_in(client, email="p@example.com", **extra):
    body = {"email": email, "password": "password1", **extra}
    assert client.post("/register", json=body).status_code == 200
    res = client.post("/login", json=body)
    assert res.status_code == 200, res.json
    return {"Authorization": "Bearer " + res.json["token"]}


def owner(client):
    res = client.post("/admin/login", json={"email": "owner@example.com", "password": "a-long-admin-password"})
    assert res.status_code == 200, res.json
    return {"Authorization": "Bearer " + res.json["token"]}


def approve(client, email="d@example.com"):
    res = client.post("/admin/doctors", json={"name": "Dr D", "email": email}, headers=owner(client))
    assert res.status_code == 201, res.json
    return res.json["doctor"]["doctor_id"]


def doctor(client):
    return sign_in(client, "d@example.com", role="doctor", doctorId=approve(client))


def test_high_risk_is_reported_as_high_everywhere(client):
    patient, doc = sign_in(client), doctor(client)
    assert client.post("/predict", json=HIGH, headers=patient).json["prediction"] == "very high"
    assert client.get("/logs", headers=patient).json["logs"][0]["prediction"] == "very high"
    summary = client.get("/admin-summary", headers=doc).json["summary"]
    assert (summary["high_risk_cases"], summary["total_users"]) == (1, 1)
    report = client.get("/download?type=csv", headers=doc).text
    assert "Very high Risk" in report and ",male," in report
    assert client.get("/download?type=pdf", headers=doc).data.startswith(b"%PDF")


def test_only_approved_doctors_can_register(client):
    doctor_id = approve(client)
    body = {"email": "d@example.com", "password": "password1", "role": "doctor", "doctorId": doctor_id}
    for wrong in ({"doctorId": "DR-AAAAAAAA"}, {"doctorId": ""}, {"email": "other@example.com"}):
        assert client.post("/register", json={**body, **wrong}).status_code == 403
    assert client.post("/register", json={**body, "role": "admin"}).status_code == 400
    assert client.post("/register", json={**body, "role": "user"}).status_code == 400  # reserved email
    assert client.post("/register", json=body).status_code == 200
    assert client.post("/register", json={**body, "password": "attacker1"}).status_code == 403  # single use


def test_doctor_login_needs_all_three(client):
    doctor_id = approve(client)
    body = {"email": "d@example.com", "password": "password1", "role": "doctor", "doctorId": doctor_id}
    client.post("/register", json=body)
    messages = set()
    for wrong in ({"email": "x@example.com"}, {"password": "password2"}, {"doctorId": "DR-AAAAAAAA"},
                  {"doctorId": ""}, {"role": "user"}):
        res = client.post("/login", json={**body, **wrong})
        assert res.status_code == 401
        messages.add(res.json["message"])
    assert len(messages) == 1  # never says which part was wrong
    assert client.post("/login", json={**body, "doctorId": doctor_id.lower()}).status_code == 200


def test_another_doctors_id_does_not_work(client):
    doctor(client)
    other = approve(client, "e@example.com")
    body = {"email": "d@example.com", "password": "password1", "role": "doctor", "doctorId": other}
    assert client.post("/login", json=body).status_code == 401


def test_block_and_new_id_end_access(client):
    headers, admin = doctor(client), owner(client)
    assert client.get("/all-records", headers=headers).status_code == 200
    client.post("/admin/doctors/block", json={"email": "d@example.com"}, headers=admin)
    assert client.get("/all-records", headers=headers).status_code == 401
    res = client.post("/admin/doctors/new-id", json={"email": "d@example.com"}, headers=admin)
    body = {"email": "d@example.com", "password": "password1", "role": "doctor",
            "doctorId": res.json["doctor"]["doctor_id"]}
    assert client.post("/login", json=body).status_code == 401  # must register again first
    body["password"] = "new-password"
    assert client.post("/register", json=body).status_code == 200
    assert client.post("/login", json=body).status_code == 200


def test_legacy_self_registered_doctor_is_locked_out(client):
    backend.users_collection.insert_one({
        "email": "old@example.com", "role": "doctor", "work_id": "W1", "token": "old-token",
        "password": backend.generate_password_hash("password1")})
    body = {"email": "old@example.com", "password": "password1", "role": "doctor", "doctorId": "W1"}
    assert client.post("/login", json=body).status_code == 401
    assert client.get("/all-records", headers={"Authorization": "Bearer old-token"}).status_code == 401
    body["doctorId"] = approve(client, "old@example.com")
    assert client.post("/login", json=body).status_code == 401
    assert client.post("/register", json={**body, "password": "password2"}).status_code == 200


def test_only_the_owner_can_manage_doctors(client, monkeypatch):
    patient, doc, admin = sign_in(client), doctor(client), owner(client)
    for headers, status in ((patient, 403), (doc, 403), ({}, 401)):
        assert client.get("/admin/doctors", headers=headers).status_code == status
        for path in ("", "/block", "/new-id"):
            assert client.post("/admin/doctors" + path, json={"name": "x", "email": "x@example.com"},
                               headers=headers).status_code == status
    assert client.get("/all-records", headers=admin).status_code == 403
    assert len(client.get("/admin/doctors", headers=admin).json["doctors"]) == 1
    monkeypatch.setenv("ADMIN_PASSWORD", "another-long-password")
    assert client.get("/admin/doctors", headers=admin).status_code == 401


def test_admin_is_closed_without_a_strong_password(client, monkeypatch):
    for password in ("", "short"):
        monkeypatch.setenv("ADMIN_PASSWORD", password)
        res = client.post("/admin/login", json={"email": "owner@example.com", "password": password})
        assert res.status_code == 503


def test_records_are_paged_and_searchable(client):
    doc = doctor(client)
    backend.predictions_collection.insert_many(
        [{"email": f"p{i}@example.com", "prediction": "low", "timestamp": backend.now()} for i in range(30)])
    first, second = (client.get(f"/all-records?page={n}", headers=doc).json for n in (1, 2))
    assert (len(first["records"]), first["has_more"]) == (25, True)
    assert (len(second["records"]), second["has_more"]) == (5, False)
    assert len({r["email"] for r in first["records"] + second["records"]}) == 30
    assert len(client.get("/all-records?q=P7@", headers=doc).json["records"]) == 1
    assert client.get("/all-records?q=.*", headers=doc).json["records"] == []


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
