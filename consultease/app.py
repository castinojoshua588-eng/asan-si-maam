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
"""
import os
import re
import smtplib
import sqlite3
from datetime import datetime, timedelta
from email.message import EmailMessage

from flask import (Flask, flash, g, redirect, render_template, request,
                   session, url_for)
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
ADMIN_PASSWORD = "admin123"  # CHANGE THIS before any real deployment!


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
    """)
    # --- Automatic migration for databases made by older versions ---
    _ensure_column(db, "teachers", "gender", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(db, "teachers", "program",
                   "TEXT NOT NULL DEFAULT 'Other'")
    _ensure_column(db, "bookings", "teacher_note", "TEXT DEFAULT ''")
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


@app.before_request
def run_ai_admin_sweep():
    ai_admin_sweep()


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
            flash(f"Hello, {user['name']}!", "success")
            if user["role"] == "admin":
                return redirect(url_for("admin_panel"))
            return redirect(url_for("dashboard"))
        flash("Incorrect login details. Please try again.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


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
        return render_template("dashboard_teacher.html", teacher=teacher,
                               pending=pending, approved=approved,
                               to_mark_done=to_mark_done)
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
        teachers_with_hours.append(item)
    return render_template("teachers.html",
                           teachers=teachers_with_hours,
                           selected_program=program, q=q)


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
                                   purposes=PURPOSES)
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
                           purposes=PURPOSES)


@app.route("/my-bookings")
@login_required("student")
def my_bookings():
    user = current_user()
    db = get_db()
    bookings = db.execute(
        "SELECT b.*, u.name AS teacher_name, t.gender FROM bookings b "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id "
        "WHERE b.student_id = ? ORDER BY b.date DESC, b.time DESC",
        (user["id"],)).fetchall()
    return render_template("my_bookings.html", bookings=bookings)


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
        "SELECT b.*, u.name AS student_name, u.student_number "
        "FROM bookings b JOIN users u ON u.id = b.student_id "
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
    return render_template("admin.html", flagged=flagged, teachers=teachers,
                           users=users, all_users=all_users)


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
    where they are the student or the teacher, notifications, and
    flagged registrations under their email. Returns the user's name,
    or None when the user does not exist.
    """
    target = db.execute("SELECT name, email FROM users WHERE id = ?",
                        (user_id,)).fetchone()
    if target is None:
        return None
    teacher = db.execute("SELECT id FROM teachers WHERE user_id = ?",
                         (user_id,)).fetchone()
    if teacher is not None:
        db.execute("DELETE FROM bookings WHERE teacher_id = ?",
                   (teacher["id"],))
        db.execute("DELETE FROM consultation_hours WHERE teacher_id = ?",
                   (teacher["id"],))
        db.execute("DELETE FROM teachers WHERE id = ?", (teacher["id"],))
    db.execute("DELETE FROM bookings WHERE student_id = ?", (user_id,))
    db.execute("DELETE FROM notifications WHERE user_id = ?", (user_id,))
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
