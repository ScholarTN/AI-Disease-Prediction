"""HealthAI API. Also serves the web app in ../frontend, so one deploy covers both."""
import csv
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from io import StringIO

from flask import Flask, g, jsonify, make_response, request
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from pymongo import DESCENDING, MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from report_generator import generate_pdf
from suggestions import generate_suggestion

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
SESSION_DAYS = 7
ADMIN_SESSION_HOURS = 12
MIN_ADMIN_PASSWORD_LENGTH = 16
PAGE_SIZE = 25
PDF_LIMIT = 500
DOCTOR_ID_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no look-alikes such as 0/O or 1/I/L
MIN_PASSWORD_LENGTH = 8
HIGH_RISK = ["high", "very high"]
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")

# Origins the Capacitor app runs from (Android, iOS), plus local development.
DEFAULT_ORIGINS = "https://localhost,capacitor://localhost,http://127.0.0.1:5051,http://localhost:5051"

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
CORS(app, origins=os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(","))

mongo_uri = os.environ.get("MONGODB_URI")
if not mongo_uri:
    raise RuntimeError("Set the MONGODB_URI environment variable (see .env.example)")


def client_ip():
    # Render's edge sets this header itself, so visitors cannot forge it there.
    # Elsewhere it is ignored because nothing guarantees who set it.
    forwarded = request.headers.get("CF-Connecting-IP") if os.environ.get("RENDER") else None
    return forwarded or get_remote_address()


# Counters live in MongoDB so that every worker and server shares them.
limiter = Limiter(client_ip, app=app, default_limits=["300 per minute"],
                  storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", mongo_uri),
                  in_memory_fallback_enabled=True)

db = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)[os.environ.get("MONGODB_DB", "Diabetes_App")]
users_collection = db["users"]
predictions_collection = db["predictions"]
sessions_collection = db["sessions"]
# Doctors the owner has approved. Nobody else can sign up or log in as a doctor.
doctors_collection = db["doctors"]

for collection, keys, options in (
    (sessions_collection, "expires_at", {"expireAfterSeconds": 0}),
    (sessions_collection, "token_hash", {}),
    (users_collection, "email", {"unique": True}),
    (doctors_collection, "email", {"unique": True}),
    (doctors_collection, "doctor_id", {"unique": True}),
    (predictions_collection, [("email", 1), ("timestamp", DESCENDING)], {}),
    (predictions_collection, [("timestamp", DESCENDING), ("_id", DESCENDING)], {}),
    (predictions_collection, "prediction", {}),
):
    try:
        collection.create_index(keys, **options)
    except PyMongoError as e:
        app.logger.warning("Could not create index on %s: %s", collection.name, e)


class ApiError(Exception):
    def __init__(self, message, status=400):
        self.message, self.status = message, status


@app.errorhandler(ApiError)
def handle_api_error(e):
    return jsonify({"status": "error", "message": e.message}), e.status


@app.errorhandler(HTTPException)
def handle_http_error(e):
    message = "Too many attempts. Please wait and try again." if e.code == 429 else e.description
    return jsonify({"status": "error", "message": message}), e.code


@app.errorhandler(Exception)
def handle_unexpected(e):
    app.logger.exception("Unhandled error")  # details stay in the server log
    return jsonify({"status": "error", "message": "Something went wrong. Please try again."}), 500


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Invalid request")
    return data


def text(data, key, max_length=200):
    """Return a string field. Rejecting non-strings blocks MongoDB operator injection."""
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > max_length:
        raise ApiError(f"Invalid {key}")
    return value


def number(data, key, low, high, required=True):
    value = data.get(key)
    if value in (None, "") or (not required and value in (0, "0")):
        if required:
            raise ApiError(f"Missing required field: {key}")
        return 0.0
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{key} must be a number")
    if not low <= value <= high:  # also rejects NaN
        raise ApiError(f"{key} must be between {low} and {high}")
    return value


def find_user(email):
    # Accounts created before emails were lower-cased may contain capitals.
    return users_collection.find_one({"email": {"$in": [email, email.lower()]}})


def normalize_doctor_id(value):
    return value.strip().upper()


def new_doctor_id():
    return "DR-" + "".join(secrets.choice(DOCTOR_ID_ALPHABET) for _ in range(8))


def admin_credentials():
    """The owner's login comes from the server settings, never from the database."""
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not email or len(password) < MIN_ADMIN_PASSWORD_LENGTH:
        return None, None
    return email, password


def start_session(email, role, lifetime, **extra):
    token = secrets.token_urlsafe(32)
    sessions_collection.insert_one({"token_hash": hash_token(token), "email": email, "role": role,
                                    "expires_at": now() + lifetime, **extra})
    return token


def session_user(session):
    """Return the account behind a session, or None if it may no longer be used."""
    if session["role"] == "admin":
        email, password = admin_credentials()
        # Changing ADMIN_PASSWORD ends every existing admin session.
        valid = password and hmac.compare_digest(session["password_hash"], hash_token(password))
        return {"email": email, "role": "admin"} if valid else None
    user = users_collection.find_one({"email": session["email"], "role": session["role"]})
    if user and user["role"] == "doctor" and not doctors_collection.find_one(
            {"email": user["email"].lower(), "active": True, "registered": True}):
        return None
    return user


def require_auth(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            token = header[7:] if header.startswith("Bearer ") else ""
            session = token and sessions_collection.find_one(
                {"token_hash": hash_token(token), "expires_at": {"$gt": now()}, "role": {"$exists": True}})
            user = session_user(session) if session else None
            if not user:
                raise ApiError("Please log in again", 401)
            if roles and user["role"] not in roles:
                raise ApiError("Unauthorized", 403)
            g.user, g.token_hash = user, session["token_hash"]
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/admin")
def admin_page():
    return app.send_static_file("admin.html")


@app.get("/health")
@limiter.exempt
def health():
    return jsonify({"status": "ok"})


@app.post("/register")
@limiter.limit("60 per hour")
def register():
    data = json_body()
    email = text(data, "email").strip().lower()
    password = text(data, "password")
    role = text(data, "role") or "user"

    if not EMAIL_RE.match(email):
        raise ApiError("Please enter a valid email address")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ApiError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    if role not in ("user", "doctor"):
        raise ApiError("Invalid role")

    existing = find_user(email)
    account = {"email": email, "role": role, "created_at": now(),
               "password": generate_password_hash(password)}
    if role == "doctor":
        register_doctor(account, existing, normalize_doctor_id(text(data, "doctorId")))
    else:
        if existing:
            raise ApiError("User already exists")
        if doctors_collection.find_one({"email": email}):
            raise ApiError("This email is reserved for a doctor. Please use the Doctor Portal.")
        try:
            users_collection.insert_one(account)
        except DuplicateKeyError:
            raise ApiError("User already exists")
    return jsonify({"status": "success", "message": "User registered successfully"})


def register_doctor(account, existing, doctor_id):
    refused = ApiError("These details do not match an approved doctor. Please contact the administrator.", 403)
    if existing and existing["role"] != "doctor":
        raise refused
    # Claimed in one step, so an ID can only ever be used once.
    match = {"email": account["email"], "doctor_id": doctor_id, "active": True}
    if not doctors_collection.find_one_and_update({**match, "registered": False}, {"$set": {"registered": True}}):
        raise refused
    try:
        if existing:  # signing up again after the owner issued a new ID
            users_collection.replace_one({"_id": existing["_id"]}, account)
        else:
            users_collection.insert_one(account)
    except PyMongoError:
        doctors_collection.update_one(match, {"$set": {"registered": False}})
        raise


def login_key():
    data = request.get_json(silent=True)
    email = data.get("email") if isinstance(data, dict) else ""
    return "login:" + str(email).strip().lower()[:200]


@app.post("/login")
@limiter.limit("10 per 15 minutes", key_func=login_key)
def login():
    data = json_body()
    user = find_user(text(data, "email").strip())
    valid = user and check_password_hash(user["password"], text(data, "password"))
    if valid and user["role"] == "doctor":
        # Email, password and doctor ID must all match an approved doctor.
        valid = text(data, "role") == "doctor" and doctors_collection.find_one({
            "email": user["email"].lower(), "doctor_id": normalize_doctor_id(text(data, "doctorId")),
            "active": True, "registered": True})
    elif valid:
        valid = text(data, "role") != "doctor"
    # One message for every failure, so the form does not reveal which part was wrong.
    if not valid:
        raise ApiError("Those details are not correct. Doctors must use the Doctor Portal and "
                       "their doctor ID.", 401)

    token = start_session(user["email"], user["role"], timedelta(days=SESSION_DAYS))
    # Older versions stored a permanent plain-text token on the user; drop it.
    users_collection.update_one(
        {"_id": user["_id"]}, {"$set": {"last_login": now()}, "$unset": {"token": ""}})
    return jsonify({"status": "success", "token": token, "role": user["role"],
                    "email": user["email"], "message": "Login successful"})


@app.post("/admin/login")
@limiter.limit("10 per 15 minutes")
def admin_login():
    data = json_body()
    email, password = admin_credentials()
    if not email:
        raise ApiError(f"Admin access is not set up. Set ADMIN_EMAIL and an ADMIN_PASSWORD of at least "
                       f"{MIN_ADMIN_PASSWORD_LENGTH} characters on the server.", 503)
    email_ok = hmac.compare_digest(text(data, "email").strip().lower().encode(), email.encode())
    password_ok = hmac.compare_digest(text(data, "password").encode(), password.encode())
    if not (email_ok and password_ok):
        raise ApiError("Incorrect email or password", 401)
    token = start_session(email, "admin", timedelta(hours=ADMIN_SESSION_HOURS),
                          password_hash=hash_token(password))
    return jsonify({"status": "success", "token": token})


@app.get("/admin/doctors")
@require_auth("admin")
def list_doctors():
    doctors = list(doctors_collection.find({}, {"_id": 0}).sort("name", 1))
    logins = {u["email"].lower(): u.get("last_login") for u in users_collection.find({"role": "doctor"})}
    for doctor in doctors:
        doctor["last_login"] = logins.get(doctor["email"]) if doctor["registered"] else None
    return jsonify({"status": "success", "doctors": doctors})


@app.post("/admin/doctors")
@require_auth("admin")
def add_doctor():
    data = json_body()
    name = text(data, "name").strip()
    email = text(data, "email").strip().lower()
    if not name:
        raise ApiError("Please enter the doctor's name")
    if not EMAIL_RE.match(email):
        raise ApiError("Please enter a valid email address")
    existing = find_user(email)
    if existing and existing["role"] != "doctor":
        raise ApiError("That email already has a patient account. Use a different one for the doctor.")
    doctor = {"name": name, "email": email, "doctor_id": new_doctor_id(), "active": True,
              "registered": False, "created_at": now()}
    try:
        doctors_collection.insert_one(doctor)
    except DuplicateKeyError:
        raise ApiError("That doctor is already on your list")
    doctor.pop("_id")
    return jsonify({"status": "success", "doctor": doctor}), 201


def change_doctor(changes):
    email = text(json_body(), "email").strip().lower()
    doctor = doctors_collection.find_one_and_update(
        {"email": email}, {"$set": changes}, {"_id": 0}, return_document=ReturnDocument.AFTER)
    if not doctor:
        raise ApiError("Doctor not found", 404)
    user = find_user(email)
    if user:
        sessions_collection.delete_many({"email": user["email"], "role": "doctor"})
    return jsonify({"status": "success", "doctor": doctor})


@app.post("/admin/doctors/block")
@require_auth("admin")
def block_doctor():
    return change_doctor({"active": False})


@app.post("/admin/doctors/new-id")
@require_auth("admin")
def reissue_doctor():
    """Give a fresh ID. The doctor signs up again with it, which also resets a lost password."""
    return change_doctor({"doctor_id": new_doctor_id(), "active": True, "registered": False})


@app.post("/logout")
@require_auth()
def logout():
    sessions_collection.delete_one({"token_hash": g.token_hash})
    return jsonify({"status": "success"})


@app.delete("/account")
@require_auth("user")
def delete_account():
    email = g.user["email"]
    predictions_collection.delete_many({"email": email})
    sessions_collection.delete_many({"email": email})
    users_collection.delete_one({"email": email})
    return jsonify({"status": "success", "message": "Your account and records were deleted"})


def calculate_risk(d):
    """Rule-based points score. It is not a probability and not a medical diagnosis."""
    score = 5

    if d["glucose"] >= 200: score += 25
    elif d["glucose"] >= 140: score += 15
    elif d["glucose"] >= 100: score += 5

    if 18 <= d["age"] < 65:
        if d["bmi"] >= 30: score += 20
        elif d["bmi"] >= 25: score += 10
        elif d["bmi"] < 18.5: score += 5
    elif d["age"] >= 65:
        if d["bmi"] >= 27: score += 15
        elif d["bmi"] < 23: score += 5

    if d["blood_pressure"] >= 140: score += 20
    elif d["blood_pressure"] >= 130: score += 10
    elif d["blood_pressure"] >= 120: score += 5

    if d["family_history"]: score += 10
    if d["is_pregnant"]: score += 10
    if d["age"] > 45: score += 5

    if score >= 75: return score, "very high"
    if score >= 50: return score, "high"
    if score >= 25: return score, "medium"
    return score, "low"


@app.post("/predict")
@require_auth("user")
def predict():
    data = json_body()
    gender = text(data, "gender")
    if gender not in ("male", "female"):
        raise ApiError("Missing required field: gender")

    d = {
        "age": int(number(data, "age", 1, 120)),
        "gender": gender,
        "is_pregnant": int(number(data, "is_pregnant", 0, 1, False)) if gender == "female" else 0,
        "height": number(data, "height", 50, 250, False),
        "weight": number(data, "weight", 2, 400, False),
        "bmi": number(data, "bmi", 5, 100, False),
        "glucose": number(data, "glucose", 20, 1000),
        "blood_pressure": number(data, "blood_pressure", 40, 300),
        "family_history": int(number(data, "family_history", 0, 1)),
    }
    if not d["bmi"] and d["height"] and d["weight"]:
        d["bmi"] = round(d["weight"] / (d["height"] / 100) ** 2, 1)
    if not d["bmi"]:
        raise ApiError("Please provide BMI or height/weight")

    score, level = calculate_risk(d)
    suggestion = generate_suggestion(level, score, d["glucose"], d["bmi"], d["blood_pressure"],
                                     d["family_history"], d["is_pregnant"], d["age"])
    predictions_collection.insert_one({
        "email": g.user["email"], **d, "prediction": level, "risk_score": score,
        "suggestion": suggestion, "timestamp": now(),
    })
    return jsonify({"status": "success", "prediction": level, "risk_score": score,
                    "suggestion": suggestion, "bmi": d["bmi"]})


@app.get("/logs")
@require_auth("user")
def logs():
    found = predictions_collection.find({"email": g.user["email"]}, {"_id": 0, "email": 0})
    return jsonify({"status": "success", "logs": list(found.sort("timestamp", -1).limit(10))})


@app.get("/all-records")
@require_auth("doctor")
def all_records():
    page = request.args.get("page", 1, type=int)
    if not 1 <= page <= 10000:
        raise ApiError("Invalid page")
    search = request.args.get("q", "").strip()[:200]
    # Matching from the start of the email lets MongoDB use its index.
    query = {"$or": [{"email": {"$regex": "^" + re.escape(q)}} for q in {search, search.lower()}]} if search else {}
    # One extra row tells us whether there is another page.
    found = list(predictions_collection.find(query).sort([("timestamp", DESCENDING), ("_id", DESCENDING)])
                 .skip((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1))
    for record in found:
        record.pop("_id")
    return jsonify({"status": "success", "records": found[:PAGE_SIZE], "has_more": len(found) > PAGE_SIZE})


@app.get("/admin-summary")
@require_auth("doctor")
def admin_summary():
    total = predictions_collection.count_documents({})
    # Records from the first version stored 1 / 0 instead of a level name.
    high = predictions_collection.count_documents({"prediction": {"$in": HIGH_RISK + [1]}})
    return jsonify({"status": "success", "summary": {
        "total_users": users_collection.count_documents({"role": "user"}),
        "total_predictions": total,
        "high_risk_cases": high,
        "other_cases": total - high,
    }})


def risk_label(value):
    if isinstance(value, str):
        return value.capitalize() + " Risk"
    return "High Risk" if value == 1 else "Low Risk"


def csv_safe(value):
    """Stop spreadsheets from running a cell as a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in "=+-@\t\r" and value else value


@app.get("/download")
@require_auth("doctor")
def download():
    report_type = request.args.get("type", "csv")
    if report_type not in ("csv", "pdf"):
        raise ApiError("Invalid report type")

    fields = ["email", "age", "gender", "bmi", "glucose", "blood_pressure", "family_history",
              "prediction", "risk_score", "suggestion", "timestamp"]
    total = predictions_collection.count_documents({})
    records = predictions_collection.find({}, {"_id": 0}).sort("timestamp", -1)
    if report_type == "pdf":
        records = records.limit(PDF_LIMIT)  # one page each; the CSV has everything
    rows = []
    for record in records:
        row = {f: record.get(f, "") for f in fields}
        row["family_history"] = "Yes" if row["family_history"] else "No"
        row["prediction"] = risk_label(row["prediction"])
        if isinstance(row["timestamp"], datetime):
            row["timestamp"] = row["timestamp"].strftime("%Y-%m-%d %H:%M:%S UTC")
        rows.append(row)
    if not rows:
        raise ApiError("No records found", 404)

    if report_type == "pdf":
        response = make_response(generate_pdf(rows, total))
        response.headers["Content-Type"] = "application/pdf"
    else:
        output = StringIO()
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k: csv_safe(v) for k, v in row.items()} for row in rows)
        response = make_response(output.getvalue())
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = f"attachment; filename=diabetes_records.{report_type}"
    return response


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5050)))
