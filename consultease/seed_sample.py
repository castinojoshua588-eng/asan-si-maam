"""Optional sample data for ASAN SI MAAM.

Run ONLY if you want to try the system with sample data:
    python seed_sample.py

This adds 2 sample teachers (verified, VSU emails), 1 sample student,
and 1 pending booking. Sample logins:
  Teacher: maria.santos@vsu.edu.ph / teacher123 (Female, BSIT)
  Teacher: juan.reyes@vsu.edu.ph / teacher123 (Male, BSIT)
  Student: student number 25-1-00418 / student123

To DELETE the sample data, just delete the file consultease.db and run
python app.py again — a fresh empty database will be created with only
the super admin account.
"""
import os
import sqlite3
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE_DIR, "consultease.db")


def main():
    if not os.path.exists(DB):
        print("No database yet. Run the app first: python app.py")
        return
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row

    teachers = [
        ("Maria Santos", "VSU-1001", "Information Technology",
         "Faculty Room 2", "maria.santos@vsu.edu.ph", "Female", "BSIT"),
        ("Juan Reyes", "VSU-1002", "Information Technology",
         "Faculty Room 3", "juan.reyes@vsu.edu.ph", "Male", "BSIT"),
    ]
    teacher_ids = []
    for name, emp, dept, office, email, gender, program in teachers:
        exists = db.execute("SELECT id FROM users WHERE email = ?",
                            (email,)).fetchone()
        if exists:
            print(f"{email} already exists, skipped.")
            continue
        cur = db.execute(
            "INSERT INTO users (name, email, password, role, employee_id) "
            "VALUES (?, ?, ?, 'teacher', ?)",
            (name, email, generate_password_hash("teacher123"), emp))
        user_id = cur.lastrowid
        cur = db.execute(
            "INSERT INTO teachers (user_id, department, office, status, "
            "verification_status, gender, program) "
            "VALUES (?, ?, ?, 'available', 'verified', ?, ?)",
            (user_id, dept, office, gender, program))
        teacher_id = cur.lastrowid
        for day in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]:
            db.execute(
                "INSERT INTO consultation_hours "
                "(teacher_id, day, start_time, end_time) "
                "VALUES (?, ?, '13:00', '16:00')",
                (teacher_id, day))
        teacher_ids.append(teacher_id)
        print(f"Teacher: {name} ({email}) — {gender}, {program}")

    student_email = "joshua@vsu.edu.ph"
    student = db.execute("SELECT id FROM users WHERE email = ?",
                         (student_email,)).fetchone()
    if student:
        print("Sample student already exists, skipped.")
        student_id = student["id"]
    else:
        cur = db.execute(
            "INSERT INTO users (name, email, password, role, "
            "student_number) VALUES (?, ?, ?, 'student', ?)",
            ("Joshua Jay Castino", student_email,
             generate_password_hash("student123"), "25-1-00418"))
        student_id = cur.lastrowid
        print("Student: Joshua Jay Castino (25-1-00418)")

    if teacher_ids:
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        # Book on a weekday inside consultation hours (Mon-Fri 13:00-16:00).
        while datetime.strptime(tomorrow, "%Y-%m-%d").weekday() >= 5:
            tomorrow = (datetime.strptime(tomorrow, "%Y-%m-%d")
                        + timedelta(days=1)).strftime("%Y-%m-%d")
        db.execute(
            "INSERT INTO bookings (student_id, teacher_id, date, time, "
            "purpose, message, status, created_at) "
            "VALUES (?, ?, ?, '14:00', 'Ask a question', "
            "'I would like to ask about the OOP lesson.', 'pending', ?)",
            (student_id, teacher_ids[0], tomorrow,
             datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        print(f"Sample booking: {tomorrow} 14:00 with Maria Santos")
    db.commit()
    db.close()
    print("Sample data added!")


if __name__ == "__main__":
    main()
