"""ASAN SI MAAM - Teacher Consultation and Booking System for VSU Alangalang.

Plain Flask + Python sqlite3. No extra packages beyond Flask.
Run: python app.py, then open http://127.0.0.1:5000

New in this version:
- Change password page (any logged-in user) + admin password reset.
- Real email notifications (Gmail SMTP, optional, via env vars) with
  graceful fallback to in-app notifications when email is not set up.
- Teacher gender (Female/Male) with "Ma'am <FirstName>" / "Sir <FirstName>"
  greetings, teacher notes on approve/decline that students can always see.
- Program filter (BSIT / BEED / BSA / BSES / Other) + search on the
  teacher list.
- All user-facing text is in English.
- Automatic database migration: older databases get the new columns
  (teachers.gender, teachers.program, bookings.teacher_note) added
  without losing any existing data.
- Super admin user management: the admin panel lists every user
  (students, teachers, admins) with their details and can remove any
  student or teacher account, cleaning up all of their related rows.
  Admin accounts can never be removed.
- Super admin password comes from the ADMIN_PASSWORD environment
  variable (with a local-development fallback that prints a warning).
- Admin reports page with totals, per-program and per-teacher stats,
  bookings per month, and a CSV export.
- Calendar week view of bookings for students, teachers, and admin.
- One-time in-app reminders for consultations starting within 2 hours.
- Student ratings and feedback for finished consultations, with the
  teacher's average rating shown on the teacher list.
- Forgot password: email reset link when email is configured, or a
  reset request queue for the admin when it is not (free tier).
- Double-booking is rejected, and the booking form shows the
  teacher's already-booked times.
- Teacher profile photos (JPG/PNG, max 2 MB) with a default
  initial-letter avatar when no photo is set.
"""
import csv
import hashlib
import io
import os
import re
import secrets
import smtplib
import sqlite3
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage

from flask import (Flask, Response, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "asan-si-maam-dev-secret-change-me")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "consultease.db")

STATUS_LABELS = {
    "available": "Available",
    "in_class": "In Class",
    "busy": "Busy",
    "out": "Out",
}
STATUS_CLASS = {
    "available": "status-available",
    "in_class": "status-in-class",
    "busy": "status-busy",
    "out": "status-out",
}
PURPOSES = ["Ask a question", "Submit requirements", "Follow-up", "Others"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
        "Saturday", "Sunday"]
PROGRAMS = ["BSIT", "BEED", "BSA", "BSES", "Other"]
GENDERS = ["Female", "Male"]
# AI Admin's suggested default consultation hours (Mon-Fri, 1:00-4:00 PM)
DEFAULT_HOURS = {day: ("13:00", "16:00") for day in DAYS[:5]}
AUTO_DECLINE_REASON = ("Auto-declined by AI Admin: no response "
                       "within 24 hours")
ADMIN_USERNAME = "admin"
# The super admin password comes from the ADMIN_PASSWORD environment
# variable. The hardcoded value below is ONLY a fallback for running
# the app on your own PC while learning. On PythonAnywhere you MUST
# set ADMIN_PASSWORD in the Web tab > Environment variables, otherwise
# anyone who reads the code knows the admin password.
DEFAULT_ADMIN_PASSWORD = "admin123"
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
if ADMIN_PASSWORD == DEFAULT_ADMIN_PASSWORD:
    print("WARNING: ADMIN_PASSWORD is not set, so the default super "
          "admin password is in use. Set the ADMIN_PASSWORD environment "
          "variable before deploying (PythonAnywhere Web tab > "
          "Environment variables), then change the password from the "
          "Change Password page.")

# Teacher profile photos: JPG or PNG only, max 2 MB each. Files are
# saved under static/uploads/teachers/ with a random name (never the
# name the user uploaded), so nobody can overwrite another file or
# sneak in a dangerous file.
UPLOAD_FOLDER = os.path.join("static", "uploads", "teachers")
ALLOWED_PHOTO_EXTENSIONS = {"jpg", "jpeg", "png"}
MAX_PHOTO_SIZE = 2 * 1024 * 1024  # 2 MB


# ---------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        db_path = app.config.get("DATABASE", DEFAULT_DB)
        g.db = sqlite3.connect(db_path)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _ensure_column(db, table, column, ddl):
    """Add a column to an existing table if it is missing.

    This is what makes upgrades safe: a database created by an older
    version of the app gets the new columns added, and all existing
    data is kept.
    """
    cols = [r["name"] for r in
            db.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db():
    """Create tables if missing, migrate old databases, and seed admin."""
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL,
            student_number TEXT UNIQUE,
            employee_id TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER UNIQUE NOT NULL,
            department TEXT NOT NULL,
            office TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'out',
            verification_status TEXT NOT NULL DEFAULT 'verified',
            gender TEXT NOT NULL DEFAULT '',
            program TEXT NOT NULL DEFAULT 'Other',
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS consultation_hours (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            day TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id)
        );
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            time TEXT NOT NULL,
            purpose TEXT NOT NULL,
            message TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            decline_reason TEXT DEFAULT '',
            teacher_note TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (student_id) REFERENCES users(id),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id)
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS flagged_registrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            department TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER UNIQUE NOT NULL,
            student_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            stars INTEGER NOT NULL,
            comment TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (booking_id) REFERENCES bookings(id),
            FOREIGN KEY (student_id) REFERENCES users(id),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id)
        );
        CREATE TABLE IF NOT EXISTS reset_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            token_hash TEXT,
            expires_at TEXT,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS login_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            login_at TEXT NOT NULL,
            logout_at TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
    """)
    # --- Automatic migration for databases made by older versions ---
    _ensure_column(db, "teachers", "gender", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(db, "teachers", "program",
                   "TEXT NOT NULL DEFAULT 'Other'")
    _ensure_column(db, "bookings", "teacher_note", "TEXT DEFAULT ''")
    _ensure_column(db, "bookings", "reminder_sent",
                   "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(db, "teachers", "photo", "TEXT DEFAULT ''")
    db.commit()
    # Seed the one super admin account (only if it does not exist yet).
    row = db.execute("SELECT id FROM users WHERE email = ?",
                     (ADMIN_USERNAME,)).fetchone()
    if row is None:
        db.execute(
            "INSERT INTO users (name, email, password, role) "
            "VALUES (?, ?, ?, 'admin')",
            ("Super Admin", ADMIN_USERNAME,
             generate_password_hash(ADMIN_PASSWORD)))
        db.commit()


# ---------------------------------------------------------------- email
def send_email(to_email, subject, body):
    """Send one email via Gmail SMTP. Returns True on success.

    Configured ONLY through environment variables:
      MAIL_USERNAME - Gmail address (e.g. you@gmail.com)
      MAIL_PASSWORD - Gmail App Password (NOT your normal Gmail password)
      MAIL_FROM     - optional "From" address (defaults to MAIL_USERNAME)

    Returns False (and logs a warning) when email is not configured or
    sending fails. It NEVER raises, so a failed email can never crash
    a booking or any other request.
    """
    username = os.environ.get("MAIL_USERNAME", "").strip()
    password = os.environ.get("MAIL_PASSWORD", "").strip()
    if not username or not password or not to_email:
        return False
    try:
        msg = EmailMessage()
        msg["From"] = os.environ.get("MAIL_FROM", username).strip()
        msg["To"] = to_email
        msg["Subject"] = f"[ASAN SI MAAM] {subject}"
        msg.set_content(body)
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
            server.starttls()
            server.login(username, password)
            server.send_message(msg)
        return True
    except Exception as exc:  # noqa: BLE001 - email must never crash us
        app.logger.warning("Email to %s failed: %s", to_email, exc)
        return False


def notify_email(user_id, subject, body):
    """Email a user by id. Silently does nothing when not configured."""
    db = get_db()
    row = db.execute("SELECT email FROM users WHERE id = ?",
                     (user_id,)).fetchone()
    if row and row["email"] and "@" in row["email"]:
        send_email(row["email"], subject, body)


def email_configured():
    """True when the Gmail env vars are set (used by the UI note)."""
    return bool(os.environ.get("MAIL_USERNAME", "").strip()
                and os.environ.get("MAIL_PASSWORD", "").strip())


# ---------------------------------------------------------------- AI Admin
def verify_teacher_registration(email, employee_id):
    """AI Admin verification. Returns (True, '') or (False, reason).

    Checks: (1) VSU email, (2) employee ID format, (3) no duplicates.
    """
    email = (email or "").strip().lower()
    employee_id = (employee_id or "").strip()
    if not email.endswith("@vsu.edu.ph"):
        return False, "Email must be a VSU email address (@vsu.edu.ph)."
    if not re.fullmatch(r"[A-Za-z0-9-]{5,}", employee_id):
        return False, ("Employee ID is invalid. It must be at least 5 "
                       "characters and contain only letters, digits, "
                       "and hyphens.")
    db = get_db()
    dup = db.execute(
        "SELECT id FROM users WHERE email = ? OR employee_id = ?",
        (email, employee_id)).fetchone()
    if dup is not None:
        return False, ("An account with this email or employee ID "
                       "already exists.")
    return True, ""


def notify(user_id, message):
    db = get_db()
    db.execute(
        "INSERT INTO notifications (user_id, message, created_at) "
        "VALUES (?, ?, ?)",
        (user_id, message, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    db.commit()


def ai_admin_sweep():
    """AI Admin auto-decline sweep. Runs on every page load.

    Finds Pending bookings older than 24 hours, marks them Declined
    with the auto-decline reason, and notifies the student.
    """
    db = get_db()
    cutoff = (datetime.now() - timedelta(hours=24)).strftime(
        "%Y-%m-%d %H:%M:%S")
    old = db.execute(
        "SELECT id, student_id, teacher_id FROM bookings "
        "WHERE status = 'pending' AND created_at <= ?",
        (cutoff,)).fetchall()
    for booking in old:
        db.execute(
            "UPDATE bookings SET status = 'declined', decline_reason = ?, "
            "teacher_note = ? WHERE id = ?",
            (AUTO_DECLINE_REASON, AUTO_DECLINE_REASON, booking["id"]))
        teacher = db.execute(
            "SELECT u.name, t.gender FROM teachers t "
            "JOIN users u ON u.id = t.user_id "
            "WHERE t.id = ?", (booking["teacher_id"],)).fetchone()
        greeting = (teacher_greeting(teacher["name"], teacher["gender"])
                    if teacher else "the teacher")
        message = (f"Your booking with {greeting} was auto-declined by "
                   f"the AI Admin: no response within 24 hours. You can "
                   f"book with another teacher.")
        notify(booking["student_id"], message)
        notify_email(booking["student_id"], "Booking auto-declined",
                     message)
    if old:
        db.commit()


def reminder_sweep():
    """One-time in-app reminders for consultations starting soon.

    Runs on every page load, just like the auto-decline sweep. It
    finds Approved bookings that start within the next 2 hours and
    have not been reminded yet, sends one reminder notification to
    BOTH the student and the teacher, and marks the booking as
    reminded (bookings.reminder_sent) so it is never sent twice.
    No email and no background scheduler are needed — the first page
    load inside the 2-hour window triggers it.
    """
    db = get_db()
    now = datetime.now()
    soon = now + timedelta(hours=2)
    rows = db.execute(
        "SELECT b.id, b.student_id, b.date, b.time, "
        "u.name AS teacher_name, t.gender, t.user_id AS teacher_user_id, "
        "s.name AS student_name FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "JOIN users s ON s.id = b.student_id "
        "WHERE b.status = 'approved' AND b.reminder_sent = 0").fetchall()
    for row in rows:
        try:
            when = datetime.strptime(row["date"] + " " + row["time"],
                                     "%Y-%m-%d %H:%M")
        except ValueError:
            continue  # bad date/time stored; skip it, never crash
        if now < when <= soon:
            greeting = teacher_greeting(row["teacher_name"],
                                        row["gender"])
            notify(row["student_id"],
                   f"Reminder: your consultation with {greeting} "
                   f"starts at {row['time']} today ({row['date']}). "
                   f"See you there!")
            notify(row["teacher_user_id"],
                   f"Reminder: your consultation with "
                   f"{row['student_name']} starts at {row['time']} "
                   f"today ({row['date']}).")
            db.execute("UPDATE bookings SET reminder_sent = 1 WHERE id = ?",
                       (row["id"],))
    db.commit()


@app.before_request
def run_ai_admin_sweep():
    ai_admin_sweep()
    reminder_sweep()


# ---------------------------------------------------------------- helpers
def teacher_greeting(name, gender):
    """Return how a teacher is addressed: 'Ma'am Maria' / 'Sir Juan'.

    Uses the teacher's first name. When gender is unknown (teachers
    registered before this feature existed), falls back to the full name.
    """
    if not name:
        return ""
    first = name.split()[0]
    if gender == "Female":
        return f"Ma'am {first}"
    if gender == "Male":
        return f"Sir {first}"
    return name


def current_user():
    if "user_id" not in session:
        return None
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id = ?",
                      (session["user_id"],)).fetchone()


def login_required(role=None):
    def decorator(view):
        from functools import wraps

        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if user is None:
                flash("Please log in first.", "error")
                return redirect(url_for("login"))
            if role is not None and user["role"] != role:
                flash("You are not allowed to open that page.", "error")
                return redirect(url_for("dashboard"))
            return view(*args, **kwargs)

        return wrapped

    return decorator


def get_teacher_hours(teacher_id):
    """Return {day: (start, end)}.

    Falls back to the AI Admin's suggested default (Mon-Fri 13:00-16:00)
    when the teacher has not set any hours at all.
    """
    db = get_db()
    rows = db.execute(
        "SELECT day, start_time, end_time FROM consultation_hours "
        "WHERE teacher_id = ? ORDER BY id", (teacher_id,)).fetchall()
    if not rows:
        return dict(DEFAULT_HOURS)
    return {row["day"]: (row["start_time"], row["end_time"]) for row in rows}


def booking_datetime_passed(booking):
    try:
        when = datetime.strptime(booking["date"] + " " + booking["time"],
                                 "%Y-%m-%d %H:%M")
    except ValueError:
        return False
    return when < datetime.now()


def _photo_is_real_image(data, ext):
    """Check the file's first bytes (magic bytes).

    A real JPG starts with FF D8 FF, a real PNG with 89 50 4E 47.
    This stops someone from renaming a .exe to .jpg and uploading it.
    """
    if ext in ("jpg", "jpeg"):
        return data[:3] == b"\xff\xd8\xff"
    if ext == "png":
        return data[:4] == b"\x89PNG"
    return False


def read_teacher_photo(file_storage):
    """Read and validate an uploaded photo.

    Returns (data, ext, "") when the file is a real JPG/PNG within
    2 MB, or (None, "", error message) when it is not. Nothing is
    saved yet, so a registration that fails later leaves no file
    behind. Pass the returned data to save_photo_bytes() to save it.
    """
    if file_storage is None or not file_storage.filename:
        return None, "", ""
    name = file_storage.filename
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_PHOTO_EXTENSIONS:
        return None, "", "Photo must be a JPG or PNG file."
    data = file_storage.read()
    if len(data) > MAX_PHOTO_SIZE:
        return None, "", "Photo must be 2 MB or smaller."
    if not _photo_is_real_image(data, ext):
        return None, "", "That file is not a real JPG or PNG image."
    return data, ext, ""


def save_photo_bytes(data, ext):
    """Save already-validated photo bytes under a random name.

    The saved name is a uuid, never the name the user uploaded, so
    files can never overwrite each other. Returns the saved filename.
    """
    safe_name = uuid.uuid4().hex + "." + ext
    folder = os.path.join(BASE_DIR, UPLOAD_FOLDER)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, safe_name), "wb") as fh:
        fh.write(data)
    return safe_name


def delete_teacher_photo(filename):
    """Delete one saved photo file. Silently ignores missing files."""
    if not filename:
        return
    try:
        os.remove(os.path.join(BASE_DIR, UPLOAD_FOLDER, filename))
    except OSError:
        pass


def teacher_rating_summary(teacher_id):
    """Return (average stars rounded to 1 decimal, number of ratings).

    Returns (None, 0) when the teacher has no ratings yet.
    """
    db = get_db()
    row = db.execute(
        "SELECT AVG(stars) AS avg_stars, COUNT(*) AS c FROM ratings "
        "WHERE teacher_id = ?", (teacher_id,)).fetchone()
    if row is None or row["c"] == 0:
        return None, 0
    return round(row["avg_stars"], 1), row["c"]


def booking_is_rateable(booking):
    """A student may rate a booking once it is Done, or once its
    Approved time has already passed."""
    if booking["status"] == "done":
        return True
    return (booking["status"] == "approved"
            and booking_datetime_passed(booking))


@app.context_processor
def inject_common():
    user = current_user()
    unread = 0
    if user is not None:
        db = get_db()
        row = db.execute(
            "SELECT COUNT(*) AS c FROM notifications "
            "WHERE user_id = ? AND is_read = 0",
            (user["id"],)).fetchone()
        unread = row["c"]
    return {"unread_count": unread, "STATUS_LABELS": STATUS_LABELS,
            "STATUS_CLASS": STATUS_CLASS,
            "teacher_greeting": teacher_greeting, "PROGRAMS": PROGRAMS,
            "email_configured": email_configured()}

# ---------------------------------------------------------------- routes
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE email = ? OR student_number = ? "
            "OR employee_id = ?",
            (identifier, identifier, identifier)).fetchone()
        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["role"] = user["role"]
            session["name"] = user["name"]
            # Record the login time for the admin's login history page.
            db.execute(
                "INSERT INTO login_history (user_id, login_at) "
                "VALUES (?, ?)",
                (user["id"], datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            db.commit()
            flash(f"Hello, {user['name']}!", "success")
            if user["role"] == "admin":
                return redirect(url_for("admin_panel"))
            return redirect(url_for("dashboard"))
        flash("Incorrect login details. Please try again.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    # Close the user's most recent open login-history row. If they
    # just closed the browser without logging out, that row keeps
    # logout_at NULL — we never fake a logout time.
    user_id = session.get("user_id")
    if user_id is not None:
        db = get_db()
        open_row = db.execute(
            "SELECT id FROM login_history WHERE user_id = ? "
            "AND logout_at IS NULL ORDER BY login_at DESC, id DESC "
            "LIMIT 1", (user_id,)).fetchone()
        if open_row is not None:
            db.execute(
                "UPDATE login_history SET logout_at = ? WHERE id = ?",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 open_row["id"]))
            db.commit()
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


def _hash_token(token):
    """Hash a reset token the same way passwords are hashed in
    spirit: only the hash is stored, so a stolen database cannot be
    used to reset anyone's password."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Forgot password, with two paths (both are implemented):

    1. Email path — when Gmail is configured, the user gets a reset
       link by email. The link works for 1 hour and can be used once.
    2. Admin-assisted path — when email is NOT configured (this is
       the normal case on free PythonAnywhere, where outbound SMTP
       is blocked), the request is saved and shown in the Admin
       Panel, where the super admin sets a new temporary password.
    """
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE email = ? OR student_number = ? "
            "OR employee_id = ?",
            (identifier, identifier, identifier)).fetchone()
        if user is None:
            # Same message either way, so nobody can probe which
            # emails or IDs have an account.
            flash("If an account with that email or ID exists, a "
                  "password reset was requested.", "success")
            return render_template("forgot_password.html")
        if email_configured():
            # Retire any older unused email links for this user first.
            db.execute(
                "UPDATE reset_requests SET used = 1 WHERE user_id = ? "
                "AND token_hash IS NOT NULL AND used = 0",
                (user["id"],))
            token = secrets.token_urlsafe(32)
            expires = (datetime.now() + timedelta(hours=1)).strftime(
                "%Y-%m-%d %H:%M:%S")
            db.execute(
                "INSERT INTO reset_requests (user_id, email, token_hash, "
                "expires_at, used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (user["id"], user["email"], _hash_token(token), expires,
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            db.commit()
            link = url_for("reset_password_token", token=token,
                           _external=True)
            sent = send_email(
                user["email"], "Reset your ASAN SI MAAM password",
                f"Hello {user['name']},\n\nClick this link to reset your "
                f"ASAN SI MAAM password. It works for 1 hour and can be "
                f"used once:\n\n{link}\n\nIf you did not ask for this, "
                f"just ignore this email.")
            if sent:
                flash("We sent a password reset link to your email. It "
                      "expires in 1 hour.", "success")
                return render_template("forgot_password.html")
            # Email failed (for example SMTP blocked): fall through to
            # the admin-assisted request below.
        db.execute(
            "INSERT INTO reset_requests (user_id, email, token_hash, "
            "expires_at, used, created_at) VALUES (?, ?, NULL, NULL, "
            "0, ?)",
            (user["id"], user["email"],
             datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        db.commit()
        flash("Email is not set up, so your request was sent to the "
              "super admin. Please ask the admin to reset your password "
              "for you.", "success")
    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password_token(token):
    """Use an emailed reset link (1 hour, one use only)."""
    db = get_db()
    row = db.execute(
        "SELECT r.*, u.name FROM reset_requests r "
        "JOIN users u ON u.id = r.user_id "
        "WHERE r.token_hash = ? AND r.used = 0",
        (_hash_token(token),)).fetchone()
    valid = False
    if row is not None and row["expires_at"]:
        valid = (datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                 <= row["expires_at"])
    if not valid:
        flash("That reset link is invalid or has expired. Please ask "
              "for a new one.", "error")
        return redirect(url_for("forgot_password"))
    if request.method == "POST":
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if len(new) < 4:
            flash("The new password must be at least 4 characters.",
                  "error")
        elif new != confirm:
            flash("The new passwords do not match.", "error")
        else:
            db.execute("UPDATE users SET password = ? WHERE id = ?",
                       (generate_password_hash(new), row["user_id"]))
            db.execute("UPDATE reset_requests SET used = 1 WHERE id = ?",
                       (row["id"],))
            db.commit()
            flash("Your password has been reset. Please log in with "
                  "your new password.", "success")
            return redirect(url_for("login"))
    return render_template("reset_password.html", name=row["name"])


@app.route("/change-password", methods=["GET", "POST"])
@login_required()
def change_password():
    user = current_user()
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if not check_password_hash(user["password"], current):
            flash("Your current password is incorrect.", "error")
        elif len(new) < 4:
            flash("The new password must be at least 4 characters.",
                  "error")
        elif new != confirm:
            flash("The new passwords do not match.", "error")
        else:
            db = get_db()
            db.execute("UPDATE users SET password = ? WHERE id = ?",
                       (generate_password_hash(new), user["id"]))
            db.commit()
            flash("Your password has been changed.", "success")
            return redirect(url_for("dashboard"))
    return render_template("change_password.html")


@app.route("/register")
def register():
    return render_template("register.html")


@app.route("/register/student", methods=["GET", "POST"])
def register_student():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        student_number = request.form.get("student_number", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not student_number or not email or len(password) < 4:
            flash("Please fill in all fields. The password must be at "
                  "least 4 characters.", "error")
            return render_template("register_student.html")
        # Student number must follow the VSU format: 00-0-00000
        # (2 digits, hyphen, 1 digit, hyphen, 5 digits).
        if not re.fullmatch(r"\d{2}-\d-\d{5}", student_number):
            flash("Student number must follow the format 00-0-00000 "
                  "(e.g. 25-1-00000).", "error")
            return render_template("register_student.html")
        db = get_db()
        dup = db.execute(
            "SELECT id FROM users WHERE email = ? OR student_number = ?",
            (email, student_number)).fetchone()
        if dup:
            flash("An account already exists with that email or student "
                  "number.", "error")
            return render_template("register_student.html")
        db.execute(
            "INSERT INTO users (name, email, password, role, "
            "student_number) VALUES (?, ?, ?, 'student', ?)",
            (name, email, generate_password_hash(password), student_number))
        db.commit()
        flash("Your student account has been created! Please log in.",
              "success")
        return redirect(url_for("login"))
    return render_template("register_student.html")


@app.route("/register/teacher", methods=["GET", "POST"])
def register_teacher():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        employee_id = request.form.get("employee_id", "").strip()
        department = request.form.get("department", "").strip()
        office = request.form.get("office", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        gender = request.form.get("gender", "").strip()
        program = request.form.get("program", "").strip()
        if gender not in GENDERS:
            gender = ""
        if program not in PROGRAMS:
            program = "Other"
        if (not name or not employee_id or not department or not email
                or len(password) < 4):
            flash("Please fill in all fields. The password must be at "
                  "least 4 characters.", "error")
            return render_template("register_teacher.html")
        # A photo is optional, but when one is uploaded it must be a
        # real JPG/PNG within 2 MB. It is only saved after the teacher
        # is verified, so a failed registration leaves no file behind.
        photo_data, photo_ext, photo_error = read_teacher_photo(
            request.files.get("photo"))
        if photo_error:
            flash(photo_error, "error")
            return render_template("register_teacher.html")
        # --- AI Admin verification ---
        ok, reason = verify_teacher_registration(email, employee_id)
        db = get_db()
        if not ok:
            db.execute(
                "INSERT INTO flagged_registrations "
                "(name, email, employee_id, department, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (name, email, employee_id, department, reason,
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            db.commit()
            flash(f"The AI Admin could not verify your registration: "
                  f"{reason} It has been flagged for super admin review.",
                  "error")
            return render_template("register_teacher.html")
        cur = db.execute(
            "INSERT INTO users (name, email, password, role, employee_id) "
            "VALUES (?, ?, ?, 'teacher', ?)",
            (name, email, generate_password_hash(password), employee_id))
        user_id = cur.lastrowid
        cur = db.execute(
            "INSERT INTO teachers (user_id, department, office, status, "
            "verification_status, gender, program) "
            "VALUES (?, ?, ?, 'out', 'verified', ?, ?)",
            (user_id, department, office, gender, program))
        teacher_id = cur.lastrowid
        if photo_data:
            db.execute("UPDATE teachers SET photo = ? WHERE id = ?",
                       (save_photo_bytes(photo_data, photo_ext),
                        teacher_id))
        # AI Admin suggests default consultation hours (Mon-Fri 1-4 PM).
        for day, (start, end) in DEFAULT_HOURS.items():
            db.execute(
                "INSERT INTO consultation_hours "
                "(teacher_id, day, start_time, end_time) VALUES (?, ?, ?, ?)",
                (teacher_id, day, start, end))
        db.commit()
        greeting = teacher_greeting(name, gender)
        notify(user_id,
               f"Welcome, {greeting}! The AI Admin has verified you and "
               f"you are now on the teacher list. Your current status is "
               f"Out — please set your availability.")
        flash("The AI Admin has verified you! You are now on the teacher "
              "list. Please log in.", "success")
        return redirect(url_for("login"))
    return render_template("register_teacher.html")


@app.route("/dashboard")
@login_required()
def dashboard():
    user = current_user()
    db = get_db()
    if user["role"] == "admin":
        return redirect(url_for("admin_panel"))
    if user["role"] == "teacher":
        teacher = db.execute(
            "SELECT * FROM teachers WHERE user_id = ?",
            (user["id"],)).fetchone()
        pending = db.execute(
            "SELECT b.*, u.name AS student_name FROM bookings b "
            "JOIN users u ON u.id = b.student_id "
            "WHERE b.teacher_id = ? AND b.status = 'pending' "
            "ORDER BY b.date, b.time",
            (teacher["id"],)).fetchall()
        approved = db.execute(
            "SELECT b.*, u.name AS student_name FROM bookings b "
            "JOIN users u ON u.id = b.student_id "
            "WHERE b.teacher_id = ? AND b.status = 'approved' "
            "ORDER BY b.date, b.time",
            (teacher["id"],)).fetchall()
        to_mark_done = [b for b in approved if booking_datetime_passed(b)]
        avg_stars, rating_count = teacher_rating_summary(teacher["id"])
        return render_template("dashboard_teacher.html", teacher=teacher,
                               pending=pending, approved=approved,
                               to_mark_done=to_mark_done,
                               avg_stars=avg_stars,
                               rating_count=rating_count)
    upcoming = db.execute(
        "SELECT b.*, u.name AS teacher_name, t.gender FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "WHERE b.student_id = ? AND b.status IN ('pending', 'approved') "
        "ORDER BY b.date, b.time",
        (user["id"],)).fetchall()
    return render_template("dashboard_student.html", upcoming=upcoming)


@app.route("/teachers")
@login_required("student")
def teachers():
    db = get_db()
    program = request.args.get("program", "All")
    q = request.args.get("q", "").strip()
    query = ("SELECT t.*, u.name, u.email FROM teachers t "
             "JOIN users u ON u.id = t.user_id "
             "WHERE t.verification_status = 'verified'")
    params = []
    if program in PROGRAMS:
        query += " AND t.program = ?"
        params.append(program)
    if q:
        query += (" AND (u.name LIKE ? OR t.department LIKE ? "
                  "OR t.program LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
    query += " ORDER BY u.name"
    rows = db.execute(query, params).fetchall()
    teachers_with_hours = []
    for row in rows:
        item = dict(row)
        item["hours"] = get_teacher_hours(row["id"])
        avg_stars, rating_count = teacher_rating_summary(row["id"])
        item["avg_stars"] = avg_stars
        item["rating_count"] = rating_count
        teachers_with_hours.append(item)
    return render_template("teachers.html",
                           teachers=teachers_with_hours,
                           selected_program=program, q=q)


def _booked_slots(teacher_id):
    """Upcoming date+time pairs already taken for this teacher
    (pending or approved), grouped by date, so students can avoid
    them on the booking form."""
    db = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    rows = db.execute(
        "SELECT date, time FROM bookings WHERE teacher_id = ? "
        "AND status IN ('pending', 'approved') AND date >= ? "
        "ORDER BY date, time", (teacher_id, today)).fetchall()
    slots = {}
    for row in rows:
        slots.setdefault(row["date"], []).append(row["time"])
    return slots


@app.route("/book/<int:teacher_id>", methods=["GET", "POST"])
@login_required("student")
def book(teacher_id):
    db = get_db()
    teacher = db.execute(
        "SELECT t.*, u.name, u.email FROM teachers t "
        "JOIN users u ON u.id = t.user_id "
        "WHERE t.id = ? AND t.verification_status = 'verified'",
        (teacher_id,)).fetchone()
    if teacher is None:
        flash("That teacher was not found.", "error")
        return redirect(url_for("teachers"))
    hours = get_teacher_hours(teacher_id)
    greeting = teacher_greeting(teacher["name"], teacher["gender"])
    booked_slots = _booked_slots(teacher_id)
    avg_stars, rating_count = teacher_rating_summary(teacher_id)
    if request.method == "POST":
        date = request.form.get("date", "").strip()
        time = request.form.get("time", "").strip()
        purpose = request.form.get("purpose", "").strip()
        message = request.form.get("message", "").strip()
        error = None
        try:
            day_name = DAYS[datetime.strptime(date, "%Y-%m-%d").weekday()]
        except ValueError:
            error = "The date you entered is invalid."
            day_name = None
        if error is None:
            if date < datetime.now().strftime("%Y-%m-%d"):
                error = "You cannot book a date in the past."
            elif purpose not in PURPOSES:
                error = "Please choose a purpose."
            elif day_name not in hours:
                error = (f"{greeting} has no consultation hours on "
                         f"{day_name}.")
            else:
                start, end = hours[day_name]
                if not (start <= time < end):
                    error = (f"{greeting}'s consultation hours on "
                             f"{day_name} are only {start} to {end}. "
                             f"Please choose a time within those hours.")
        if error is None:
            clash = db.execute(
                "SELECT id FROM bookings WHERE teacher_id = ? AND date = ? "
                "AND time = ? AND status IN ('pending', 'approved')",
                (teacher_id, date, time)).fetchone()
            if clash:
                error = (f"Someone is already booked with {greeting} at "
                         f"that time. Please choose another time.")
        if error:
            flash(error, "error")
            return render_template("book.html", teacher=teacher, hours=hours,
                                   purposes=PURPOSES,
                                   booked_slots=booked_slots,
                                   avg_stars=avg_stars,
                                   rating_count=rating_count)
        user = current_user()
        db.execute(
            "INSERT INTO bookings (student_id, teacher_id, date, time, "
            "purpose, message, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
            (user["id"], teacher_id, date, time, purpose, message,
             datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        db.commit()
        message_to_teacher = (
            f"New booking from {user['name']} on {date} {time} "
            f"({purpose}). Please approve or decline within 24 hours.")
        notify(teacher["user_id"], message_to_teacher)
        notify_email(teacher["user_id"], "New booking request",
                     message_to_teacher)
        flash("Your booking is done! Now just wait for the teacher's "
              "reply.", "success")
        return redirect(url_for("my_bookings"))
    return render_template("book.html", teacher=teacher, hours=hours,
                           purposes=PURPOSES, booked_slots=booked_slots,
                           avg_stars=avg_stars,
                           rating_count=rating_count)


@app.route("/my-bookings")
@login_required("student")
def my_bookings():
    user = current_user()
    db = get_db()
    rows = db.execute(
        "SELECT b.*, u.name AS teacher_name, t.gender, "
        "r.stars AS my_stars, r.comment AS my_comment FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "LEFT JOIN ratings r ON r.booking_id = b.id "
        "WHERE b.student_id = ? ORDER BY b.date DESC, b.time DESC",
        (user["id"],)).fetchall()
    bookings = []
    for row in rows:
        item = dict(row)
        item["can_rate"] = (item["my_stars"] is None
                            and booking_is_rateable(item))
        bookings.append(item)
    return render_template("my_bookings.html", bookings=bookings)


@app.route("/bookings/<int:booking_id>/rate", methods=["POST"])
@login_required("student")
def rate_booking(booking_id):
    """One rating (1-5 stars + optional comment) per booking.

    Only the student who booked can rate, only after the
    consultation is Done or its Approved time has passed, and only
    once — the ratings table also enforces one rating per booking.
    """
    user = current_user()
    db = get_db()
    booking = db.execute(
        "SELECT * FROM bookings WHERE id = ? AND student_id = ?",
        (booking_id, user["id"])).fetchone()
    if booking is None:
        flash("That booking was not found.", "error")
        return redirect(url_for("my_bookings"))
    if not booking_is_rateable(booking):
        flash("You can only rate a consultation after it is finished.",
              "error")
        return redirect(url_for("my_bookings"))
    existing = db.execute("SELECT id FROM ratings WHERE booking_id = ?",
                          (booking_id,)).fetchone()
    if existing is not None:
        flash("You have already rated this consultation.", "error")
        return redirect(url_for("my_bookings"))
    try:
        stars = int(request.form.get("stars", "0"))
    except ValueError:
        stars = 0
    comment = request.form.get("comment", "").strip()
    if stars < 1 or stars > 5:
        flash("Please choose a rating from 1 to 5 stars.", "error")
        return redirect(url_for("my_bookings"))
    try:
        db.execute(
            "INSERT INTO ratings (booking_id, student_id, teacher_id, "
            "stars, comment, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (booking_id, user["id"], booking["teacher_id"], stars,
             comment, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        db.commit()
    except sqlite3.IntegrityError:
        flash("You have already rated this consultation.", "error")
        return redirect(url_for("my_bookings"))
    flash("Thank you! Your rating has been saved.", "success")
    return redirect(url_for("my_bookings"))


@app.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@login_required("student")
def cancel_booking(booking_id):
    user = current_user()
    db = get_db()
    booking = db.execute(
        "SELECT * FROM bookings WHERE id = ? AND student_id = ?",
        (booking_id, user["id"])).fetchone()
    if booking is None:
        flash("That booking was not found.", "error")
    elif booking["status"] not in ("pending", "approved"):
        flash("That booking can no longer be cancelled.", "error")
    else:
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?",
                   (booking_id,))
        teacher = db.execute(
            "SELECT user_id FROM teachers WHERE id = ?",
            (booking["teacher_id"],)).fetchone()
        notify(teacher["user_id"],
               f"{user['name']} cancelled their booking on "
               f"{booking['date']} {booking['time']}.")
        db.commit()
        flash("Your booking has been cancelled.", "success")
    return redirect(url_for("my_bookings"))


@app.route("/teacher/bookings")
@login_required("teacher")
def teacher_bookings():
    user = current_user()
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                         (user["id"],)).fetchone()
    bookings = db.execute(
        "SELECT b.*, u.name AS student_name, u.student_number, "
        "r.stars AS rating_stars, r.comment AS rating_comment "
        "FROM bookings b JOIN users u ON u.id = b.student_id "
        "LEFT JOIN ratings r ON r.booking_id = b.id "
        "WHERE b.teacher_id = ? ORDER BY b.date, b.time",
        (teacher["id"],)).fetchall()
    return render_template("teacher_bookings.html", bookings=bookings)


@app.route("/teacher/bookings/<int:booking_id>/approve", methods=["POST"])
@login_required("teacher")
def approve_booking(booking_id):
    note = request.form.get("note", "").strip()
    return _decide_booking(booking_id, "approved", "", note)


@app.route("/teacher/bookings/<int:booking_id>/decline", methods=["POST"])
@login_required("teacher")
def decline_booking(booking_id):
    reason = request.form.get("reason", "").strip() or "No reason given"
    note = request.form.get("note", "").strip()
    return _decide_booking(booking_id, "declined", reason, note)


@app.route("/teacher/bookings/<int:booking_id>/done", methods=["POST"])
@login_required("teacher")
def done_booking(booking_id):
    user = current_user()
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                         (user["id"],)).fetchone()
    booking = db.execute(
        "SELECT * FROM bookings WHERE id = ? AND teacher_id = ? "
        "AND status = 'approved'",
        (booking_id, teacher["id"])).fetchone()
    if booking is None:
        flash("That booking was not found.", "error")
    else:
        db.execute("UPDATE bookings SET status = 'done' WHERE id = ?",
                   (booking_id,))
        notify(booking["student_id"],
               "Your consultation has been marked as Done. Thank you!")
        db.commit()
        flash("The consultation has been marked as Done.", "success")
    return redirect(url_for("teacher_bookings"))


def _decide_booking(booking_id, status, reason, note=""):
    user = current_user()
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                         (user["id"],)).fetchone()
    booking = db.execute(
        "SELECT * FROM bookings WHERE id = ? AND teacher_id = ? "
        "AND status = 'pending'",
        (booking_id, teacher["id"])).fetchone()
    if booking is None:
        flash("That booking was not found, or it is no longer pending.",
              "error")
    else:
        # The teacher's note is always shown to the student, whether the
        # booking is approved or declined. On a decline with no note,
        # the reason itself becomes the note.
        teacher_note = note or (reason if status == "declined" else "")
        db.execute(
            "UPDATE bookings SET status = ?, decline_reason = ?, "
            "teacher_note = ? WHERE id = ?",
            (status, reason, teacher_note, booking_id))
        student = db.execute("SELECT name FROM users WHERE id = ?",
                             (booking["student_id"],)).fetchone()
        greeting = teacher_greeting(user["name"], teacher["gender"])
        if status == "approved":
            message = (f"{greeting} approved your booking on "
                       f"{booking['date']} {booking['time']}. See you "
                       f"there!")
            if teacher_note:
                message += f" Note from {greeting}: {teacher_note}"
            notify(booking["student_id"], message)
            notify_email(booking["student_id"], "Booking approved", message)
            flash(f"You approved the booking of {student['name']}.",
                  "success")
        else:
            message = (f"{greeting} declined your booking on "
                       f"{booking['date']} {booking['time']}. "
                       f"Reason: {reason}")
            if teacher_note and teacher_note != reason:
                message += f" Note from {greeting}: {teacher_note}"
            notify(booking["student_id"], message)
            notify_email(booking["student_id"], "Booking declined", message)
            flash(f"You declined the booking of {student['name']}.",
                  "success")
        db.commit()
    return redirect(url_for("teacher_bookings"))


@app.route("/teacher/availability", methods=["GET", "POST"])
@login_required("teacher")
def availability():
    user = current_user()
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                         (user["id"],)).fetchone()
    if request.method == "POST":
        status = request.form.get("status", "out")
        if status not in STATUS_LABELS:
            status = "out"
        db.execute("UPDATE teachers SET status = ? WHERE id = ?",
                   (status, teacher["id"]))
        db.execute("DELETE FROM consultation_hours WHERE teacher_id = ?",
                   (teacher["id"],))
        saved = 0
        for day in DAYS:
            if request.form.get(f"on_{day}"):
                start = request.form.get(f"start_{day}", "").strip()
                end = request.form.get(f"end_{day}", "").strip()
                if start and end and start < end:
                    db.execute(
                        "INSERT INTO consultation_hours "
                        "(teacher_id, day, start_time, end_time) "
                        "VALUES (?, ?, ?, ?)",
                        (teacher["id"], day, start, end))
                    saved += 1
        db.commit()
        flash(f"Your status ({STATUS_LABELS[status]}) and consultation "
              f"hours ({saved} days) have been updated.", "success")
        return redirect(url_for("dashboard"))
    hours = get_teacher_hours(teacher["id"])
    has_own_hours = db.execute(
        "SELECT COUNT(*) AS c FROM consultation_hours WHERE teacher_id = ?",
        (teacher["id"],)).fetchone()["c"] > 0
    return render_template("availability.html", teacher=teacher, hours=hours,
                           days=DAYS, has_own_hours=has_own_hours)


@app.route("/teacher/profile", methods=["GET", "POST"])
@login_required("teacher")
def teacher_profile():
    """Let a teacher update their profile photo, office, and
    department after registering."""
    user = current_user()
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                         (user["id"],)).fetchone()
    if request.method == "POST":
        department = request.form.get("department", "").strip()
        office = request.form.get("office", "").strip()
        photo_data, photo_ext, photo_error = read_teacher_photo(
            request.files.get("photo"))
        if photo_error:
            flash(photo_error, "error")
            return render_template("teacher_profile.html", teacher=teacher)
        if not department:
            flash("Department cannot be empty.", "error")
            return render_template("teacher_profile.html", teacher=teacher)
        old_photo = teacher["photo"]
        new_photo = old_photo
        if photo_data:
            new_photo = save_photo_bytes(photo_data, photo_ext)
            delete_teacher_photo(old_photo)
        db.execute(
            "UPDATE teachers SET department = ?, office = ?, photo = ? "
            "WHERE id = ?",
            (department, office, new_photo, teacher["id"]))
        db.commit()
        flash("Your profile has been updated.", "success")
        return redirect(url_for("dashboard"))
    return render_template("teacher_profile.html", teacher=teacher)


@app.route("/history")
@login_required()
def history():
    user = current_user()
    db = get_db()
    if user["role"] == "teacher":
        teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                             (user["id"],)).fetchone()
        bookings = db.execute(
            "SELECT b.*, u.name AS student_name FROM bookings b "
            "JOIN users u ON u.id = b.student_id "
            "WHERE b.teacher_id = ? AND b.status IN ('done', 'cancelled', "
            "'declined') ORDER BY b.date DESC, b.time DESC",
            (teacher["id"],)).fetchall()
    else:
        bookings = db.execute(
            "SELECT b.*, u.name AS teacher_name, t.gender FROM bookings b "
            "JOIN teachers t ON t.id = b.teacher_id "
            "JOIN users u ON u.id = t.user_id "
            "WHERE b.student_id = ? AND b.status IN ('done', 'cancelled', "
            "'declined') ORDER BY b.date DESC, b.time DESC",
            (user["id"],)).fetchall()
    return render_template("history.html", bookings=bookings)


@app.route("/notifications")
@login_required()
def notifications():
    user = current_user()
    db = get_db()
    items = db.execute(
        "SELECT * FROM notifications WHERE user_id = ? "
        "ORDER BY created_at DESC",
        (user["id"],)).fetchall()
    db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?",
               (user["id"],))
    db.commit()
    return render_template("notifications.html", items=items)


# ---------------------------------------------------------------- reports
@app.route("/admin/reports")
@login_required("admin")
def admin_reports():
    """Admin reports page: totals, per-program and per-teacher stats,
    and bookings per month for the last 6 months."""
    db = get_db()
    totals = {row["status"]: row["c"] for row in db.execute(
        "SELECT status, COUNT(*) AS c FROM bookings GROUP BY status")}
    total_bookings = sum(totals.values())
    counts = db.execute(
        "SELECT role, COUNT(*) AS c FROM users GROUP BY role").fetchall()
    user_counts = {row["role"]: row["c"] for row in counts}
    per_program = db.execute(
        "SELECT t.program, COUNT(*) AS c FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "GROUP BY t.program ORDER BY c DESC").fetchall()
    per_teacher = db.execute(
        "SELECT u.name AS name, t.gender AS gender, COUNT(*) AS c, "
        "SUM(CASE WHEN b.status = 'approved' THEN 1 ELSE 0 END) "
        "AS approved FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "GROUP BY t.id ORDER BY c DESC").fetchall()
    # Last 6 months, including months with zero bookings.
    today = datetime.now()
    months = []
    year, month = today.year, today.month
    for _ in range(6):
        months.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    months.reverse()
    six_months_ago = months[0] + "-01"
    per_month_rows = {row["month"]: row["c"] for row in db.execute(
        "SELECT substr(date, 1, 7) AS month, COUNT(*) AS c FROM bookings "
        "WHERE date >= ? GROUP BY month ORDER BY month",
        (six_months_ago,))}
    per_month = [(m, per_month_rows.get(m, 0)) for m in months]
    return render_template(
        "reports.html", totals=totals, total_bookings=total_bookings,
        user_counts=user_counts, per_program=per_program,
        per_teacher=per_teacher, per_month=per_month)


@app.route("/admin/reports/export.csv")
@login_required("admin")
def admin_reports_export():
    """Download every booking as a CSV file (for Excel / reports)."""
    db = get_db()
    rows = db.execute(
        "SELECT b.id, s.name AS student, s.student_number, "
        "u.name AS teacher, t.program, b.date, b.time, b.purpose, "
        "b.status, b.teacher_note, b.created_at FROM bookings b "
        "JOIN users s ON s.id = b.student_id "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "ORDER BY b.date DESC, b.time DESC").fetchall()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Booking ID", "Student", "Student Number", "Teacher",
                     "Program", "Date", "Time", "Purpose", "Status",
                     "Teacher Note", "Created At"])
    for row in rows:
        writer.writerow([row["id"], row["student"], row["student_number"],
                         row["teacher"], row["program"], row["date"],
                         row["time"], row["purpose"], row["status"],
                         row["teacher_note"], row["created_at"]])
    return Response(
        buffer.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition":
                 "attachment; filename=asan-si-maam-bookings.csv"})


@app.route("/admin/login-history")
@login_required("admin")
def admin_login_history():
    """Admin-only page: when each user logged in and logged out.

    A row with no logout time means the user closed the browser
    without logging out — it is shown as "Still logged in / no
    logout recorded", never a faked time. Newest first.
    """
    db = get_db()
    rows = db.execute(
        "SELECT h.*, u.name, u.role FROM login_history h "
        "JOIN users u ON u.id = h.user_id "
        "ORDER BY h.login_at DESC, h.id DESC").fetchall()
    entries = []
    for row in rows:
        item = dict(row)
        item["duration"] = None
        if row["logout_at"]:
            try:
                start = datetime.strptime(row["login_at"],
                                          "%Y-%m-%d %H:%M:%S")
                end = datetime.strptime(row["logout_at"],
                                        "%Y-%m-%d %H:%M:%S")
                total_minutes = int((end - start).total_seconds() // 60)
                hours, minutes = divmod(total_minutes, 60)
                if hours > 0:
                    item["duration"] = f"{hours}h {minutes}m"
                else:
                    item["duration"] = f"{minutes}m"
            except ValueError:
                item["duration"] = None
        entries.append(item)
    return render_template("login_history.html", entries=entries)


# ---------------------------------------------------------------- calendar
@app.route("/calendar")
@login_required()
def calendar_view():
    """Week view (Monday-Sunday) of bookings.

    Students see their own bookings, teachers see theirs, and the
    admin sees all. Use ?week=1 for next week, ?week=-1 for last
    week. Plain HTML table — no external JavaScript libraries.
    """
    try:
        week_offset = int(request.args.get("week", "0"))
    except ValueError:
        week_offset = 0
    week_offset = max(-52, min(52, week_offset))
    today = datetime.now().date()
    monday = (today - timedelta(days=today.weekday())
              + timedelta(weeks=week_offset))
    days = [monday + timedelta(days=i) for i in range(7)]
    user = current_user()
    db = get_db()
    query = (
        "SELECT b.*, u.name AS teacher_name, t.gender, "
        "s.name AS student_name FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "JOIN users s ON s.id = b.student_id "
        "WHERE b.date BETWEEN ? AND ? ")
    params = [days[0].isoformat(), days[-1].isoformat()]
    if user["role"] == "student":
        query += "AND b.student_id = ? "
        params.append(user["id"])
    elif user["role"] == "teacher":
        teacher = db.execute("SELECT id FROM teachers WHERE user_id = ?",
                             (user["id"],)).fetchone()
        query += "AND b.teacher_id = ? "
        params.append(teacher["id"] if teacher else -1)
    query += "ORDER BY b.date, b.time"
    rows = db.execute(query, params).fetchall()
    by_day = {d.isoformat(): [] for d in days}
    for row in rows:
        by_day.setdefault(row["date"], []).append(row)
    return render_template("calendar.html", days=days, by_day=by_day,
                           week_offset=week_offset, today=today)


# ---------------------------------------------------------------- super admin
@app.route("/admin")
@login_required("admin")
def admin_panel():
    db = get_db()
    flagged = db.execute(
        "SELECT * FROM flagged_registrations ORDER BY created_at DESC"
        ).fetchall()
    teachers = db.execute(
        "SELECT t.*, u.name, u.email FROM teachers t "
        "JOIN users u ON u.id = t.user_id ORDER BY u.name").fetchall()
    users = db.execute(
        "SELECT id, name, email, role FROM users ORDER BY role, name"
        ).fetchall()
    # Every registered user, with teacher details joined in when the
    # user is a teacher. The password column is NEVER selected here.
    all_users = db.execute(
        "SELECT u.id, u.name, u.email, u.role, u.student_number, "
        "u.employee_id, t.department, t.program, t.gender, t.status "
        "FROM users u LEFT JOIN teachers t ON t.user_id = u.id "
        "ORDER BY CASE u.role WHEN 'admin' THEN 0 WHEN 'teacher' THEN 1 "
        "ELSE 2 END, u.name").fetchall()
    # Password reset requests that still need the admin's help
    # (requests made while email was not configured). Email-link
    # requests are not listed here — they are handled by the link.
    reset_requests = db.execute(
        "SELECT r.*, u.name FROM reset_requests r "
        "JOIN users u ON u.id = r.user_id "
        "WHERE r.used = 0 AND r.token_hash IS NULL "
        "ORDER BY r.created_at DESC").fetchall()
    return render_template("admin.html", flagged=flagged, teachers=teachers,
                           users=users, all_users=all_users,
                           reset_requests=reset_requests)


@app.route("/admin/reset-requests/<int:req_id>/fulfill",
              methods=["POST"])
@login_required("admin")
def fulfill_reset_request(req_id):
    """Admin fulfills an admin-assisted reset request: set a new
    temporary password for the user and mark the request as done.
    The admin never sees the old password."""
    new_password = request.form.get("new_password", "")
    db = get_db()
    req = db.execute(
        "SELECT r.*, u.name FROM reset_requests r "
        "JOIN users u ON u.id = r.user_id "
        "WHERE r.id = ? AND r.used = 0 AND r.token_hash IS NULL",
        (req_id,)).fetchone()
    if req is None:
        flash("That reset request was not found.", "error")
    elif len(new_password) < 4:
        flash("The new password must be at least 4 characters.", "error")
    else:
        db.execute("UPDATE users SET password = ? WHERE id = ?",
                   (generate_password_hash(new_password), req["user_id"]))
        db.execute("UPDATE reset_requests SET used = 1 WHERE id = ?",
                   (req_id,))
        db.commit()
        notify(req["user_id"],
               "The super admin has reset your password. Please log in "
               "with the new temporary password and change it from the "
               "Change Password page.")
        flash(f"The password of {req['name']} has been reset. Please "
              f"share the new temporary password with them securely.",
              "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/reset-requests/<int:req_id>/dismiss", methods=["POST"])
@login_required("admin")
def dismiss_reset_request(req_id):
    db = get_db()
    db.execute("DELETE FROM reset_requests WHERE id = ?", (req_id,))
    db.commit()
    flash("The reset request has been dismissed.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/flagged/<int:flag_id>/delete", methods=["POST"])
@login_required("admin")
def delete_flagged(flag_id):
    db = get_db()
    db.execute("DELETE FROM flagged_registrations WHERE id = ?", (flag_id,))
    db.commit()
    flash("The flagged registration has been removed.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/user/<int:user_id>/reset-password", methods=["POST"])
@login_required("admin")
def reset_user_password(user_id):
    new_password = request.form.get("new_password", "")
    db = get_db()
    target = db.execute("SELECT name, email FROM users WHERE id = ?",
                        (user_id,)).fetchone()
    if target is None:
        flash("That user was not found.", "error")
    elif len(new_password) < 4:
        flash("The new password must be at least 4 characters.", "error")
    else:
        db.execute("UPDATE users SET password = ? WHERE id = ?",
                   (generate_password_hash(new_password), user_id))
        db.commit()
        flash(f"The password of {target['name']} has been reset. Please "
              f"share the new password with them securely.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/teacher/<int:teacher_id>/remove", methods=["POST"])
@login_required("admin")
def remove_teacher(teacher_id):
    db = get_db()
    teacher = db.execute("SELECT user_id FROM teachers WHERE id = ?",
                         (teacher_id,)).fetchone()
    if teacher is None:
        flash("That teacher was not found.", "error")
    else:
        name = _delete_user_account(db, teacher["user_id"])
        flash(f"The account of {name} has been removed.", "success")
    return redirect(url_for("admin_panel"))


def _delete_user_account(db, user_id):
    """Delete a user and every row that belongs to them.

    Removes their teacher row (if any), consultation hours, bookings
    where they are the student or the teacher, notifications, login
    history, and flagged registrations under their email. Returns the
    user's name, or None when the user does not exist.
    """
    target = db.execute("SELECT name, email FROM users WHERE id = ?",
                        (user_id,)).fetchone()
    if target is None:
        return None
    teacher = db.execute("SELECT id, photo FROM teachers WHERE user_id = ?",
                         (user_id,)).fetchone()
    if teacher is not None:
        db.execute("DELETE FROM ratings WHERE teacher_id = ?",
                   (teacher["id"],))
        db.execute("DELETE FROM bookings WHERE teacher_id = ?",
                   (teacher["id"],))
        db.execute("DELETE FROM consultation_hours WHERE teacher_id = ?",
                   (teacher["id"],))
        db.execute("DELETE FROM teachers WHERE id = ?", (teacher["id"],))
        delete_teacher_photo(teacher["photo"])
    db.execute("DELETE FROM ratings WHERE student_id = ?", (user_id,))
    db.execute("DELETE FROM reset_requests WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM bookings WHERE student_id = ?", (user_id,))
    db.execute("DELETE FROM notifications WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM login_history WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM flagged_registrations WHERE email = ?",
               (target["email"],))
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()
    return target["name"]


@app.route("/admin/user/<int:user_id>/remove", methods=["POST"])
@login_required("admin")
def remove_user(user_id):
    db = get_db()
    me = current_user()
    target = db.execute("SELECT id, name, role FROM users WHERE id = ?",
                        (user_id,)).fetchone()
    if target is None:
        flash("That user was not found.", "error")
    elif target["role"] == "admin" or target["id"] == me["id"]:
        flash("Admin accounts cannot be removed.", "error")
    else:
        name = _delete_user_account(db, user_id)
        flash(f"The account of {name} has been removed.", "success")
    return redirect(url_for("admin_panel"))


# ---------------------------------------------------------------- startup
with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=True)
