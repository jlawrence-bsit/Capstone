# CCSFP Property Management System

A web application for CCSFP personnel to manage accounts, procurement events, proposals and notifications. Built with Flask, SQLAlchemy and PostgreSQL.

## Features

**Accounts and access**
- Three-step registration (personal, institutional, security) with appointment certificate upload (PDF/JPG/JPEG/PNG, 5 MB max), email OTP and mobile (SMS) OTP. The account can sign in only after approval.
- Email/password sign-in, OTP password recovery, and a Terms and Conditions acceptance step.
- When the Super Administrator publishes or restores a new version of the Terms and Conditions, every signed-in user gets a pop-up within about 30 seconds, without signing in again: **View Updated Terms** shows the new version, **Acknowledge** records it (once per user and version; shown in Activity Logs). Users who were signed out get it on the first page after they sign in, and at every sign-in until they acknowledge it; only the publisher, and accounts that already accepted that version when registering, are not asked.
- Roles: Super Administrator, Administrator, and operational positions (Procurement Officer, Property Officer, Laboratory Custodian and others).
- **My Profile** for every role: name, email, mobile number and password. Email and mobile changes need the current password and a code sent to the new address or number. Sign-in Activity lists recent sign-ins and can sign out every other device; changing the password does the same. The page adapts to phones, tablets and wide screens.

**Super Administrator** (`/super-admin`)
- **Dashboard** (system health, users, registrations, security alerts, recent activity), **User Management** (every account: review registrations, add accounts, reset passwords, sign out devices, suspend or reactivate several at once), **System Health** (services, undelivered messages, system information), Security Monitoring, Activity Logs (all categories), **Backup & Recovery** (create, check, download, restore) and Terms & Conditions (drafts and immutable published versions).

**Administrator** (`/admin`)
- Dashboard, User Management (operational users), Activity Logs, Notifications and My Profile.
- **System Configuration** with sub-pages in the sidebar: Appearance & Branding (system name with a browser-tab preview, theme colours, logo, login background), Registration Positions (accounts, modules and colour per position) and Proposal Offices (add, rename, order, choose the starting office, activate or deactivate).

**Procurement Officer** (`/procurement-officer`)
- **Program & Activity Schedule:** events with a period picked on a two-month calendar, a lead time (90 days or more), and SMS reminders before, on or after the submission deadline (deadline = period start minus lead days). Saving an event that starts in fewer than 90 calendar days asks for confirmation first. Upload proposal documents (drag and drop, 20 MB each) and submit.
- **Proposal Management:** submitting an event creates one proposal per uploaded document. The list shows PROP ID, Event ID, Proposal Name (file name), date and office, with search, office, status (In Progress, Needs follow-up, Completed) and last-update date filters, and sorting. Each proposal has an office assignment and an append-only tracking history. A proposal that has not moved for two working days is marked in red (row, panel and sidebar count) until its office is updated; completed ones are not. Once a proposal has been at every active office, Confirm Completion marks it Completed (filterable, shown in the list, the event and its printable record); its office can then no longer be changed, unless the completion is undone with Undo Completion.
- **Readable IDs:** Event ID (`EVT-2026-0001`) and PROP ID (`2026-0001`) are assigned by the database and restart each year.
- **Archive:** deleting an event, proposal or notification moves it to the Archive after a confirmation. Deleting a record, even permanently, does not change the records related to it: proposals stay when their event is deleted and completed notifications stay completed. The Archive page lists everything in one table with type, keyword, and deletion-date filters and sorting, opens the read-only contents of a record when its row is clicked, and offers Restore or Delete permanently for one record, the ticked records, or everything the filters show.
- **Reminders:** on-screen pop-ups, in-system notifications and SMS, each sent once per event, reminder and recipient.
- **Notifications:** every new notification (proposals not moving, registrations to review, repeated failed sign-ins, database restores) also pops up on any open page and is sent as a text message to the recipient's mobile number. Several of one kind go out as one text, between 8 AM and 8 PM; security alerts go out at any time. Deliveries expected today or overdue, and events whose proposal is due today or overdue, always have a notification, even without a reminder of their own; proposals and deliveries that still need a follow-up pop up again at every sign-in until they are done. The Inbox can be searched by title, message, kind, or the ID of the related event or proposal, within the All, Unread or Read tab.
- **Delivery Monitoring:** one record per supplier and supply category, with an automatic Delivery ID (`DEL-2026-001`), one or more uploaded purchase order files (at least one, up to 10) and any number of items. Deleting a record moves it to the Archive, where it can be restored or permanently deleted. Only the remarks are optional. Leaving the add, edit or update page with unsaved changes asks first. One delivery can bring several items, and there can be as many deliveries as needed, each with an optional proof of delivery file; delivered and remaining quantities, progress and the status (Pending, Partially Delivered, Delivered) are worked out automatically. Nothing can be delivered beyond the ordered quantity, and a mistake is reversed instead of edited, so the full history is kept. The Supply and Property Officer sees the same records read-only. Each record's Export button (also in the Archive) opens a printable Delivery Record to print or save as PDF, with signature lines; every export is written to the Activity Logs. Events and proposals have the same Export button, which opens a printable Event Record or Proposal Record.
- **Laboratory Custodian and Supply and Property Officer:** besides their own pages, both have Activity Logs (their own work), Notifications (with pop-ups) and an Archive of the notifications they deleted. After signing in, the Supply and Property Officer opens on Delivery Status and the Laboratory Custodian on IT Asset Management. The Supply and Property Officer is notified when a delivery is expected today or overdue.
- **IT Asset Management (Laboratory Custodian):** the IT inventory is filled from the official property records file (Excel .xlsx or CSV). Columns are matched automatically and can be changed by hand; the import shows a preview first, matches records by Property Number, adds new ones, updates changed ones, never deletes, and never empties a saved value with a blank cell. Each import and its original file are kept in Import History. The inventory has search, filters (office, location, condition, shelf life), sorting and pages. Only Condition, Location, Accountable Person, Assigned To and Remarks can be edited; every change is logged with its old and new value. Shelf life is 5 years from the acquisition date: Within Shelf Life, Ending Within 12 Months, or Beyond Shelf Life, and a missing or invalid date is flagged. Needs migration `19_it_assets.sql`.
- **Laboratories (Laboratory Custodian):** the computer laboratories (name, room or building) and their stations (PC-01, PC-02, ...). The list shows how many stations each laboratory has and how many are Serviceable, For Repair or Unserviceable. A laboratory's page lists its stations with the IT assets at each one (System Unit, Monitor, Keyboard, Mouse, UPS, by Property Number) and the station's condition, which can be changed from its cell. Putting an asset at a station sets its Location to the laboratory's name; choosing an asset that is at another station moves it. A station or laboratory can be deleted only when no equipment is at it. Every change is logged. Needs migration `20_laboratories.sql`.
- **File viewer:** every uploaded file (event documents, proposal documents, purchase orders, proofs of delivery and appointment certificates) opens in the same in-page viewer: name, type, size and details, then the file itself with zoom (PDF and images), Download, Open in new tab and Close. Word, Excel and PowerPoint files show their details with Download. It is one component: `templates/_file_viewer.html`, `static/js/file_viewer.js` and `static/css/file_viewer.css`; a link opens it when made with `m.file_attrs()`, `m.view_file_button()` or `m.file_entry()` from `templates/macros.html`.
- **Export (Excel):** events, proposals and delivery records can be exported to `.xlsx`, following the search and filters in use. Importing edited delivery records (and the items of one record) with a review before saving is built but switched off: set `IMPORT_ENABLED = True` in `procurement/sheets.py` to turn it on.
- Activity Logs, Notifications and My Profile.

**Everywhere**
- Every action that changes data is recorded in Activity Logs (passwords, codes and form values are never stored).
- Pages follow the theme and position colours set by the Administrator. Confirmations and notifications use the system dialog and toast.

## Requirements

- Python 3.11 or newer
- PostgreSQL 14 or newer
- A Resend account for email, and a TextBee account (or the development mock) for SMS

## Setup (Windows / PowerShell)

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and fill in the database URL, a random `SECRET_KEY`, a separate random `OTP_PEPPER`, the Resend and SMS settings, and the Super Administrator details. Never commit `.env`. Generate each secret with:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

## Database

1. Create an empty PostgreSQL database, for example `PropertyManagementDatabase`.
2. Run `schema.sql` once in that database (pgAdmin 4 > Query Tool). It creates all the tables with their constraints, indexes, functions and triggers, and seeds the default settings.
3. Point `DATABASE_URL` in `.env` at it:

```text
DATABASE_URL=postgresql+psycopg2://postgres:YOUR_DATABASE_PASSWORD@localhost:5432/PropertyManagementDatabase
```

`schema.sql` is the source of truth. At start-up the application checks that the required tables and columns exist and stops with a clear message if not.

**Existing databases.** If your database was created from an older copy of this project, back it up and run the scripts in `migrations/manual` in numbered order (`01_` to `25_`). Every script is safe to run more than once, so you can run all of them. A database created from the current `schema.sql` does not need them. The same changes are available as Alembic revisions in `migrations/versions` (`flask db upgrade`).

After `11_remove_calendar_reference.sql` you may delete the old `uploads/institutional_calendars` folder.

`12_rename_events_table.sql` renames the events table to `program_events` (data, IDs and links are unchanged). Backups made before the rename can still be restored.

## Import from Proposal (Delivery Monitoring)

On **Add Delivery Record**, **Import from Proposal** (beside **Add Row**) reads the PROCUREMENT items of the proposal's
DETAILED BUDGETARY REQUIREMENTS table and adds them to the Items List: empty rows first, then new rows. Nothing is saved
until **Save Record**. The code is in `services/proposal_import.py`; the upload route is `import_proposal_items` in
`procurement/delivery.py`.

| Files | Needs |
| --- | --- |
| DOCX, XLSX, CSV | nothing extra |
| PDF with text | `pdfplumber` (in `requirements.txt`) |
| Scanned PDF, JPG, PNG, TIFF, BMP, WEBP | `opencv-python-headless`, `pytesseract` and the **Tesseract OCR** program |
| DOC, ODT, RTF | the **LibreOffice** program (converts them to DOCX) |

A program that is missing only affects its own file types: those files are reported as "not installed" and the others
are still imported. Install the programs on Windows:

1. **Tesseract OCR**: download the Windows installer from <https://github.com/UB-Mannheim/tesseract/wiki>, run it and keep
   the default folder (`C:\Program Files\Tesseract-OCR`). Or, where winget is available:
   `winget install UB-Mannheim.TesseractOCR`
2. **LibreOffice**: download from <https://www.libreoffice.org/download/>, install with the defaults
   (`C:\Program Files\LibreOffice`). Or: `winget install TheDocumentFoundation.LibreOffice`
3. Restart the application. Both are found in their default folders; elsewhere, set `TESSERACT_PATH` (to
   `tesseract.exe`) or `LIBREOFFICE_PATH` (to `soffice.exe`) in `.env`.

Tests: `.venv\Scripts\python -m pytest tests -v`. `tests/proposal_fixtures.py` makes the test proposals (Word, PDF,
scans, photos, Excel, CSV) in `tests/fixtures/generated/`; tests that need a missing program are skipped and say so.
Put a real proposal at `tests/fixtures/sample_proposal.docx` to test it too.

## Run

```powershell
python app.py
```

Open `http://127.0.0.1:5000`.

The Super Administrator account is created at first start-up from `SUPER_ADMIN_USERNAME`, `SUPER_ADMIN_EMAIL` and `SUPER_ADMIN_PASSWORD` (or with `flask seed-super-admin`). It is never created twice; remove the password from `.env` once the account exists. Administrators register on `/register` by choosing the Administrator position and are approved by the Super Administrator. Other positions are approved by an Administrator. The Super Administrator can also add an account directly: its temporary password is shown once, is not stored, logged or emailed, and must be replaced at the first sign-in.

### Commands

| Command | Purpose |
|---|---|
| `flask seed-super-admin` | Create the Super Administrator if it does not exist |
| `flask check-db` | Check the database connection and schema |
| `flask send-procurement-reminders` | Send email reminders, then event SMS reminders |
| `flask send-event-sms-reminders` | Send event SMS reminders only (e.g. every 15 minutes) |

A reminder is due from 08:00 Asia/Manila on its date for 23 hours; a missed one is not sent late. Failed SMS retry up to 3 times.

## Email and SMS

- **Email (Resend):** set `RESEND_API_KEY` and a verified sender in `MAIL_FROM`. Without it the app starts but cannot deliver codes.
- **SMS (TextBee):** set `SMS_ENABLED=True`, `SMS_PROVIDER=textbee` and `SMS_API_KEY` (optional `SMS_DEVICE_ID`, `SMS_API_BASE_URL` for self-hosting). Until a provider is connected, new registrations cannot complete in production, so mobile verification can never be bypassed.
- **Local testing:** `APP_ENV=development`, `SMS_ENABLED=True`, `SMS_PROVIDER=mock`. Messages are written to `instance/dev_sms_outbox.jsonl` and shown at `/dev/sms-outbox`.

To add another SMS gateway, write an `SmsProvider` subclass in `services/sms_service.py` and register it.

## Security notes

- OTPs are stored as HMAC digests with expiry, resend cooldown, resend cap and attempt limits.
- Sessions end when an account's status changes.
- Flask-Limiter uses in-memory storage for development; configure a shared Redis storage URI for production.
- Restoring a backup replaces all data in one transaction after a safety copy, signs everyone out, and requires typing `RESTORE` plus the administrator password.

## Project structure

```text
app.py, config.py, extensions.py   Application factory, settings, extensions
account/ admin/ auth/ superadmin/ procurement/   Blueprints (routes)
services/                          Business logic (audit, archive, proposals, reminders, SMS, email, ...)
database/models.py                 SQLAlchemy models
schema.sql                         Full PostgreSQL schema
migrations/manual/                 Numbered upgrade scripts for existing databases
migrations/versions/               Alembic revisions
templates/                         Jinja templates (layouts/app_shell.html is the shared shell)
static/                            CSS and JS per area (css/, js/, admin/, procurement_officer/, auth/)
tools/check_project.py             Offline project check
uploads/                           Uploaded files (not committed)
```

Conventions: a page loads its stylesheet through `{% block page_css %}`; templates contain no `<style>` blocks; page scripts get Jinja values through `data-` attributes; sub-pages use `{{ m.back_button(url, 'Page name') }}` from `templates/macros.html`.

## Checking the project

```powershell
python tools/check_project.py
```

Needs no database or network. It parses every Python file and checks that templates, static files, `url_for` endpoints and CSS references resolve.
