"""Automated tests for ASAN SI MAAM (Flask test client).

Run: python test_consultease.py
Uses a throwaway database in /tmp and deletes it afterwards.
Covers the 10 required tests from the build spec.
"""
import os
import sqlite3
import sys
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
    "message": "Tanong po tungkol sa OOP."}, follow_redirects=True)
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
check("6a teacher approve succeeds", b"Na-approve" in r.data)
logout()
login("25-1-00418", "student123")
r = client.get("/my-bookings")
check("6b student sees Approved booking", b"approved" in r.data.lower())
# notifications: student should have an approval notification
r = client.get("/notifications")
check("6c student got approval notification", b"Na-approve" in r.data)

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
row = conn.execute("SELECT status, decline_reason FROM bookings WHERE id = ?",
                   (old_id,)).fetchone()
check("8a old Pending booking auto-declined after page load",
      row["status"] == "declined", str(dict(row)))
check("8b auto-decline reason is correct",
      row["decline_reason"] == appmod.AUTO_DECLINE_REASON)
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
             "/notifications"]:
    r = client.get(path)
    check(f"page 200 student {path}", r.status_code == 200,
          f"status={r.status_code}")
logout()
login("maria.santos@vsu.edu.ph", "teacher123")
for path in ["/dashboard", "/teacher/bookings", "/teacher/availability",
             "/history", "/notifications"]:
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

print(f"\n{len(passed)} passed, {len(failed)} failed")
if failed:
    print("FAILED:", failed)
    sys.exit(1)
print("ALL TESTS PASSED")
