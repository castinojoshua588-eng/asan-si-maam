# ASAN SI MAAM

**Tagline: Nasaan si Ma'am? Alamin bago ka pumunta.**

Teacher consultation and booking system for **VSU Alangalang**.
Students no longer waste their time — they know whether Ma'am or
Sir is available before they go to the faculty.

## What does it do?

- **Student** — log in with your student number, see the teachers
  and their live status (Available, In Class, Busy, Out), filter
  them by program (BSIT / BEED / BSA / BSES / Other), search by
  name, and book a consultation.
- **Teacher** — register with your VSU email and employee ID (plus
  gender and program), set your status and consultation hours, and
  approve or decline bookings — with a note the student can always
  see. Teachers are shown as "Ma'am Maria" or "Sir Juan".
- **AI Admin** — automatically verifies teacher registration,
  sends reminders, and auto-declines bookings with no reply within
  24 hours. No human admin approves things day-to-day.
- **Super Admin (VSU IT staff)** — override only: reviews flagged
  registrations, sees ALL users (students, teachers, admins) with
  their details, removes any student or teacher account, and resets
  a user's password when they forget it. Admin accounts can never
  be removed.

## How does the AI Admin work?

1. **Teacher registration verification** — it checks three things:
   - Is it a VSU email (`@vsu.edu.ph`)?
   - Is the employee ID format correct (at least 5 characters,
     letters, numbers, or hyphens only)?
   - Is there a duplicate (email or employee ID)?
2. If it passes, the teacher is **automatically on the teacher
   list**, with a default status of **Out** and default consultation
   hours of **Mon–Fri, 1:00–4:00 PM**.
3. If it fails, the registration is **rejected** and **flagged** for
   super admin review.
4. **Auto-decline sweep** — every time anyone opens any page, the
   AI Admin checks for Pending bookings older than 24 hours with no
   reply. It declines them (reason: "Auto-declined by AI Admin: no
   response within 24 hours") and notifies the student so they can
   book with someone else.
5. **Notifications** — in-app notifications on the Notifications
   page, plus real email notifications when email is set up (see
   below).
6. When the time of an Approved consultation has passed, the
   teacher dashboard shows a **"Mark as Done"** prompt.

## New features (December 2026 update)

- **Admin user management** — the Super Admin Panel has an "All
  Users" section that lists EVERY registered user (students,
  teachers, and admins) with their details: name, email, role,
  student number or employee ID, department, program, and status.
  Teachers are shown as "Ma'am Maria" or "Sir Juan". Passwords are
  NEVER shown — they are stored encrypted. The admin can remove any
  student or teacher account (with a confirmation dialog); removing
  an account also deletes their teacher record, consultation hours,
  bookings, and notifications, so nothing is left behind. Admin
  accounts can never be removed — not even by another admin.
- **Change Password** — any logged-in user can change their own
  password (top menu > Change Password). The current password is
  checked first.
- **Admin password reset** — the Super Admin Panel has a "Reset a
  User's Password" form: pick a user, set a new password. Passwords
  are stored encrypted (hashed), so nobody can ever *view* a
  password — reset is the only way to fix a forgotten one.
- **Email notifications** — booking requests, approvals, declines,
  and auto-declines are also sent by real email when Gmail is
  configured (see "Email setup" below). If email is not configured
  or sending fails, the in-app notification still works — email
  failures never break the app.
- **Gender + greeting** — teachers choose Female or Male when
  registering, and are shown as "Ma'am Maria" or "Sir Juan"
  everywhere (teacher list, bookings, notifications).
- **Teacher notes** — when a teacher approves or declines a
  booking, they can write a note. The student always sees that note
  on My Bookings and in History, for both approved and declined
  bookings. An auto-decline keeps its auto reason as the note.
- **Program filter + search** — the teacher list has program filter
  buttons (All / BSIT / BEED / BSA / BSES / Other) and a search bar
  (search by teacher name, department, or program). They can be
  combined, e.g. `?program=BSIT&q=santos`.
- **English UI** — all user-facing text is in English. (The system
  name "ASAN SI MAAM" and its Tagalog tagline are unchanged.)
- **Automatic database migration** — when the updated app runs for
  the first time on an older database, it adds the new columns
  (`teachers.gender`, `teachers.program`, `bookings.teacher_note`)
  by itself. No data is deleted, and no manual database work is
  needed.

## How to run (Windows)

```bash
cd consultease
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Then open in your browser: **http://127.0.0.1:5000**

On the first run, the app automatically creates a new database
(`consultease.db`) that is empty except for the super admin account.

## Default Super Admin login

- **Username:** `admin`
- **Password:** `admin123`

> **WARNING:** Change this password before any real deployment!
> It is `ADMIN_PASSWORD` in `app.py`. Never upload the database or
> a `.env` file to GitHub. The login page does NOT show these
> credentials — keep it that way.

## Email setup (optional)

Email uses Gmail SMTP with an App Password. It needs three
environment variables:

| Variable | What it is |
|---|---|
| `MAIL_USERNAME` | Your Gmail address (e.g. `you@gmail.com`) |
| `MAIL_PASSWORD` | A Gmail **App Password** (not your normal Gmail password) |
| `MAIL_FROM` | Optional "From" address (defaults to `MAIL_USERNAME`) |

**How to get a Gmail App Password:** Google Account > Security >
2-Step Verification (turn it on) > App passwords > create one for
"Mail" and copy the 16-character code. Never share it or commit it
to GitHub.

Set the variables before running the app:

```bash
# Windows (PowerShell)
$env:MAIL_USERNAME="you@gmail.com"
$env:MAIL_PASSWORD="xxxx xxxx xxxx xxxx"
python app.py
```

On PythonAnywhere, set them in the **Web tab > Environment
variables** section, then Reload.

> **IMPORTANT — PythonAnywhere free accounts:** free accounts
> block outbound SMTP, so Gmail sending is usually **blocked on
> the free plan** until you upgrade. The app handles this safely:
> emails are skipped, in-app notifications keep working, and
> nothing crashes. So on free PythonAnywhere, treat in-app
> notifications as the reliable path, and email as a bonus that
> works once SMTP is allowed (paid plan) or when running on your
> own PC.

## View the database (view_database.py)

Want to see who registered, what was booked, and what is in the
database? From the VS Code terminal, inside the `consultease`
folder:

```bash
python view_database.py
```

It prints all tables (users, teachers, consultation hours,
bookings, flagged registrations, notifications) in a readable
table.

**Passwords are never shown.** They are stored encrypted (hashed),
so nobody — not even the super admin — can see them. The users
table is printed without the password column on purpose. If
someone forgets their password, reset it from the Admin Panel
("Reset a User's Password") instead of trying to look it up.

## Step-by-step test (full flow)

1. Open http://127.0.0.1:5000 and log in as super admin
   (`admin` / `admin123`) — you will see the Admin Panel, still
   empty.
2. Log out, then register as a **Teacher**: name `Maria Santos`,
   gender `Female`, program `BSIT`, employee ID `VSU-1001`,
   department `Information Technology`, email
   `maria.santos@vsu.edu.ph`, password `teacher123`.
3. You should see "The AI Admin has verified you!" — meaning she
   is automatically on the teacher list.
4. Log in as Maria, and set her status to **Available**
   (Dashboard > change status, or Availability).
5. Log out, then register as a **Student**: name
   `Joshua Jay Castino`, student number `25-1-00418`, email
   `joshua@vsu.edu.ph`, password `student123`.
6. Log in as the student, go to **Teachers**, and you will see
   "Ma'am Maria" as **Available**, with her consultation hours
   (Mon–Fri, 1:00–4:00 PM). Try the BSIT filter and the search bar.
7. Click **Book a Consultation**, pick a date (tomorrow, weekday)
   and a time of **2:00 PM**, purpose **Ask a question**, then book.
8. Log out and log in as Maria. In **Bookings**, you will see
   Joshua's booking — click **Approve** and write a short note.
9. Log out and log in as the student. In **My Bookings**, you will
   see the booking as **Approved**, with Maria's note, and you will
   have a notification too.
10. Also try these:
    - Register a teacher with a **gmail** address — it should be
      rejected and flagged.
    - Book **outside consultation hours** (e.g. 8:00 AM) — it
      should be rejected.
    - Book the **same time** twice — the second one should be
      rejected.
    - Change your password (top menu > Change Password), then log
      in with the new one.

## Sample data (optional)

If you want to try it with data already in it:

```bash
python seed_sample.py
```

This adds 2 sample teachers (Maria Santos — Female, BSIT; Juan
Reyes — Male, BSIT), 1 sample student, and 1 sample booking.
**It does not run automatically** — only you run it, if you want.

To delete the sample data, just delete the file `consultease.db`
and run `python app.py` again — a fresh clean database will be
created with only the super admin account.

## Update an existing deployment (PC + PythonAnywhere)

You already have the old version deployed. Update it by replacing
the WHOLE `consultease` folder at once — never replace files one
by one, because mixing old and new files breaks the system (the
new `app.py` needs the new templates, and vice versa).

**Step 1 — Back up your old folder (on your PC):**

In File Explorer, go to `C:\Users\casti\OneDrive\Desktop\asan-si-maam`
and rename the folder `consultease` to `consultease-old`. Your old
database (`consultease.db`) and everything else stays safe inside
`consultease-old` as a backup.

**Step 2 — Copy the new folder in:**

Copy the new `consultease` folder from this package into
`C:\Users\casti\OneDrive\Desktop\asan-si-maam\`, so it sits exactly
where the old one was.

**Step 3 — Copy your database back (so nobody has to register again):**

Copy `consultease.db` from `consultease-old` into the new
`consultease` folder. (If you skip this, the app makes a fresh
empty database and all registered users are gone from your PC —
the live PythonAnywhere database is NOT affected by this.)

**Step 4 — Test it locally first:**

```bash
cd C:\Users\casti\OneDrive\Desktop\asan-si-maam\consultease
python app.py
```

Open http://127.0.0.1:5000 and check: the login page shows no
admin credentials, the teacher list has the program filter and
search bar, and the Admin Panel has the "All Users" section. Press
CTRL+C to stop the app when you are done testing.

**Step 5 — Push to GitHub (from the project folder):**

```bash
cd C:\Users\casti\OneDrive\Desktop\asan-si-maam
git add .
git commit -m "ASAN SI MAAM v2: admin user management + all December updates"
git push
```

(When git asks for a password, paste your GitHub token, not your
GitHub password. The database file is never uploaded — it is in
`.gitignore`.)

**Step 6 — Update the live site (PythonAnywhere Bash console):**

```bash
cd ~/asan-si-maam
git pull
```

Then go to the **Web tab** and press the green **Reload** button.

**No manual database work is needed.** The first time the updated
app runs, it adds the new columns (`gender`, `program`,
`teacher_note`) to your existing database by itself, and all your
registered users and bookings stay as they are. The live
PythonAnywhere database already has its own users — they are kept
too.

## Files

- `app.py` — the whole Flask app: routes, AI Admin, database,
  email, migration
- `templates/` — all HTML pages (English UI)
- `static/css/style.css` — blue and white theme, responsive on phones
- `seed_sample.py` — optional sample data only
- `view_database.py` — prints all database tables (never shows
  passwords)
- `test_consultease.py` — automated tests (run: `python
  test_consultease.py`)
- `requirements.txt` — Flask and gunicorn (for deployment)
- `README.md` — this file
