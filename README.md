# EduConnect

EduConnect is a Flask learning and academic-performance application with separate student, teacher and parent registration, course groups, academic results, attendance, PDF resources, discussions, study planning, consent-managed Android usage reports and downloadable progress reports.

Automatic app-usage summaries are collected only by the optional Android companion after the student grants Android Usage Access and EduConnect consent. The website itself cannot read device usage. Manual usage check-ins remain optional. The system does not collect messages, passwords, browsing contents or notification contents, and does not infer that screen time causes a change in grades.

## Project layout

```text
.
|-- app.py                 Flask app factory, routes, access control, demo seed command
|-- models.py              SQLite data models and relationships
|-- templates/              Jinja pages for public, student, teacher and admin workflows
|-- static/css/style.css   Responsive application styles
|-- tests/test_app.py      Flask test-client coverage
|-- instance/              Created automatically for the SQLite database and uploads
|-- requirements.txt
```

## Run locally on Windows

Install Python 3.10 or later, then open PowerShell in this project folder:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
flask --app app seed-demo
flask --app app run --debug
```

Open http://127.0.0.1:5000. The database and private PDF uploads are created in `instance/` on first run.

The demo seed command creates these accounts with password `DemoPass123!`:

| Role | Email |
| --- | --- |
| Student | `student@educonnect.test` |
| Teacher | `teacher@educonnect.test` |
| Admin | `admin@educonnect.test` |

Public registration provides separate student, teacher, and parent forms at `/register?role=student`, `/register?role=teacher`, and `/register?role=parent`. Each role has its own required fields, password confirmation, and database profile. Teacher accounts require administrator verification before login. Parent registration creates a pending link to the supplied student ID; the student must approve it before the parent can access the child's information. Administrator accounts should be created or promoted by an administrator. The sample credentials are for local demonstration only.

On startup, the application creates missing tables and adds the registration profile fields needed by existing databases without deleting existing records.

To use a different database or secret key, set `DATABASE_URL` and `EDUCONNECT_SECRET_KEY` in the environment before starting the server. Replace the development key and use a production WSGI server before deploying publicly. Uploaded PDFs are limited to 8 MB and stored outside the static web directory.

## Run tests

```powershell
python -m unittest discover -s tests -v
```

The tests use an in-memory SQLite database and do not touch the local demonstration database.

## Main data model

`User`, `Course`, and `Enrollment` represent accounts and course membership. `StudyMaterial` and `MaterialAccess` record shared PDF resources and downloads. `Discussion`, `Reply`, and `Report` support academic conversations and moderation. `StudyTask` and `StudySession` store planning and self-entered study minutes. `UsageRecord` and `AcademicRecord` contain private student observations. `Announcement` contains course updates.

## Notes

- Chart.js and Font Awesome are loaded from their public CDNs; an internet connection is needed for those icons and charts to render.
- CSRF protection is enabled for form submissions.
- Passwords use Werkzeug's secure password hashing.
- The weekly report summarizes only records the signed-in student entered or actions they performed in EduConnect.

## Android companion API

The backend exposes consent-managed Android usage synchronization, status and scoped reports. The app must not send private messages, browsing content or passwords.

1. `POST /api/auth/login` with `{ "email": "...", "password": "..." }`; use the returned Bearer token.
2. `POST /api/consent` with `{"consent_type":"android_usage_tracking","granted":true}`.
3. `POST /api/screen-time/sync` with actual daily package summaries and a stable app-generated device ID:

```json
{
  "device_id": "app-generated-uuid",
  "device_name": "Android phone",
  "usage": [
    {
      "recorded_on": "2026-11-29",
      "package_name": "org.example.app",
      "app_name": "Example App",
      "category": "educational",
      "minutes": 45
    }
  ]
}
```

Allowed categories are `educational`, `productivity`, `social_media`, `gaming`, `entertainment`, and `other`. Sync requests contain at most 500 records; the companion batches larger histories. Repeated daily records are upserted by student, date and package. API tokens are stored only as SHA-256 hashes, sync is denied without explicit consent, device sync status is recorded, and synchronization activity is audit logged.

`GET /api/screen-time/status` returns the authenticated student's latest device sync and usage summary. `GET /api/screen-time/report?student_id=<id>` requires a valid API token and allows only the student or a parent/teacher with an approved relationship, the corresponding consent and (for teachers) an assigned course.

The Android companion uses `UsageStatsManager` with a user-granted Usage Access permission. It queries daily intervals for a rolling 30-day window, sends aggregate foreground minutes, and uses WorkManager with network and battery constraints. Sync is periodic (approximately every six hours), not real-time. WorkManager persists its schedule across device restarts; a later sync re-queries the 30-day window to cover offline periods. Usage values shown in EduConnect come from backend records only; no sample values are fabricated.

See [android/README.md](./android/README.md) for installation, permissions and device validation. The app has not been validated on a physical Android device in this development environment. A device test and HTTPS deployment are required before claiming production tracking works.