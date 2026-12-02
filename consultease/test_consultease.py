"""Automated tests for ASAN SI MAAM (Flask test client).

Run: python test_consultease.py
Uses a throwaway database in /tmp and deletes it afterwards.
Covers the 10 required tests from the build spec, plus the
December 2026 update tests (11-18): change password, admin reset,
gender greetings, program filter + search, teacher notes, database
migration on an old-schema DB, English UI spot-check, and the
database viewer (passwords must never be shown).
Test 19: admin user management — list all users, remove student and
teacher accounts with full cleanup, admins can never be removed.
Tests 20-30 (v3): admin reports + CSV export, calendar week view,
one-time reminders, ratings, forgot password (admin-assisted and
email-token paths), double-booking + booked slots on the form,
teacher photo upload validation, ADMIN_PASSWORD from the
environment, login/logout history for the admin, and regressions
(login background, mobile table CSS, new pages return 200).
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TEST_DB = "/tmp/test_asan_si_maam.db"
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

import app as appmod

appmod.app.config["DATABASE"] = TEST_DB
appmod.app.config["TESTING"] = True
with appmod.app.app_context():
    appmod.init_db()

client = appmod.app.test_client()
passed = []
failed = []


def check(name, condition, detail=""):
    if condition:
        passed.append(name)
        print(f"  PASS: {name}")
    else:
        failed.append(name)
        print(f"  FAIL: {name} {detail}")


def db():
    conn = sqlite3.connect(TEST_DB)
    conn.row_factory = sqlite3.Row
    return conn


def login(identifier, password):
    return client.post("/login", data={
        "identifier": identifier, "password": password},
        follow_redirects=True)


def logout():
    return client.get("/logout", follow_redirects=True)


def next_weekday():
    d = datetime.now() + timedelta(days=1)
    while d.weekday() >= 5:  # Mon=0 .. Fri=4
        d += timedelta(days=1)
    return d.strftime("%Y-%m-%d")


DATE = next_weekday()
print(f"Test booking date (weekday): {DATE}")

# --- Test 1: valid teacher registration -> verified, in teacher list ---
r = client.post("/register/teacher", data={
    "name": "Maria Santos", "employee_id": "VSU-1001",
    "department": "Information Technology", "office": "Faculty Room 2",
    "email": "maria.santos@vsu.edu.ph", "password": "teacher123"},
    follow_redirects=True)
conn = db()
row = conn.execute(
    "SELECT t.verification_status, t.status FROM teachers t "
    "JOIN users u ON u.id = t.user_id WHERE u.email = ?",
    ("maria.santos@vsu.edu.ph",)).fetchone()
check("1a teacher registered + verified",
      row is not None and row["verification_status"] == "verified"
      and row["status"] == "out", str(dict(row)) if row else "no row")
check("1b teacher has default Mon-Fri hours",
      conn.execute("SELECT COUNT(*) c FROM consultation_hours").fetchone()["c"] == 5)
login("25-1-00418", "x")  # no student yet; just ensure login page works
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
logout()
login("admin", "admin123")
logout()
# student must exist before checking the list; register student first (test 4)
r = client.post("/register/student", data={
    "name": "Joshua Jay Castino", "student_number": "25-1-00418",
    "email": "joshua@vsu.edu.ph", "password": "student123"},
    follow_redirects=True)
login("25-1-00418", "student123")
r = client.get("/teachers")
check("1c verified teacher appears in student teacher list",
      b"Maria Santos" in r.data and b"Out" in r.data)
logout()

# --- Test 2: gmail registration -> rejected + flagged ---
r = client.post("/register/teacher", data={
    "name": "Peke Person", "employee_id": "VSU-9999",
    "department": "Information Technology", "office": "",
    "email": "peke@gmail.com", "password": "teacher123"},
    follow_redirects=True)
conn = db()
check("2a gmail registration rejected (no user created)",
      conn.execute("SELECT id FROM users WHERE email = ?",
                   ("peke@gmail.com",)).fetchone() is None)
check("2b gmail registration flagged for admin review",
      conn.execute("SELECT id FROM flagged_registrations WHERE email = ?",
                   ("peke@gmail.com",)).fetchone() is not None)
conn.close()

# --- Test 3: duplicate email -> rejected ---
r = client.post("/register/teacher", data={
    "name": "Maria Santos 2", "employee_id": "VSU-1002",
    "department": "Information Technology", "office": "",
    "email": "maria.santos@vsu.edu.ph", "password": "teacher123"},
    follow_redirects=True)
conn = db()
check("3 duplicate email rejected",
      conn.execute("SELECT COUNT(*) c FROM users WHERE email = ?",
                   ("maria.santos@vsu.edu.ph",)).fetchone()["c"] == 1)
conn.close()

# --- Test 4: student registration + login with student number ---
r = login("25-1-00418", "student123")
check("4 student login with student number works",
      b"My Bookings" in r.data or b"Dashboard" in r.data)

# --- Test 5: booking inside hours works, outside hours rejected ---
conn = db()
teacher_id = conn.execute("SELECT id FROM teachers").fetchone()["id"]
conn.close()
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "14:00", "purpose": "Ask a question",
    "message": "Question about OOP."}, follow_redirects=True)
conn = db()
b1 = conn.execute(
    "SELECT * FROM bookings WHERE student_id = (SELECT id FROM users "
    "WHERE student_number = '25-1-00418') AND time = '14:00'").fetchone()
check("5a booking inside consultation hours works",
      b1 is not None and b1["status"] == "pending",
      str(dict(b1)) if b1 else "no booking")
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "08:00", "purpose": "Ask a question",
    "message": ""}, follow_redirects=True)
check("5b booking outside consultation hours rejected",
      conn.execute("SELECT COUNT(*) c FROM bookings WHERE time = '08:00'"
                   ).fetchone()["c"] == 0)
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "14:00", "purpose": "Follow-up",
    "message": ""}, follow_redirects=True)
check("5c double-booking same teacher/date/time rejected",
      conn.execute("SELECT COUNT(*) c FROM bookings WHERE time = '14:00'"
                   ).fetchone()["c"] == 1)
booking_id = b1["id"]
conn.close()

# --- Test 6: teacher approves -> student sees Approved ---
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.post(f"/teacher/bookings/{booking_id}/approve",
                follow_redirects=True)
check("6a teacher approve succeeds", b"You approved the booking" in r.data)
logout()
login("25-1-00418", "student123")
r = client.get("/my-bookings")
check("6b student sees Approved booking", b"approved" in r.data.lower())
# notifications: student should have an approval notification
r = client.get("/notifications")
check("6c student got approval notification", b"approved your booking" in r.data)

# --- Test 7: student cancels -> Cancelled ---
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "15:00", "purpose": "Follow-up",
    "message": ""}, follow_redirects=True)
conn = db()
b2 = conn.execute("SELECT id FROM bookings WHERE time = '15:00'").fetchone()
conn.close()
r = client.post(f"/bookings/{b2['id']}/cancel", follow_redirects=True)
conn = db()
check("7 student cancel -> Cancelled",
      conn.execute("SELECT status FROM bookings WHERE id = ?",
                   (b2["id"],)).fetchone()["status"] == "cancelled")
conn.close()

# --- Test 8: auto-decline of a Pending booking older than 24h ---
conn = db()
old_time = (datetime.now() - timedelta(hours=25)).strftime("%Y-%m-%d %H:%M:%S")
student_id = conn.execute(
    "SELECT id FROM users WHERE student_number = '25-1-00418'").fetchone()["id"]
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "message, status, created_at) VALUES (?, ?, ?, '14:30', "
    "'Ask a question', '', 'pending', ?)",
    (student_id, teacher_id, DATE, old_time))
conn.commit()
old_id = conn.execute("SELECT id FROM bookings WHERE time = '14:30'"
                      ).fetchone()["id"]
conn.close()
client.get("/teachers")  # any page load triggers the AI Admin sweep
conn = db()
row = conn.execute(
    "SELECT status, decline_reason, teacher_note FROM bookings WHERE id = ?",
    (old_id,)).fetchone()
check("8a old Pending booking auto-declined after page load",
      row["status"] == "declined", str(dict(row)))
check("8b auto-decline reason is correct",
      row["decline_reason"] == appmod.AUTO_DECLINE_REASON)
check("8d auto-decline sets the teacher note too",
      row["teacher_note"] == appmod.AUTO_DECLINE_REASON)
notif = conn.execute(
    "SELECT message FROM notifications WHERE user_id = ? "
    "ORDER BY id DESC LIMIT 1", (student_id,)).fetchone()
check("8c student notified about auto-decline",
      notif is not None and "auto-declined" in notif["message"].lower())
conn.close()

# --- Test 9: teacher sets status -> it changes on the student list ---
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
form = {"status": "available"}
for day in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]:
    form[f"on_{day}"] = "on"
    form[f"start_{day}"] = "13:00"
    form[f"end_{day}"] = "16:00"
r = client.post("/teacher/availability", data=form, follow_redirects=True)
check("9a teacher sets status to Available", b"Available" in r.data)
logout()
login("25-1-00418", "student123")
r = client.get("/teachers")
check("9b student list shows teacher as Available",
      b"Maria Santos" in r.data and b"Available" in r.data)

# --- Test 10: wrong-role access blocked ---
r = client.get("/teacher/bookings", follow_redirects=False)
check("10 student cannot open teacher bookings page (redirected)",
      r.status_code == 302 and "/dashboard" in r.headers.get("Location", ""),
      f"status={r.status_code} loc={r.headers.get('Location')}")
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.get("/teachers", follow_redirects=False)
check("10b teacher cannot open student-only teacher list (redirected)",
      r.status_code == 302, f"status={r.status_code}")
r = client.get("/admin", follow_redirects=False)
check("10c teacher cannot open admin panel (redirected)",
      r.status_code == 302, f"status={r.status_code}")

# --- Extra: every page returns 200 for the right role ---
logout()
login("25-1-00418", "student123")
for path in ["/dashboard", "/teachers", "/my-bookings", "/history",
             "/notifications", "/change-password"]:
    r = client.get(path)
    check(f"page 200 student {path}", r.status_code == 200,
          f"status={r.status_code}")
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
for path in ["/dashboard", "/teacher/bookings", "/teacher/availability",
             "/history", "/notifications", "/change-password"]:
    r = client.get(path)
    check(f"page 200 teacher {path}", r.status_code == 200,
          f"status={r.status_code}")
logout()
login("admin", "admin123")
r = client.get("/admin")
check("page 200 admin /admin", r.status_code == 200,
      f"status={r.status_code}")
logout()
r = client.get("/login")
check("page 200 anonymous /login", r.status_code == 200)

# --- Test 11: change password (correct + wrong current password) ---
STUDENT_PW = "student123"
logout()
login("25-1-00418", STUDENT_PW)
r = client.post("/change-password", data={
    "current_password": "wrongpass", "new_password": "newpass123",
    "confirm_password": "newpass123"}, follow_redirects=True)
check("11a wrong current password rejected",
      b"current password is incorrect" in r.data.lower())
r = client.post("/change-password", data={
    "current_password": STUDENT_PW, "new_password": "newpass123",
    "confirm_password": "different"}, follow_redirects=True)
check("11b mismatched new passwords rejected",
      b"do not match" in r.data.lower())
r = client.post("/change-password", data={
    "current_password": STUDENT_PW, "new_password": "newpass123",
    "confirm_password": "newpass123"}, follow_redirects=True)
check("11c correct change succeeds",
      b"password has been changed" in r.data.lower())
STUDENT_PW = "newpass123"
logout()
r = login("25-1-00418", STUDENT_PW)
check("11d login with new password works",
      b"My Bookings" in r.data or b"Dashboard" in r.data)
logout()
r = login("25-1-00418", "student123")
check("11e old password no longer works",
      b"My Bookings" not in r.data and b"Dashboard" not in r.data)

# --- Test 12: admin resets a user's password ---
logout()
login("admin", "admin123")
conn = db()
student_row = conn.execute(
    "SELECT id FROM users WHERE student_number = '25-1-00418'").fetchone()
conn.close()
r = client.post(f"/admin/user/{student_row['id']}/reset-password",
                data={"new_password": "resetpass123"}, follow_redirects=True)
check("12a admin reset succeeds",
      b"password of" in r.data.lower() and b"has been reset" in r.data.lower())
STUDENT_PW = "resetpass123"
logout()
r = login("25-1-00418", STUDENT_PW)
check("12b student can log in with the reset password",
      b"My Bookings" in r.data or b"Dashboard" in r.data)

# --- Test 13: gender greeting (Ma'am / Sir + first name) ---
for name, emp, dept, email, gender, program in [
        ("Ana Cruz", "VSU-1003", "Education", "ana.cruz@vsu.edu.ph",
         "Female", "BEED"),
        ("Jose Dela Cruz", "VSU-1004", "Accountancy",
         "jose.delacruz@vsu.edu.ph", "Male", "BSA"),
        ("Liza Ramos", "VSU-1005", "Information Technology",
         "liza.ramos@vsu.edu.ph", "Female", "BSIT")]:
    r = client.post("/register/teacher", data={
        "name": name, "employee_id": emp, "department": dept, "office": "",
        "email": email, "password": "teacher123", "gender": gender,
        "program": program}, follow_redirects=True)
logout()
login("25-1-00418", STUDENT_PW)
r = client.get("/teachers")
# NOTE: Jinja HTML-escapes the apostrophe in "Ma'am" as &#39; in the
# rendered page (the browser still shows it as Ma'am), so the tests
# below check for the escaped form.
check("13a female teacher shown as Ma'am + first name",
      b"Ma&#39;am Ana" in r.data and b"Ma&#39;am Liza" in r.data)
check("13b male teacher shown as Sir + first name",
      b"Sir Jose" in r.data)
check("13c greeting uses first name only (not full name)",
      b"Ma&#39;am Ana Cruz" not in r.data
      and b"Sir Jose Dela Cruz" not in r.data)
check("13d program is shown on the teacher list",
      b"BEED" in r.data and b"BSA" in r.data and b"BSIT" in r.data)

# --- Test 14: program filter + search (combined) ---
r = client.get("/teachers?program=BEED")
check("14a program filter BEED shows only Ana",
      b"Ma&#39;am Ana" in r.data and b"Sir Jose" not in r.data
      and b"Ma&#39;am Liza" not in r.data)
r = client.get("/teachers?program=BSIT")
check("14b program filter BSIT shows only Liza",
      b"Ma&#39;am Liza" in r.data and b"Ma&#39;am Ana" not in r.data
      and b"Sir Jose" not in r.data)
r = client.get("/teachers?q=santos")
check("14c search by name finds Maria Santos",
      b"Maria Santos" in r.data and b"Ma&#39;am Ana" not in r.data)
r = client.get("/teachers?q=jose")
check("14d search by name finds Jose",
      b"Sir Jose" in r.data and b"Ma&#39;am Ana" not in r.data)
r = client.get("/teachers?program=BSA&q=jose")
check("14e combined filter + search finds Jose",
      b"Sir Jose" in r.data)
r = client.get("/teachers?program=BEED&q=jose")
check("14f combined filter + search excludes Jose under BEED",
      b"Sir Jose" not in r.data)
logout()

# --- Test 15: teacher note visible on approved AND declined bookings ---
login("25-1-00418", STUDENT_PW)
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "13:00", "purpose": "Ask a question",
    "message": ""}, follow_redirects=True)
conn = db()
b3 = conn.execute("SELECT id FROM bookings WHERE time = '13:00'"
                  ).fetchone()
conn.close()
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.post(f"/teacher/bookings/{b3['id']}/approve",
                data={"note": "See you at the faculty room."},
                follow_redirects=True)
logout()
login("25-1-00418", STUDENT_PW)
r = client.get("/my-bookings")
check("15a student sees teacher note on approved booking",
      b"See you at the faculty room." in r.data)
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "15:30", "purpose": "Follow-up",
    "message": ""}, follow_redirects=True)
conn = db()
b4 = conn.execute("SELECT id FROM bookings WHERE time = '15:30'"
                  ).fetchone()
conn.close()
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.post(f"/teacher/bookings/{b4['id']}/decline",
                data={"reason": "In a meeting",
                      "note": "Please book tomorrow instead."},
                follow_redirects=True)
logout()
login("25-1-00418", STUDENT_PW)
r = client.get("/my-bookings")
check("15b student sees teacher note on declined booking",
      b"Please book tomorrow instead." in r.data)
r = client.get("/history")
check("15c declined note also visible in history",
      b"Please book tomorrow instead." in r.data)
logout()

# --- Test 17: English UI spot-check + login page has no admin note ---
templates_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "templates")
tagalog_strings = ["Paki-approve", "Na-approve", "Mag-book", "Kamusta",
                   "Mag-register", "Mag-login", "Wala ka pang",
                   "Sigurado ka", "Dahilan", "Hal. ", "Pumili ka",
                   "I-set", "I-save", "hanggang", "Gumawa ng Account",
                   "Tanggalin", "Buong Pangalan", "Naka-logout",
                   "Mali ang"]
found = []
for fname in os.listdir(templates_dir):
    with open(os.path.join(templates_dir, fname), encoding="utf-8") as fh:
        text = fh.read()
    for tag in tagalog_strings:
        if tag in text:
            found.append(f"{fname}:{tag}")
check("17a no Tagalog strings left in templates", not found, str(found))
with open(os.path.join(templates_dir, "login.html"),
          encoding="utf-8") as fh:
    login_text = fh.read()
check("17b login page shows no default admin credentials",
      "admin123" not in login_text and "Super admin" not in login_text)
app_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
with open(app_path, encoding="utf-8") as fh:
    app_text = fh.read()
bad_in_app = [t for t in ["Na-approve", "Kamusta", "Mag-book",
                         "Paki-approve", "Mali ang", "Naka-logout"]
              if t in app_text]
check("17c no Tagalog flash/notification strings left in app.py",
      not bad_in_app, str(bad_in_app))

# --- Test 18: view_database.py never shows passwords ---
tmpdir = tempfile.mkdtemp()
try:
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "view_database.py"), tmpdir)
    tmp_db = os.path.join(tmpdir, "consultease.db")
    appmod.app.config["DATABASE"] = tmp_db
    with appmod.app.app_context():
        appmod.init_db()
    conn = sqlite3.connect(tmp_db)
    test_hash = "pbkdf2:sha256:TESTHASHSECRET999"
    conn.execute(
        "INSERT INTO users (name, email, password, role, student_number) "
        "VALUES ('Test User', 'test@vsu.edu.ph', ?, 'student', '99-9-99999')",
        (test_hash,))
    conn.commit()
    conn.close()
    proc = subprocess.run([sys.executable, "view_database.py"],
                          cwd=tmpdir, capture_output=True, text=True)
    check("18a viewer runs cleanly", proc.returncode == 0,
          proc.stderr[:200])
    check("18b viewer shows the user name", "Test User" in proc.stdout)
    check("18c viewer NEVER shows the password hash",
          "TESTHASHSECRET999" not in proc.stdout)
finally:
    appmod.app.config["DATABASE"] = TEST_DB
    shutil.rmtree(tmpdir, ignore_errors=True)

# --- Test 19: admin user management (list all users + remove accounts) ---
logout()
login("admin", "admin123")
r = client.get("/admin")
check("19a admin panel lists all users incl. students",
      b"All Users" in r.data and b"Joshua Jay Castino" in r.data
      and b"25-1-00418" in r.data and b"Maria Santos" in r.data)
check("19b admin list never shows a password hash",
      b"pbkdf2" not in r.data and b"scrypt" not in r.data)

# remove a student: create one with a booking first
conn = db()
conn.execute(
    "INSERT INTO users (name, email, password, role, student_number) "
    "VALUES ('Temp Student', 'temp@vsu.edu.ph', 'x', 'student', "
    "'25-1-00999')")
temp_student_id = conn.execute(
    "SELECT id FROM users WHERE email = 'temp@vsu.edu.ph'").fetchone()["id"]
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES (?, ?, ?, '14:00', 'Ask a question', "
    "'pending', '2026-12-02 10:00:00')",
    (temp_student_id, teacher_id, DATE))
conn.commit()
conn.close()
r = client.post(f"/admin/user/{temp_student_id}/remove",
                follow_redirects=True)
conn = db()
gone = conn.execute("SELECT id FROM users WHERE id = ?",
                    (temp_student_id,)).fetchone() is None
bookings_gone = conn.execute(
    "SELECT COUNT(*) c FROM bookings WHERE student_id = ?",
    (temp_student_id,)).fetchone()["c"] == 0
conn.close()
check("19c admin removes a student account",
      gone and b"has been removed" in r.data.lower())
check("19d removed student's bookings are deleted too", bookings_gone)

# remove a teacher via the new unified route (teacher row + hours +
# bookings must go too)
r = client.post("/register/teacher", data={
    "name": "Temp Teacher", "employee_id": "VSU-1999",
    "department": "Information Technology", "office": "",
    "email": "temp.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Female", "program": "BSIT"}, follow_redirects=True)
conn = db()
temp_teacher = conn.execute(
    "SELECT t.id AS tid, u.id AS uid FROM teachers t JOIN users u "
    "ON u.id = t.user_id WHERE u.email = 'temp.teacher@vsu.edu.ph'"
    ).fetchone()
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES ((SELECT id FROM users WHERE "
    "student_number = '25-1-00418'), ?, ?, '14:00', 'Ask a question', "
    "'pending', '2026-12-02 10:00:00')",
    (temp_teacher["tid"], DATE))
conn.commit()
conn.close()
r = client.post(f"/admin/user/{temp_teacher['uid']}/remove",
                follow_redirects=True)
conn = db()
user_gone = conn.execute("SELECT id FROM users WHERE id = ?",
                         (temp_teacher["uid"],)).fetchone() is None
teacher_gone = conn.execute("SELECT id FROM teachers WHERE id = ?",
                            (temp_teacher["tid"],)).fetchone() is None
hours_gone = conn.execute(
    "SELECT COUNT(*) c FROM consultation_hours WHERE teacher_id = ?",
    (temp_teacher["tid"],)).fetchone()["c"] == 0
teacher_bookings_gone = conn.execute(
    "SELECT COUNT(*) c FROM bookings WHERE teacher_id = ?",
    (temp_teacher["tid"],)).fetchone()["c"] == 0
conn.close()
check("19e admin removes a teacher (user + teacher row gone)",
      user_gone and teacher_gone and b"has been removed" in r.data.lower())
check("19f removed teacher's hours and bookings are deleted too",
      hours_gone and teacher_bookings_gone)

# legacy teacher-remove route still works
r = client.post("/register/teacher", data={
    "name": "Old Teacher", "employee_id": "VSU-1998",
    "department": "Information Technology", "office": "",
    "email": "old.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Male", "program": "BSIT"}, follow_redirects=True)
conn = db()
old_tid = conn.execute(
    "SELECT t.id FROM teachers t JOIN users u ON u.id = t.user_id "
    "WHERE u.email = 'old.teacher@vsu.edu.ph'").fetchone()["id"]
conn.close()
r = client.post(f"/admin/teacher/{old_tid}/remove", follow_redirects=True)
conn = db()
legacy_gone = conn.execute("SELECT id FROM teachers WHERE id = ?",
                           (old_tid,)).fetchone() is None
conn.close()
check("19g legacy teacher-remove route still works", legacy_gone)

# admin cannot delete self or another admin
conn = db()
admin_id = conn.execute("SELECT id FROM users WHERE email = 'admin'"
                        ).fetchone()["id"]
conn.execute(
    "INSERT INTO users (name, email, password, role) VALUES "
    "('Second Admin', 'admin2', 'x', 'admin')")
second_admin_id = conn.execute(
    "SELECT id FROM users WHERE email = 'admin2'").fetchone()["id"]
conn.commit()
conn.close()
r = client.post(f"/admin/user/{admin_id}/remove", follow_redirects=True)
conn = db()
self_alive = conn.execute("SELECT id FROM users WHERE id = ?",
                          (admin_id,)).fetchone() is not None
conn.close()
check("19h admin cannot remove their own account",
      self_alive and b"cannot be removed" in r.data.lower())
r = client.post(f"/admin/user/{second_admin_id}/remove",
                follow_redirects=True)
conn = db()
other_alive = conn.execute("SELECT id FROM users WHERE id = ?",
                           (second_admin_id,)).fetchone() is not None
conn.close()
check("19i admin cannot remove another admin account",
      other_alive and b"cannot be removed" in r.data.lower())

# a student cannot remove anyone (role block)
logout()
login("25-1-00418", STUDENT_PW)
r = client.post(f"/admin/user/{admin_id}/remove", follow_redirects=False)
check("19j student cannot use the admin remove route (redirected)",
      r.status_code == 302, f"status={r.status_code}")
logout()
login("admin", "admin123")

# --- Test 16: migration on an old-schema database (runs last) ---
OLD_DB = "/tmp/test_old_schema.db"
if os.path.exists(OLD_DB):
    os.remove(OLD_DB)
old_conn = sqlite3.connect(OLD_DB)
old_conn.executescript("""
    CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
        role TEXT NOT NULL, student_number TEXT UNIQUE,
        employee_id TEXT UNIQUE);
    CREATE TABLE teachers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL, department TEXT NOT NULL,
        office TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'out',
        verification_status TEXT NOT NULL DEFAULT 'verified',
        FOREIGN KEY (user_id) REFERENCES users(id));
    CREATE TABLE consultation_hours (
        id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
        day TEXT NOT NULL, start_time TEXT NOT NULL, end_time TEXT NOT NULL,
        FOREIGN KEY (teacher_id) REFERENCES teachers(id));
    CREATE TABLE bookings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
        teacher_id INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL,
        purpose TEXT NOT NULL, message TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        decline_reason TEXT DEFAULT '', created_at TEXT NOT NULL,
        FOREIGN KEY (student_id) REFERENCES users(id),
        FOREIGN KEY (teacher_id) REFERENCES teachers(id));
    CREATE TABLE notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        message TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id));
    CREATE TABLE flagged_registrations (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        email TEXT NOT NULL, employee_id TEXT NOT NULL,
        department TEXT NOT NULL, reason TEXT NOT NULL,
        created_at TEXT NOT NULL);
""")
old_conn.execute(
    "INSERT INTO users (name, email, password, role, employee_id) "
    "VALUES ('Old Teacher', 'old@vsu.edu.ph', 'hash-old', 'teacher', "
    "'VSU-0001')")
old_conn.execute(
    "INSERT INTO teachers (user_id, department, office) "
    "VALUES (1, 'Information Technology', 'Room 1')")
old_conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES (1, 1, '2026-12-03', '14:00', "
    "'Ask a question', 'pending', '2026-12-02 10:00:00')")
old_conn.commit()
cols_before = [r[1] for r in old_conn.execute(
    "PRAGMA table_info(teachers)").fetchall()]
old_conn.close()
check("16-pre old DB really lacks the new columns",
      "gender" not in cols_before and "program" not in cols_before)
appmod.app.config["DATABASE"] = OLD_DB
with appmod.app.app_context():
    appmod.init_db()
conn = sqlite3.connect(OLD_DB)
conn.row_factory = sqlite3.Row
t_cols = [r["name"] for r in conn.execute(
    "PRAGMA table_info(teachers)").fetchall()]
b_cols = [r["name"] for r in conn.execute(
    "PRAGMA table_info(bookings)").fetchall()]
check("16a migration adds teachers.gender", "gender" in t_cols)
check("16b migration adds teachers.program", "program" in t_cols)
check("16c migration adds bookings.teacher_note", "teacher_note" in b_cols)
check("16d old teacher data survives migration",
      conn.execute("SELECT name FROM users WHERE id = 1"
                   ).fetchone()["name"] == "Old Teacher")
check("16e old booking data survives migration",
      conn.execute("SELECT status FROM bookings WHERE id = 1"
                   ).fetchone()["status"] == "pending")
conn.close()
with appmod.app.app_context():
    appmod.init_db()  # second run must not fail (idempotent migration)
check("16f migration is idempotent (second init_db run does not fail)",
      True)
os.remove(OLD_DB)
appmod.app.config["DATABASE"] = TEST_DB

# ================= v3 tests (20-30) =================
# State at this point: student 25-1-00418 exists, STUDENT_PW is the
# current student password ("resetpass123" from test 12); teacher
# Maria Santos (teacher_id) exists; booking b1 (DATE 14:00) is
# approved; b3 (DATE 13:00) is approved.

# --- Test 20: admin reports page + CSV export ---
logout()
login("admin", "admin123")
r = client.get("/admin/reports")
check("20a admin reports page loads",
      r.status_code == 200 and b"Reports" in r.data
      and b"Bookings per Program" in r.data
      and b"Bookings per Teacher" in r.data
      and b"Bookings per Month" in r.data, f"status={r.status_code}")
check("20b reports show the current month row",
      datetime.now().strftime("%Y-%m").encode() in r.data)
r = client.get("/admin/reports/export.csv")
check("20c admin CSV export works",
      r.status_code == 200 and b"Booking ID" in r.data
      and b"Maria Santos" in r.data, f"status={r.status_code}")
check("20d CSV export has an attachment filename",
      "asan-si-maam-bookings.csv" in r.headers.get(
          "Content-Disposition", ""))
logout()
login("25-1-00418", STUDENT_PW)
r = client.get("/admin/reports", follow_redirects=False)
check("20e student cannot open reports (redirected)",
      r.status_code == 302, f"status={r.status_code}")
r = client.get("/admin/reports/export.csv", follow_redirects=False)
check("20f student cannot export CSV (redirected)",
      r.status_code == 302, f"status={r.status_code}")
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.get("/admin/reports", follow_redirects=False)
check("20g teacher cannot open reports (redirected)",
      r.status_code == 302, f"status={r.status_code}")
logout()

# --- Test 21: calendar week view ---
login("25-1-00418", STUDENT_PW)
conn = db()
student_id = conn.execute(
    "SELECT id FROM users WHERE student_number = '25-1-00418'"
    ).fetchone()["id"]
today_str = datetime.now().strftime("%Y-%m-%d")
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES (?, ?, ?, '14:00', 'Ask a question', "
    "'approved', ?)",
    (student_id, teacher_id, today_str,
     datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
conn.commit()
conn.close()
r = client.get("/calendar")
check("21a student calendar loads and shows today's booking",
      r.status_code == 200 and b"Consultation Calendar" in r.data
      and b"14:00" in r.data and b"Maria Santos" in r.data,
      f"status={r.status_code}")
r = client.get("/calendar?week=1")
check("21b calendar next week loads",
      r.status_code == 200 and b"Previous Week" in r.data,
      f"status={r.status_code}")
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.get("/calendar")
check("21c teacher calendar shows the student name",
      r.status_code == 200 and b"Joshua Jay Castino" in r.data,
      f"status={r.status_code}")
logout()
login("admin", "admin123")
r = client.get("/admin/login-history")
check("21d admin can open login history (sanity, v3 #10)",
      r.status_code == 200, f"status={r.status_code}")
r = client.get("/calendar")
check("21e admin calendar loads", r.status_code == 200,
      f"status={r.status_code}")
logout()
r = client.get("/calendar", follow_redirects=False)
check("21f anonymous user cannot open calendar (redirected)",
      r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      f"status={r.status_code} loc={r.headers.get('Location')}")

# --- Test 22: one-time reminder for a consultation within 2 hours ---
login("25-1-00418", STUDENT_PW)
conn = db()
student_id = conn.execute(
    "SELECT id FROM users WHERE student_number = '25-1-00418'"
    ).fetchone()["id"]
teacher_user_id = conn.execute(
    "SELECT user_id FROM teachers WHERE id = ?", (teacher_id,)
    ).fetchone()["user_id"]
start = datetime.now() + timedelta(hours=1)
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES (?, ?, ?, ?, 'Ask a question', "
    "'approved', ?)",
    (student_id, teacher_id, start.strftime("%Y-%m-%d"),
     start.strftime("%H:%M"),
     datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
conn.commit()
rem_booking_id = conn.execute(
    "SELECT id FROM bookings WHERE student_id = ? AND status = 'approved' "
    "ORDER BY id DESC LIMIT 1", (student_id,)).fetchone()["id"]
before_s = conn.execute(
    "SELECT COUNT(*) c FROM notifications WHERE user_id = ? "
    "AND message LIKE 'Reminder:%'", (student_id,)).fetchone()["c"]
before_t = conn.execute(
    "SELECT COUNT(*) c FROM notifications WHERE user_id = ? "
    "AND message LIKE 'Reminder:%'", (teacher_user_id,)).fetchone()["c"]
conn.close()
r = client.get("/dashboard")  # page load triggers the reminder sweep
conn = db()
after_s = conn.execute(
    "SELECT COUNT(*) c FROM notifications WHERE user_id = ? "
    "AND message LIKE 'Reminder:%'", (student_id,)).fetchone()["c"]
after_t = conn.execute(
    "SELECT COUNT(*) c FROM notifications WHERE user_id = ? "
    "AND message LIKE 'Reminder:%'", (teacher_user_id,)).fetchone()["c"]
flag = conn.execute("SELECT reminder_sent FROM bookings WHERE id = ?",
                    (rem_booking_id,)).fetchone()["reminder_sent"]
msg = conn.execute(
    "SELECT message FROM notifications WHERE user_id = ? "
    "AND message LIKE 'Reminder:%' ORDER BY id DESC LIMIT 1",
    (student_id,)).fetchone()
conn.close()
check("22a reminder created for the student once",
      after_s == before_s + 1, f"before={before_s} after={after_s}")
check("22b reminder created for the teacher too",
      after_t == before_t + 1, f"before={before_t} after={after_t}")
check("22c reminder message names the teacher",
      msg is not None and "Maria Santos" in msg["message"], str(msg))
check("22d reminder_sent flag is set", flag == 1, f"flag={flag}")
r = client.get("/dashboard")  # second page load: must NOT remind again
conn = db()
again_s = conn.execute(
    "SELECT COUNT(*) c FROM notifications WHERE user_id = ? "
    "AND message LIKE 'Reminder:%'", (student_id,)).fetchone()["c"]
conn.close()
check("22e second page load sends no duplicate reminder",
      again_s == after_s, f"after={after_s} again={again_s}")
# A booking starting in 3 hours must NOT be reminded yet.
conn = db()
far = datetime.now() + timedelta(hours=3)
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES (?, ?, ?, ?, 'Ask a question', "
    "'approved', ?)",
    (student_id, teacher_id, far.strftime("%Y-%m-%d"),
     far.strftime("%H:%M"),
     datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
far_id = conn.execute(
    "SELECT id FROM bookings WHERE student_id = ? AND status = 'approved' "
    "ORDER BY id DESC LIMIT 1", (student_id,)).fetchone()["id"]
conn.commit()
conn.close()
client.get("/dashboard")
conn = db()
far_flag = conn.execute("SELECT reminder_sent FROM bookings WHERE id = ?",
                        (far_id,)).fetchone()["reminder_sent"]
conn.close()
check("22f booking starting in 3 hours is not reminded yet",
      far_flag == 0, f"flag={far_flag}")
logout()

# --- Test 23: ratings ---
conn = db()
conn.execute("UPDATE bookings SET status = 'done' WHERE id = ?",
             (booking_id,))
conn.commit()
conn.close()
login("25-1-00418", STUDENT_PW)
r = client.post(f"/bookings/{booking_id}/rate",
                data={"stars": "5", "comment": "Great consultation!"},
                follow_redirects=True)
check("23a student rates a finished booking",
      b"rating has been saved" in r.data.lower())
conn = db()
rating = conn.execute("SELECT * FROM ratings WHERE booking_id = ?",
                      (booking_id,)).fetchone()
conn.close()
check("23b rating row stored (5 stars, comment)",
      rating is not None and rating["stars"] == 5
      and rating["comment"] == "Great consultation!",
      str(dict(rating)) if rating else "no rating")
r = client.post(f"/bookings/{booking_id}/rate",
                data={"stars": "4", "comment": "Second try"},
                follow_redirects=True)
conn = db()
count_r = conn.execute(
    "SELECT COUNT(*) c FROM ratings WHERE booking_id = ?",
    (booking_id,)).fetchone()["c"]
conn.close()
check("23c second rating for the same booking is rejected",
      count_r == 1 and b"already rated" in r.data.lower())
r = client.get("/teachers")
check("23d teacher list shows the average rating",
      b"5.0" in r.data and b"1 rating" in r.data)
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.get("/teacher/bookings")
check("23e teacher sees the rating and comment on their bookings",
      b"Great consultation!" in r.data)
r = client.get("/dashboard")
check("23f teacher dashboard shows average rating",
      b"5.0" in r.data)
# A pending booking cannot be rated: make one first.
conn = db()
conn.execute(
    "INSERT INTO bookings (student_id, teacher_id, date, time, purpose, "
    "status, created_at) VALUES (?, ?, ?, '13:30', 'Ask a question', "
    "'pending', ?)",
    (student_id, teacher_id, DATE,
     datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
conn.commit()
pend = conn.execute(
    "SELECT id FROM bookings WHERE student_id = ? AND status = 'pending' "
    "ORDER BY id DESC LIMIT 1", (student_id,)).fetchone()
conn.close()
logout()
login("25-1-00418", STUDENT_PW)
if pend is not None:
    r = client.post(f"/bookings/{pend['id']}/rate",
                    data={"stars": "5", "comment": "Too early"},
                    follow_redirects=True)
    conn = db()
    pend_rated = conn.execute(
        "SELECT COUNT(*) c FROM ratings WHERE booking_id = ?",
        (pend["id"],)).fetchone()["c"]
    conn.close()
    check("23g pending booking cannot be rated",
          pend_rated == 0 and b"only rate" in r.data.lower())
else:
    check("23g pending booking cannot be rated (no pending found)",
          False, "no pending booking in DB")
logout()

# --- Test 24: forgot password, admin-assisted path (no email) ---
# Email is NOT configured in tests, so the request must go to the admin.
r = client.post("/forgot-password",
                data={"identifier": "25-1-00418"}, follow_redirects=True)
check("24a forgot-password request accepted without email",
      b"super admin" in r.data.lower())
conn = db()
req = conn.execute(
    "SELECT * FROM reset_requests WHERE user_id = ? AND used = 0 "
    "AND token_hash IS NULL ORDER BY id DESC LIMIT 1",
    (student_id,)).fetchone()
conn.close()
check("24b admin-assisted reset request is stored",
      req is not None, "no reset request row")
logout()
login("admin", "admin123")
r = client.get("/admin")
check("24c admin panel lists the reset request",
      b"Password Reset Requests" in r.data
      and b"Joshua Jay Castino" in r.data)
r = client.post(f"/admin/reset-requests/{req['id']}/fulfill",
                data={"new_password": "temp1234"}, follow_redirects=True)
check("24d admin fulfills the request with a temporary password",
      b"has been reset" in r.data.lower())
conn = db()
used = conn.execute("SELECT used FROM reset_requests WHERE id = ?",
                    (req["id"],)).fetchone()["used"]
conn.close()
check("24e fulfilled request is marked done", used == 1, f"used={used}")
STUDENT_PW = "temp1234"
logout()
r = login("25-1-00418", STUDENT_PW)
check("24f student can log in with the temporary password",
      b"My Bookings" in r.data or b"Dashboard" in r.data)
logout()
r = client.post("/forgot-password",
                data={"identifier": "nobody@vsu.edu.ph"},
                follow_redirects=True)
check("24g unknown identifier gets the generic message (no leak)",
      b"If an account" in r.data)
conn = db()
ghost = conn.execute(
    "SELECT COUNT(*) c FROM reset_requests WHERE email = ?",
    ("nobody@vsu.edu.ph",)).fetchone()["c"]
conn.close()
check("24h unknown identifier creates no reset request", ghost == 0)

# --- Test 25: forgot password, email token path (mocked email) ---
import re as _re
real_send_email = appmod.send_email
sent_links = []


def fake_send_email(to_email, subject, body):
    sent_links.append(body)
    return True


appmod.send_email = fake_send_email
os.environ["MAIL_USERNAME"] = "test@gmail.com"
os.environ["MAIL_PASSWORD"] = "app-password-here"
try:
    r = client.post("/forgot-password",
                    data={"identifier": "25-1-00418"}, follow_redirects=True)
    check("25a email path sends a reset link",
          b"reset link" in r.data.lower() and len(sent_links) == 1)
    token = None
    if sent_links:
        m = _re.search(r"/reset-password/([A-Za-z0-9_\-]+)", sent_links[0])
        token = m.group(1) if m else None
    check("25b reset link contains a token", token is not None)
    conn = db()
    token_row = conn.execute(
        "SELECT * FROM reset_requests WHERE user_id = ? AND used = 0 "
        "AND token_hash IS NOT NULL ORDER BY id DESC LIMIT 1",
        (student_id,)).fetchone()
    admin_row = conn.execute(
        "SELECT COUNT(*) c FROM reset_requests WHERE user_id = ? "
        "AND used = 0 AND token_hash IS NULL",
        (student_id,)).fetchone()["c"]
    conn.close()
    check("25c token request stored hashed with an expiry",
          token_row is not None and token_row["expires_at"] is not None
          and token_row["token_hash"] != token, "no token row")
    check("25d email path creates no admin-assisted request",
          admin_row == 0, f"admin_rows={admin_row}")
    if token:
        r = client.get(f"/reset-password/{token}")
        check("25e reset link page loads", r.status_code == 200,
              f"status={r.status_code}")
        r = client.post(f"/reset-password/{token}",
                        data={"new_password": "tokenpass123",
                              "confirm_password": "tokenpass123"},
                        follow_redirects=True)
        check("25f reset with the token works",
              b"password has been reset" in r.data.lower())
        STUDENT_PW = "tokenpass123"
        r = login("25-1-00418", STUDENT_PW)
        check("25g login works with the token-reset password",
              b"My Bookings" in r.data or b"Dashboard" in r.data)
        logout()
        r = client.get(f"/reset-password/{token}", follow_redirects=True)
        check("25h used token cannot be used twice",
              b"invalid or has expired" in r.data.lower())
    # An expired token is rejected.
    conn = db()
    conn.execute(
        "INSERT INTO reset_requests (user_id, email, token_hash, "
        "expires_at, used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
        (student_id, "joshua@vsu.edu.ph",
         appmod._hash_token("expiredtoken123"),
         (datetime.now() - timedelta(hours=2)).strftime(
             "%Y-%m-%d %H:%M:%S"),
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()
    r = client.get("/reset-password/expiredtoken123", follow_redirects=True)
    check("25i expired token is rejected",
          b"invalid or has expired" in r.data.lower())
finally:
    appmod.send_email = real_send_email
    os.environ.pop("MAIL_USERNAME", None)
    os.environ.pop("MAIL_PASSWORD", None)

# --- Test 26: double-booking + booked slots shown on the form ---
login("25-1-00418", STUDENT_PW)
r = client.get(f"/book/{teacher_id}")
check("26a booking form shows already-booked times",
      b"Already booked" in r.data and b"13:00" in r.data)
r = client.post(f"/book/{teacher_id}", data={
    "date": DATE, "time": "13:00", "purpose": "Follow-up",
    "message": ""}, follow_redirects=True)
conn = db()
count_1300 = conn.execute(
    "SELECT COUNT(*) c FROM bookings WHERE teacher_id = ? AND date = ? "
    "AND time = '13:00' AND status IN ('pending', 'approved')",
    (teacher_id, DATE)).fetchone()["c"]
conn.close()
check("26b double-booking the same slot is rejected",
      count_1300 == 1 and b"already booked" in r.data.lower())
# Same date/time with a DIFFERENT teacher is fine.
conn = db()
ana_id = conn.execute(
    "SELECT t.id FROM teachers t JOIN users u ON u.id = t.user_id "
    "WHERE u.email = 'ana.cruz@vsu.edu.ph'").fetchone()["id"]
conn.close()
r = client.post(f"/book/{ana_id}", data={
    "date": DATE, "time": "14:00", "purpose": "Ask a question",
    "message": ""}, follow_redirects=True)
conn = db()
ana_booked = conn.execute(
    "SELECT COUNT(*) c FROM bookings WHERE teacher_id = ? AND date = ? "
    "AND time = '14:00' AND status = 'pending'",
    (ana_id, DATE)).fetchone()["c"]
conn.close()
check("26c same slot with another teacher is allowed", ana_booked == 1)
logout()

# --- Test 27: teacher photo upload validation ---
import base64 as _b64
import io as _io
PNG_1X1 = _b64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")
UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "static", "uploads", "teachers")
created_photos = []


def _photo_path(name):
    return os.path.join(UPLOAD_DIR, name)


r = client.post("/register/teacher", data={
    "name": "Photo Teacher", "employee_id": "VSU-2001",
    "department": "Information Technology", "office": "",
    "email": "photo.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Female", "program": "BSIT",
    "photo": (_io.BytesIO(PNG_1X1), "photo.png")},
    content_type="multipart/form-data", follow_redirects=True)
conn = db()
photo_row = conn.execute(
    "SELECT t.photo FROM teachers t JOIN users u ON u.id = t.user_id "
    "WHERE u.email = 'photo.teacher@vsu.edu.ph'").fetchone()
conn.close()
check("27a valid PNG photo accepted on registration",
      photo_row is not None and photo_row["photo"]
      and photo_row["photo"].endswith(".png"),
      str(dict(photo_row)) if photo_row else "no teacher")
if photo_row and photo_row["photo"]:
    created_photos.append(photo_row["photo"])
    check("27b photo file saved under static/uploads/teachers/",
          os.path.exists(_photo_path(photo_row["photo"])))
r = client.post("/register/teacher", data={
    "name": "Exe Teacher", "employee_id": "VSU-2002",
    "department": "Information Technology", "office": "",
    "email": "exe.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Male", "program": "BSIT",
    "photo": (_io.BytesIO(b"MZ fake exe"), "virus.exe")},
    content_type="multipart/form-data", follow_redirects=True)
conn = db()
exe_user = conn.execute("SELECT id FROM users WHERE email = ?",
                        ("exe.teacher@vsu.edu.ph",)).fetchone()
conn.close()
check("27c .exe upload rejected (no account created)",
      exe_user is None and b"JPG or PNG" in r.data)
r = client.post("/register/teacher", data={
    "name": "Fake Teacher", "employee_id": "VSU-2003",
    "department": "Information Technology", "office": "",
    "email": "fake.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Male", "program": "BSIT",
    "photo": (_io.BytesIO(b"this is not an image at all"),
              "fake.png")},
    content_type="multipart/form-data", follow_redirects=True)
conn = db()
fake_user = conn.execute("SELECT id FROM users WHERE email = ?",
                         ("fake.teacher@vsu.edu.ph",)).fetchone()
conn.close()
check("27d fake PNG (wrong magic bytes) rejected",
      fake_user is None and b"not a real JPG or PNG" in r.data)
big = b"\x89PNG\r\n\x1a\n" + b"A" * (2 * 1024 * 1024 + 1)
r = client.post("/register/teacher", data={
    "name": "Big Teacher", "employee_id": "VSU-2004",
    "department": "Information Technology", "office": "",
    "email": "big.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Male", "program": "BSIT",
    "photo": (_io.BytesIO(big), "big.png")},
    content_type="multipart/form-data", follow_redirects=True)
conn = db()
big_user = conn.execute("SELECT id FROM users WHERE email = ?",
                        ("big.teacher@vsu.edu.ph",)).fetchone()
conn.close()
check("27e oversized photo (over 2 MB) rejected",
      big_user is None and b"2 MB or smaller" in r.data)
login("25-1-00418", STUDENT_PW)
r = client.get("/teachers")
check("27f teacher list shows the photo and a default avatar",
      b"uploads/teachers/" in r.data and b"avatar-fallback" in r.data)
logout()
# Teacher updates their photo from the profile page; old file removed.
login("photo.teacher@vsu.edu.ph", "teacher123")
r = client.get("/teacher/profile")
check("27g teacher profile page loads", r.status_code == 200,
      f"status={r.status_code}")
old_photo = created_photos[0] if created_photos else None
r = client.post("/teacher/profile", data={
    "department": "Information Technology", "office": "Room 9",
    "photo": (_io.BytesIO(PNG_1X1), "new.png")},
    content_type="multipart/form-data", follow_redirects=True)
conn = db()
new_photo = conn.execute(
    "SELECT t.photo FROM teachers t JOIN users u ON u.id = t.user_id "
    "WHERE u.email = 'photo.teacher@vsu.edu.ph'").fetchone()["photo"]
conn.close()
check("27h profile photo update saves a new file",
      new_photo and new_photo != old_photo
      and os.path.exists(_photo_path(new_photo)))
if new_photo:
    created_photos.append(new_photo)
check("27i old photo file is deleted after update",
      old_photo is None or not os.path.exists(_photo_path(old_photo)))
logout()
for name in created_photos:
    try:
        os.remove(_photo_path(name))
    except OSError:
        pass

# --- Test 28: ADMIN_PASSWORD comes from the environment ---
tmpdir = tempfile.mkdtemp()
try:
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "app.py"), tmpdir)
    check_script = os.path.join(tmpdir, "check_env_pw.py")
    with open(check_script, "w", encoding="utf-8") as fh:
        fh.write(
            "import os, sqlite3, sys\n"
            "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
            "from werkzeug.security import check_password_hash\n"
            "import app as m\n"
            "db = sqlite3.connect(os.path.join(\n"
            "    os.path.dirname(os.path.abspath(__file__)),\n"
            "    'consultease.db'))\n"
            "pw = db.execute(\"SELECT password FROM users WHERE \"\n"
            "                \"email = 'admin'\").fetchone()[0]\n"
            "print('ENV_OK' if check_password_hash(pw, 'envsecret99')\n"
            "      else 'ENV_BAD')\n"
            "print('OLD_OK' if check_password_hash(pw, 'admin123')\n"
            "      else 'OLD_BAD')\n")
    env = dict(os.environ, ADMIN_PASSWORD="envsecret99")
    proc = subprocess.run([sys.executable, check_script], cwd=tmpdir,
                          capture_output=True, text=True, env=env)
    check("28a ADMIN_PASSWORD env var seeds the admin password",
          "ENV_OK" in proc.stdout and "OLD_BAD" in proc.stdout,
          proc.stdout[:300] + proc.stderr[:200])
    check("28b no fallback warning when env var is set",
          "WARNING: ADMIN_PASSWORD is not set" not in proc.stdout,
          proc.stdout[:200])
    shutil.rmtree(tmpdir)
    tmpdir = tempfile.mkdtemp()
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "app.py"), tmpdir)
    check_script = os.path.join(tmpdir, "check_env_pw.py")
    with open(check_script, "w", encoding="utf-8") as fh:
        fh.write("import os, sys\n"
                 "sys.path.insert(0, os.path.dirname(\n"
                 "    os.path.abspath(__file__)))\n"
                 "import app as m\n"
                 "print('IMPORTED')\n")
    env2 = {k: v for k, v in os.environ.items()
            if k != "ADMIN_PASSWORD"}
    proc = subprocess.run([sys.executable, check_script], cwd=tmpdir,
                          capture_output=True, text=True, env=env2)
    check("28c fallback prints a warning when env var is missing",
          "WARNING: ADMIN_PASSWORD is not set" in proc.stdout,
          proc.stdout[:300] + proc.stderr[:200])
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

# --- Test 29: login/logout history (v3 #10) ---
conn = db()
before_rows = conn.execute("SELECT COUNT(*) c FROM login_history"
                           ).fetchone()["c"]
conn.close()
login("25-1-00418", STUDENT_PW)
conn = db()
after_login = conn.execute("SELECT COUNT(*) c FROM login_history"
                           ).fetchone()["c"]
new_row = conn.execute(
    "SELECT * FROM login_history WHERE user_id = (SELECT id FROM users "
    "WHERE student_number = '25-1-00418') ORDER BY id DESC LIMIT 1"
    ).fetchone()
conn.close()
check("29a login creates a login_history row",
      after_login == before_rows + 1, f"{before_rows} -> {after_login}")
check("29b new row has a login time and no logout time yet",
      new_row is not None and new_row["login_at"]
      and new_row["logout_at"] is None, str(dict(new_row)) if new_row
      else "no row")
logout()
conn = db()
closed = conn.execute("SELECT logout_at FROM login_history WHERE id = ?",
                      (new_row["id"],)).fetchone()["logout_at"]
conn.close()
check("29c logout fills logout_at on that same row",
      closed is not None, f"logout_at={closed}")
login("25-1-00418", STUDENT_PW)
conn = db()
rows_now = conn.execute("SELECT COUNT(*) c FROM login_history"
                        ).fetchone()["c"]
old_row = conn.execute("SELECT logout_at FROM login_history WHERE id = ?",
                       (new_row["id"],)).fetchone()["logout_at"]
conn.close()
check("29d second login creates a NEW row (old row kept)",
      rows_now == after_login + 1 and old_row is not None,
      f"rows={rows_now} old_logout={old_row}")
logout()
login("admin", "admin123")
r = client.get("/admin/login-history")
check("29e admin login-history page loads and lists entries",
      r.status_code == 200 and b"Login History" in r.data
      and b"Joshua Jay Castino" in r.data
      and b"Login Time" in r.data, f"status={r.status_code}")
# Open a fresh student session and do NOT log it out: logging in as
# the admin next replaces the session, so the student's row stays
# open — the page must show it as still logged in.
logout()
login("25-1-00418", STUDENT_PW)
login("admin", "admin123")
r = client.get("/admin/login-history")
check("29f open session shows 'Still logged in / no logout recorded'",
      b"Still logged in / no logout recorded" in r.data)
logout()
login("25-1-00418", STUDENT_PW)
r = client.get("/admin/login-history", follow_redirects=False)
check("29g student cannot open login history (redirected)",
      r.status_code == 302, f"status={r.status_code}")
logout()

# --- Test 30: regressions — login background, mobile CSS, new pages ---
r = client.get("/login")
check("30a login page still has the login-page background class",
      b"login-page" in r.data)
css_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "static", "css", "style.css")
with open(css_path, encoding="utf-8") as fh:
    css_text = fh.read()
check("30b style.css keeps the full-screen login background rules",
      "body.login-page" in css_text and "login-bg.jpg" in css_text)
check("30c style.css has mobile table wrappers and photo styles",
      ".table-wrap" in css_text and ".teacher-photo" in css_text
      and "@media (max-width: 640px)" in css_text)
check("30d VSU green/gold theme is intact",
      "#17321A" in css_text and "#FDC530" in css_text)
r = client.get("/forgot-password")
check("30e forgot-password page loads for visitors",
      r.status_code == 200 and b"Forgot Password" in r.data,
      f"status={r.status_code}")
login("maria.santos@vsu.edu.ph", "teacher123")
r = client.get("/teacher/profile")
check("30f teacher profile page loads", r.status_code == 200,
      f"status={r.status_code}")
r = client.get("/calendar")
check("30g calendar loads for teachers", r.status_code == 200,
      f"status={r.status_code}")
logout()
login("admin", "admin123")
r = client.get("/admin/reports")
check("30h reports page still loads for admin", r.status_code == 200,
      f"status={r.status_code}")
logout()

# Test 31: student number must follow the VSU format 00-0-00000.
for bad_no in ["12345", "25-100418", "25-1-418", "AB-1-00418",
               "25-1-0041A", "25-1-004180"]:
    r = client.post("/register/student", data={
        "name": "Bad Format", "student_number": bad_no,
        "email": f"bad{bad_no[:4]}@student.edu", "password": "pass1234"},
        follow_redirects=True)
    check(f"31a wrong-format student number rejected: {bad_no}",
          b"must follow the format" in r.data, f"no={bad_no}")
r = client.post("/register/student", data={
    "name": "Good Format", "student_number": "25-1-00001",
    "email": "goodformat@student.edu", "password": "pass1234"},
    follow_redirects=True)
check("31b correct-format student number accepted",
      b"Your student account has been created" in r.data)
logout()

# Test 32: logo is integrated (badge on login, icon in navbar, favicon).
import os as _os
_static = _os.path.join(_os.path.dirname(__file__), "static", "img")
for _f in ["logo-badge.svg", "logo-badge.png", "logo-icon.svg",
           "logo-icon.png", "favicon.ico"]:
    check(f"32a logo file exists: {_f}",
          _os.path.isfile(_os.path.join(_static, _f)))
r = client.get("/login")
check("32b login page shows the badge logo and favicon link",
      b"logo-badge" in r.data and b"favicon.ico" in r.data)
login("25-1-00418", STUDENT_PW)
r = client.get("/dashboard")
check("32c navbar shows the logo icon when logged in",
      b"logo-icon" in r.data)
logout()
r = client.get("/static/img/logo-badge.png")
check("32d badge logo serves over HTTP",
      r.status_code == 200 and r.content_type.startswith("image/"),
      f"status={r.status_code}")
r = client.get("/static/img/favicon.ico")
check("32e favicon serves over HTTP", r.status_code == 200,
      f"status={r.status_code}")

# Test 33 (regression): admin can remove a user who has logged in.
# v3 added login_history; the delete used to forget it, so the final
# DELETE FROM users failed with FOREIGN KEY constraint failed (500).
logout()
r = client.post("/register/student", data={
    "name": "Logged Student", "student_number": "25-1-00002",
    "email": "logged@vsu.edu.ph", "password": "pass1234"},
    follow_redirects=True)
check("33a regression student registered",
      b"Your student account has been created" in r.data)
login("25-1-00002", "pass1234")  # creates a login_history row
logout()
conn = db()
lsid = conn.execute(
    "SELECT id FROM users WHERE student_number = '25-1-00002'"
    ).fetchone()["id"]
hist_before = conn.execute(
    "SELECT COUNT(*) c FROM login_history WHERE user_id = ?",
    (lsid,)).fetchone()["c"]
conn.close()
check("33b student has login history before removal", hist_before >= 1)
login("admin", "admin123")
r = client.post(f"/admin/user/{lsid}/remove", follow_redirects=True)
conn = db()
gone = conn.execute("SELECT id FROM users WHERE id = ?",
                    (lsid,)).fetchone() is None
hist_gone = conn.execute(
    "SELECT COUNT(*) c FROM login_history WHERE user_id = ?",
    (lsid,)).fetchone()["c"] == 0
conn.close()
check("33c admin removes a student who has logged in (no 500)",
      gone and b"has been removed" in r.data.lower())
check("33d removed student's login history is deleted too", hist_gone)
# same for a teacher who has logged in
r = client.post("/register/teacher", data={
    "name": "Logged Teacher", "employee_id": "VSU-2002",
    "department": "Information Technology", "office": "",
    "email": "logged.teacher@vsu.edu.ph", "password": "teacher123",
    "gender": "Male", "program": "BSIT"}, follow_redirects=True)
logout()
login("logged.teacher@vsu.edu.ph", "teacher123")
logout()
login("admin", "admin123")
conn = db()
ltid = conn.execute(
    "SELECT id FROM users WHERE email = 'logged.teacher@vsu.edu.ph'"
    ).fetchone()["id"]
conn.close()
r = client.post(f"/admin/user/{ltid}/remove", follow_redirects=True)
conn = db()
gone = conn.execute("SELECT id FROM users WHERE id = ?",
                    (ltid,)).fetchone() is None
conn.close()
check("33e admin removes a teacher who has logged in (no 500)",
      gone and b"has been removed" in r.data.lower())
logout()

# Test 34: footer credits the developer with contact info.
r = client.get("/login")
check("34a login page footer shows developer credit and contacts",
      b"Developed by" in r.data and b"JOSHUA JAY CASTINO" in r.data
      and b"castinojoshua588@gmail.com" in r.data
      and b"09978327847" in r.data)
login("25-1-00418", STUDENT_PW)
r = client.get("/dashboard")
check("34b dashboard footer shows the same developer credit",
      b"Developed by" in r.data and b"JOSHUA JAY CASTINO" in r.data
      and b"mailto:castinojoshua588@gmail.com" in r.data
      and b"tel:09978327847" in r.data)
logout()

print(f"\n{len(passed)} passed, {len(failed)} failed")
if failed:
    print("FAILED:", failed)
    sys.exit(1)
print("ALL TESTS PASSED")
