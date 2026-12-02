"""View the ASAN SI MAAM database (consultease.db) in a readable way.

Run from the VS Code terminal, inside the consultease folder:
    python view_database.py

This prints every table: users, teachers, consultation_hours,
bookings, flagged_registrations, notifications, ratings,
reset_requests, and login_history.

IMPORTANT — passwords:
    Passwords are stored ENCRYPTED (hashed) in the database. Nobody
    can see what password a user typed — not even the super admin.
    That is why this script NEVER shows the password column at all.
    If a user forgets their password, the admin must RESET it from
    the Admin Panel (Admin Panel > Reset a User's Password), or the
    user can change it themselves (Change Password in the top menu).
    The reset_requests table below also never shows reset tokens —
    only whether a request is done.
"""
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE_DIR, "consultease.db")


def print_table(db, title, sql, columns):
    print("=" * 70)
    print(title)
    print("=" * 70)
    rows = db.execute(sql).fetchall()
    if not rows:
        print("(empty — no rows yet)\n")
        return
    widths = [len(c) for c in columns]
    for row in rows:
        for i, col in enumerate(columns):
            value = "" if row[col] is None else str(row[col])
            widths[i] = max(widths[i], len(value))
    header = " | ".join(c.ljust(widths[i]) for i, c in enumerate(columns))
    print(header)
    print("-" * len(header))
    for row in rows:
        line = " | ".join(
            ("" if row[col] is None else str(row[col])).ljust(widths[i])
            for i, col in enumerate(columns))
        print(line)
    print(f"({len(rows)} row(s))\n")


def main():
    if not os.path.exists(DB):
        print("No database yet. Run the app first: python app.py")
        return
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row

    print("\nASAN SI MAAM — Database Viewer")
    print("Database file:", DB)
    print("\nNOTE: Passwords are stored ENCRYPTED (hashed), so they can")
    print("never be viewed by anyone — not even the super admin. The")
    print("users table below therefore shows NO password column. To fix")
    print("a forgotten password, use the Admin Panel password reset.\n")

    # The users table is shown WITHOUT the password column on purpose.
    print_table(
        db, "USERS (password column is hidden on purpose)",
        "SELECT id, name, email, role, student_number, employee_id "
        "FROM users ORDER BY role, name",
        ["id", "name", "email", "role", "student_number", "employee_id"])

    print_table(
        db, "TEACHERS",
        "SELECT t.id, u.name, u.email, t.gender, t.program, "
        "t.department, t.office, t.status, t.verification_status, "
        "t.photo FROM teachers t JOIN users u ON u.id = t.user_id "
        "ORDER BY u.name",
        ["id", "name", "email", "gender", "program", "department",
         "office", "status", "verification_status", "photo"])

    print_table(
        db, "CONSULTATION HOURS",
        "SELECT c.id, u.name AS teacher, c.day, c.start_time, c.end_time "
        "FROM consultation_hours c JOIN teachers t ON t.id = c.teacher_id "
        "JOIN users u ON u.id = t.user_id ORDER BY teacher, c.id",
        ["id", "teacher", "day", "start_time", "end_time"])

    print_table(
        db, "BOOKINGS",
        "SELECT b.id, s.name AS student, u.name AS teacher, b.date, "
        "b.time, b.purpose, b.status, b.teacher_note, b.decline_reason, "
        "b.reminder_sent, b.created_at FROM bookings b "
        "JOIN users s ON s.id = b.student_id "
        "JOIN teachers t ON t.id = b.teacher_id "
        "JOIN users u ON u.id = t.user_id ORDER BY b.date DESC, b.time DESC",
        ["id", "student", "teacher", "date", "time", "purpose", "status",
         "teacher_note", "decline_reason", "reminder_sent", "created_at"])

    print_table(
        db, "RATINGS",
        "SELECT r.id, s.name AS student, u.name AS teacher, r.stars, "
        "r.comment, r.created_at FROM ratings r "
        "JOIN users s ON s.id = r.student_id "
        "JOIN teachers t ON t.id = r.teacher_id "
        "JOIN users u ON u.id = t.user_id ORDER BY r.created_at DESC",
        ["id", "student", "teacher", "stars", "comment", "created_at"])

    # Reset requests are shown WITHOUT the token hash on purpose —
    # a token hash must never be printed anywhere.
    print_table(
        db, "RESET REQUESTS (token hash is hidden on purpose)",
        "SELECT r.id, u.name, r.email, r.used, r.expires_at, "
        "r.created_at FROM reset_requests r "
        "JOIN users u ON u.id = r.user_id ORDER BY r.created_at DESC",
        ["id", "name", "email", "used", "expires_at", "created_at"])

    print_table(
        db, "LOGIN HISTORY",
        "SELECT h.id, u.name, u.role, h.login_at, h.logout_at "
        "FROM login_history h JOIN users u ON u.id = h.user_id "
        "ORDER BY h.login_at DESC, h.id DESC",
        ["id", "name", "role", "login_at", "logout_at"])

    print_table(
        db, "FLAGGED REGISTRATIONS",
        "SELECT id, name, email, employee_id, department, reason, "
        "created_at FROM flagged_registrations ORDER BY created_at DESC",
        ["id", "name", "email", "employee_id", "department", "reason",
         "created_at"])

    print_table(
        db, "NOTIFICATIONS",
        "SELECT n.id, u.name AS user, n.message, n.is_read, n.created_at "
        "FROM notifications n JOIN users u ON u.id = n.user_id "
        "ORDER BY n.created_at DESC",
        ["id", "user", "message", "is_read", "created_at"])

    db.close()
    print("Done.")


if __name__ == "__main__":
    main()
