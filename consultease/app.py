"""ASAN SI MAAM - Teacher Consultation and Booking System for VSU Alangalang.

Plain Flask + Python sqlite3. No extra packages beyond Flask.
Run: python app.py, then open http://127.0.0.1:5000
"""
import os
import re
import sqlite3
from datetime import datetime, timedelta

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
# AI Admin's suggested default consultation hours (Mon-Fri, 1:00-4:00 PM)
DEFAULT_HOURS = {day: ("13:00", "16:00") for day in DAYS[:5]}
AUTO_DECLINE_REASON = ("Auto-declined by AI Admin: no response "
                       "within 24 hours")
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "vibecode123"  # CHANGE THIS before any real deployment!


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


def init_db():
    """Create tables if missing and seed the super admin account."""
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
            "UPDATE bookings SET status = 'declined', decline_reason = ? "
            "WHERE id = ?",
            (AUTO_DECLINE_REASON, booking["id"]))
        teacher = db.execute(
            "SELECT u.name FROM teachers t JOIN users u ON u.id = t.user_id "
            "WHERE t.id = ?", (booking["teacher_id"],)).fetchone()
        teacher_name = teacher["name"] if teacher else "the teacher"
        notify(booking["student_id"],
               f"Your booking with {teacher_name} was auto-declined by the "
               f"AI Admin: no response within 24 hours. You can book with "
               f"another teacher.")
    if old:
        db.commit()


@app.before_request
def run_ai_admin_sweep():
    ai_admin_sweep()


# ---------------------------------------------------------------- helpers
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
            "STATUS_CLASS": STATUS_CLASS}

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
            flash(f"Kamusta, {user['name']}!", "success")
            if user["role"] == "admin":
                return redirect(url_for("admin_panel"))
            return redirect(url_for("dashboard"))
        flash("Mali ang login details mo. Subukan mo ulit.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Naka-logout ka na.", "success")
    return redirect(url_for("login"))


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
            flash("Punan mo lahat ng field. Ang password, 4 na letra pataas.",
                  "error")
            return render_template("register_student.html")
        db = get_db()
        dup = db.execute(
            "SELECT id FROM users WHERE email = ? OR student_number = ?",
            (email, student_number)).fetchone()
        if dup:
            flash("May account na gamit ang email o student number na yan.",
                  "error")
            return render_template("register_student.html")
        db.execute(
            "INSERT INTO users (name, email, password, role, "
            "student_number) VALUES (?, ?, ?, 'student', ?)",
            (name, email, generate_password_hash(password), student_number))
        db.commit()
        flash("Nagawa na ang student account mo! Mag-login ka na.",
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
        if (not name or not employee_id or not department or not email
                or len(password) < 4):
            flash("Punan mo lahat ng field. Ang password, 4 na letra pataas.",
                  "error")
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
            flash(f"Hindi na-verify ng AI Admin ang registration mo: "
                  f"{reason} Na-flag ito para sa super admin review.",
                  "error")
            return render_template("register_teacher.html")
        cur = db.execute(
            "INSERT INTO users (name, email, password, role, employee_id) "
            "VALUES (?, ?, ?, 'teacher', ?)",
            (name, email, generate_password_hash(password), employee_id))
        user_id = cur.lastrowid
        cur = db.execute(
            "INSERT INTO teachers (user_id, department, office, status, "
            "verification_status) VALUES (?, ?, ?, 'out', 'verified')",
            (user_id, department, office))
        teacher_id = cur.lastrowid
        # AI Admin suggests default consultation hours (Mon-Fri 1-4 PM).
        for day, (start, end) in DEFAULT_HOURS.items():
            db.execute(
                "INSERT INTO consultation_hours "
                "(teacher_id, day, start_time, end_time) VALUES (?, ?, ?, ?)",
                (teacher_id, day, start, end))
        db.commit()
        notify(user_id,
               "Welcome, Ma'am/Sir! Na-verify ka na ng AI Admin at "
               "nasa teacher list ka na. Ang status mo ngayon ay Out — "
               "i-set mo ang availability mo.")
        flash("Na-verify ka na ng AI Admin! Nasa teacher list ka na. "
              "Mag-login ka na.", "success")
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
        "SELECT b.*, u.name AS teacher_name FROM bookings b "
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
    rows = db.execute(
        "SELECT t.*, u.name, u.email FROM teachers t "
        "JOIN users u ON u.id = t.user_id "
        "WHERE t.verification_status = 'verified' ORDER BY u.name").fetchall()
    teachers_with_hours = []
    for row in rows:
        item = dict(row)
        item["hours"] = get_teacher_hours(row["id"])
        teachers_with_hours.append(item)
    return render_template("teachers.html", teachers=teachers_with_hours)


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
        flash("Hindi nakita ang teacher na yan.", "error")
        return redirect(url_for("teachers"))
    hours = get_teacher_hours(teacher_id)
    if request.method == "POST":
        date = request.form.get("date", "").strip()
        time = request.form.get("time", "").strip()
        purpose = request.form.get("purpose", "").strip()
        message = request.form.get("message", "").strip()
        error = None
        try:
            day_name = DAYS[datetime.strptime(date, "%Y-%m-%d").weekday()]
        except ValueError:
            error = "Mali ang date na nilagay mo."
            day_name = None
        if error is None:
            if date < datetime.now().strftime("%Y-%m-%d"):
                error = "Hindi ka pwedeng mag-book sa nakaraang araw."
            elif purpose not in PURPOSES:
                error = "Pumili ka ng purpose."
            elif day_name not in hours:
                error = (f"Walang consultation hours si {teacher['name']} "
                         f"tuwing {day_name}.")
            else:
                start, end = hours[day_name]
                if not (start <= time < end):
                    error = (f"Ang consultation hours ni {teacher['name']} "
                             f"tuwing {day_name} ay {start} hanggang {end} "
                             f"lang. Pumili ka ng oras sa loob nito.")
        if error is None:
            clash = db.execute(
                "SELECT id FROM bookings WHERE teacher_id = ? AND date = ? "
                "AND time = ? AND status IN ('pending', 'approved')",
                (teacher_id, date, time)).fetchone()
            if clash:
                error = ("May naka-book na kay Ma'am/Sir sa oras na yan. "
                         "Pumili ka ng ibang oras.")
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
        notify(teacher["user_id"],
               f"May bagong booking si {user['name']} sa iyo sa {date} "
               f"{time} ({purpose}). Paki-approve o decline sa loob ng "
               f"24 oras.")
        flash("Na-book mo na! Hinihintay na lang ang sagot ni Ma'am/Sir.",
              "success")
        return redirect(url_for("my_bookings"))
    return render_template("book.html", teacher=teacher, hours=hours,
                           purposes=PURPOSES)


@app.route("/my-bookings")
@login_required("student")
def my_bookings():
    user = current_user()
    db = get_db()
    bookings = db.execute(
        "SELECT b.*, u.name AS teacher_name FROM bookings b "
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
        flash("Hindi nakita ang booking na yan.", "error")
    elif booking["status"] not in ("pending", "approved"):
        flash("Hindi na pwedeng i-cancel ang booking na yan.", "error")
    else:
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?",
                   (booking_id,))
        teacher = db.execute(
            "SELECT user_id FROM teachers WHERE id = ?",
            (booking["teacher_id"],)).fetchone()
        notify(teacher["user_id"],
               f"Kinansela ni {user['name']} ang booking niya sa "
               f"{booking['date']} {booking['time']}.")
        db.commit()
        flash("Na-cancel na ang booking mo.", "success")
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
    return _decide_booking(booking_id, "approved", "")


@app.route("/teacher/bookings/<int:booking_id>/decline", methods=["POST"])
@login_required("teacher")
def decline_booking(booking_id):
    reason = request.form.get("reason", "").strip() or "No reason given"
    return _decide_booking(booking_id, "declined", reason)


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
        flash("Hindi nakita ang booking na yan.", "error")
    else:
        db.execute("UPDATE bookings SET status = 'done' WHERE id = ?",
                   (booking_id,))
        notify(booking["student_id"],
               "Na-markahan nang Done ang consultation mo. Salamat!")
        db.commit()
        flash("Na-markahan nang Done ang consultation.", "success")
    return redirect(url_for("teacher_bookings"))


def _decide_booking(booking_id, status, reason):
    user = current_user()
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE user_id = ?",
                         (user["id"],)).fetchone()
    booking = db.execute(
        "SELECT * FROM bookings WHERE id = ? AND teacher_id = ? "
        "AND status = 'pending'",
        (booking_id, teacher["id"])).fetchone()
    if booking is None:
        flash("Hindi nakita ang booking na yan, o hindi na ito pending.",
              "error")
    else:
        db.execute(
            "UPDATE bookings SET status = ?, decline_reason = ? WHERE id = ?",
            (status, reason, booking_id))
        student = db.execute("SELECT name FROM users WHERE id = ?",
                             (booking["student_id"],)).fetchone()
        if status == "approved":
            notify(booking["student_id"],
                   f"Na-approve ni {user['name']} ang booking mo sa "
                   f"{booking['date']} {booking['time']}. Kita-kits!")
            flash(f"Na-approve mo ang booking ni {student['name']}.",
                  "success")
        else:
            notify(booking["student_id"],
                   f"Na-decline ni {user['name']} ang booking mo sa "
                   f"{booking['date']} {booking['time']}. Dahilan: {reason}")
            flash(f"Na-decline mo ang booking ni {student['name']}.",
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
        flash(f"Na-update ang status mo ({STATUS_LABELS[status]}) at "
              f"consultation hours mo ({saved} araw).", "success")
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
            "SELECT b.*, u.name AS teacher_name FROM bookings b "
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
    return render_template("admin.html", flagged=flagged, teachers=teachers)


@app.route("/admin/flagged/<int:flag_id>/delete", methods=["POST"])
@login_required("admin")
def delete_flagged(flag_id):
    db = get_db()
    db.execute("DELETE FROM flagged_registrations WHERE id = ?", (flag_id,))
    db.commit()
    flash("Natanggal na ang flagged registration.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/teacher/<int:teacher_id>/remove", methods=["POST"])
@login_required("admin")
def remove_teacher(teacher_id):
    db = get_db()
    teacher = db.execute("SELECT * FROM teachers WHERE id = ?",
                         (teacher_id,)).fetchone()
    if teacher is None:
        flash("Hindi nakita ang teacher na yan.", "error")
    else:
        db.execute("DELETE FROM bookings WHERE teacher_id = ?",
                   (teacher_id,))
        db.execute("DELETE FROM consultation_hours WHERE teacher_id = ?",
                   (teacher_id,))
        db.execute("DELETE FROM notifications WHERE user_id = ?",
                   (teacher["user_id"],))
        db.execute("DELETE FROM teachers WHERE id = ?", (teacher_id,))
        db.execute("DELETE FROM users WHERE id = ?", (teacher["user_id"],))
        db.commit()
        flash("Natanggal na ang teacher account.", "success")
    return redirect(url_for("admin_panel"))


# ---------------------------------------------------------------- startup
with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=True)
