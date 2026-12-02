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

print(f"\n{len(passed)} passed, {len(failed)} failed")
if failed:
    print("FAILED:", failed)
    sys.exit(1)
print("ALL TESTS PASSED")
