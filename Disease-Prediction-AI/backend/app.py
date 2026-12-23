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

import click
from flask import Flask, g, jsonify, make_response, request
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from report_generator import generate_pdf
from suggestions import generate_suggestion

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
SESSION_DAYS = 7
MIN_PASSWORD_LENGTH = 8
HIGH_RISK = ["high", "very high"]
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")

# Origins the Capacitor app runs from (Android, iOS), plus local development.
DEFAULT_ORIGINS = "https://localhost,capacitor://localhost,http://127.0.0.1:5051,http://localhost:5051"

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
CORS(app, origins=os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(","))
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")

mongo_uri = os.environ.get("MONGODB_URI")
if not mongo_uri:
    raise RuntimeError("Set the MONGODB_URI environment variable (see .env.example)")
db = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)[os.environ.get("MONGODB_DB", "Diabetes_App")]
users_collection = db["users"]
predictions_collection = db["predictions"]
sessions_collection = db["sessions"]

try:
    sessions_collection.create_index("expires_at", expireAfterSeconds=0)
    sessions_collection.create_index("token_hash")
    users_collection.create_index("email", unique=True)
except PyMongoError as e:
    app.logger.warning("Could not create indexes: %s", e)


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


def require_auth(role=None):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            token = header[7:] if header.startswith("Bearer ") else ""
            session = token and sessions_collection.find_one(
                {"token_hash": hash_token(token), "expires_at": {"$gt": now()}})
            user = session and users_collection.find_one({"email": session["email"]})
            if not user:
                raise ApiError("Please log in again", 401)
            if role and user["role"] != role:
                raise ApiError("Unauthorized", 403)
            if user["role"] == "doctor" and not user.get("verified"):
                raise ApiError("This doctor account has not been verified", 403)
            g.user, g.token_hash = user, session["token_hash"]
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/health")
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

    user = {"email": email, "role": role, "created_at": now()}
    if role == "doctor":
        # Doctors can read every patient's records, so sign-up needs a code from the owner.
        expected = os.environ.get("DOCTOR_INVITE_CODE", "")
        invite = text(data, "inviteCode")
        if not expected or not hmac.compare_digest(invite.encode(), expected.encode()):
            raise ApiError("Invalid doctor invite code", 403)
        work_id = text(data, "workId").strip()
        if not work_id:
            raise ApiError("Work ID is required for doctors")
        if users_collection.find_one({"work_id": work_id}):
            raise ApiError("Work ID already registered")
        user.update(work_id=work_id, verified=True)

    if find_user(email):
        raise ApiError("User already exists")
    user["password"] = generate_password_hash(password)
    try:
        users_collection.insert_one(user)
    except DuplicateKeyError:
        raise ApiError("User already exists")
    return jsonify({"status": "success", "message": "User registered successfully"})


def login_key():
    data = request.get_json(silent=True)
    email = data.get("email") if isinstance(data, dict) else ""
    return "login:" + str(email).strip().lower()[:200]


@app.post("/login")
@limiter.limit("10 per 15 minutes", key_func=login_key)
def login():
    data = json_body()
    user = find_user(text(data, "email").strip())
    # One message for every failure, so the form does not reveal who has an account.
    if not user or not check_password_hash(user["password"], text(data, "password")):
        raise ApiError("Incorrect email or password", 401)
    if text(data, "role") == "doctor" and user["role"] != "doctor":
        raise ApiError("Please use the patient portal", 403)
    if user["role"] == "doctor":
        if not user.get("verified"):
            raise ApiError("This doctor account has not been verified", 403)
        if text(data, "workId").strip() != user.get("work_id"):
            raise ApiError("Please log in through the doctor portal with your work ID", 401)

    token = secrets.token_urlsafe(32)
    sessions_collection.insert_one({
        "token_hash": hash_token(token),
        "email": user["email"],
        "expires_at": now() + timedelta(days=SESSION_DAYS),
    })
    # Older versions stored a permanent plain-text token on the user; drop it.
    users_collection.update_one(
        {"_id": user["_id"]}, {"$set": {"last_login": now()}, "$unset": {"token": ""}})
    return jsonify({"status": "success", "token": token, "role": user["role"],
                    "email": user["email"], "message": "Login successful"})


@app.post("/logout")
@require_auth()
def logout():
    sessions_collection.delete_one({"token_hash": g.token_hash})
    return jsonify({"status": "success"})


@app.delete("/account")
@require_auth()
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
@require_auth()
def logs():
    found = predictions_collection.find({"email": g.user["email"]}, {"_id": 0, "email": 0})
    return jsonify({"status": "success", "logs": list(found.sort("timestamp", -1).limit(10))})


@app.get("/all-records")
@require_auth("doctor")
def all_records():
    found = predictions_collection.find({}, {"_id": 0})
    return jsonify({"status": "success", "records": list(found.sort("timestamp", -1).limit(50))})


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
    rows = []
    for record in predictions_collection.find({}, {"_id": 0}).sort("timestamp", -1):
        row = {f: record.get(f, "") for f in fields}
        row["family_history"] = "Yes" if row["family_history"] else "No"
        row["prediction"] = risk_label(row["prediction"])
        if isinstance(row["timestamp"], datetime):
            row["timestamp"] = row["timestamp"].strftime("%Y-%m-%d %H:%M:%S UTC")
        rows.append(row)
    if not rows:
        raise ApiError("No records found", 404)

    if report_type == "pdf":
        response = make_response(generate_pdf(rows))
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


@app.cli.command("verify-doctor")
@click.argument("email")
def verify_doctor(email):
    """Approve a doctor account that was created before invite codes existed."""
    result = users_collection.update_one({"email": email, "role": "doctor"}, {"$set": {"verified": True}})
    click.echo("Verified" if result.matched_count else "No doctor account with that email")


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5050)))
