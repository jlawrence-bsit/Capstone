# CCSFP Property Management System

A web application for CCSFP personnel to manage accounts, procurement events, proposals and notifications. Built with Flask, SQLAlchemy and PostgreSQL.

## Features

**Accounts and access**
- Three-step registration (personal, institutional, security) with appointment certificate upload (PDF/JPG/JPEG/PNG, 5 MB max) and email OTP. The account can sign in only after approval.
- Email/password sign-in, OTP password recovery, and a Terms and Conditions acceptance step.
- When the Super Administrator publishes or restores a new version of the Terms and Conditions, every signed-in user gets a pop-up within about 30 seconds, without signing in again: **View Updated Terms** shows the new version, **Acknowledge** records it (once per user and version; shown in Activity Logs). Users who were signed out get it on the first page after they sign in, and at every sign-in until they acknowledge it; only the publisher, and accounts that already accepted that version when registering, are not asked.
- Roles: Super Administrator, Administrator, and operational positions (Procurement Officer, Property Officer, Laboratory Custodian and others).
- **My Profile** for every role: name, email and password. An email change needs the current password and a code sent to the new address. Sign-in Activity lists recent sign-ins and can sign out every other device; changing the password does the same. The page adapts to phones, tablets and wide screens.

**Super Administrator** (`/super-admin`)
- **Dashboard** (system health, users, registrations, security alerts, recent activity), **User Management** (every account: review registrations, add accounts, reset passwords, sign out devices, suspend or reactivate several at once), **System Health** (services with an email test, maintenance mode, database check and optimize, pausing or running reminders, recent errors, undelivered emails), **Security Monitoring** (block and unblock IP addresses, automatic blocking, sign out everyone, mark alerts as reviewed), Activity Logs (all categories), **System Configuration** (the same pages and settings as the Administrator's), **Backup & Recovery** (create, check, download, upload, restore, and automatic daily or weekly backups) and Terms & Conditions (drafts and immutable published versions).
- **Performance** (response times, failed pages, server load; an incident is opened when a limit is reached), **Database** (check, optimize, tables and connections), **Incidents** (opened by the system or by hand, followed until resolved), **Active Sessions** (who is signed in; end one browser or sign everyone out), **Security Policy** (account lockout, automatic blocking, idle sign-out, password rules) and **Module Access** (each module open, view only or closed). Lockout, automatic blocking and idle sign-out are off until turned on. Every backup can be compared with the current records before it is restored.

**Administrator** (`/admin`)
- Dashboard, User Management (operational users), Activity Logs, Notifications and My Profile.
- **System Configuration** with sub-pages in the sidebar: Appearance & Branding (system name with a browser-tab preview, theme colours, logo, login background; the two images are kept in the database, so every device shows them) and Registration Positions (accounts, modules and colour per position).

**Procurement Officer** (`/procurement-officer`)
- **Program & Activity Schedule:** events with a period picked on a two-month calendar, a lead time (90 days or more), and reminders before, on or after the submission deadline (deadline = period start minus lead days). Saving an event that starts in fewer than 90 calendar days asks for confirmation first. Upload proposal documents (drag and drop, 20 MB each) and submit.
- **Proposal Management:** submitting an event creates one proposal per uploaded document. The list shows Proposal No., Event ID, Proposal Name (file name), date and office, with search, office, status (In Progress, Needs follow-up, Completed) and last-update date filters, and sorting. Each proposal has an office assignment and an append-only tracking history. A proposal that has not moved for two working days is marked in red (row, panel and sidebar count) until its office is updated; completed ones are not. Once a proposal has been at every active office, Confirm Completion marks it Completed (filterable, shown in the list, the event and its printable record); its office can then no longer be changed, unless the completion is undone with Undo Completion.
- **Offices** (button in Proposal Management): a page with the offices a proposal goes through, in routing order (add, rename, order, choose the starting office, delete; an office that proposals went through stays in their history, and adding its name again brings it back).
- **Readable IDs:** Event ID (`2026-EVT-01`) and Proposal No. (`2026-0001`, when the document has none of its own) are assigned by the database and restart each year.
- **Archive:** deleting an event, proposal or notification moves it to the Archive after a confirmation. Deleting a record does not change the records related to it: proposals stay when their event is deleted and completed notifications stay completed. Permanently deleting a proposal erases it at once, so its Proposal No. can be used again; its event keeps the file, and notifications about it stay as text. The Archive page lists everything in one table with type, keyword, and deletion-date filters and sorting, opens the read-only contents of a record when its row is clicked, and offers Restore or Delete permanently for one record, the ticked records, or everything the filters show.
- **Reminders:** on-screen pop-ups and in-system notifications, each created once per event, reminder and recipient.
- **Notifications:** every new notification (proposals not moving, registrations to review, repeated failed sign-ins, database restores) also pops up on any open page. Deliveries expected today or overdue, and events whose proposal is due today or overdue, always have a notification, even without a reminder of their own; proposals and deliveries that still need a follow-up pop up again at every sign-in until they are done. The Inbox can be searched by title, message, kind, or the ID of the related event or proposal, within the All, Unread or Read tab.
- **Delivery and Acquisition (Supply and Property Officer):** two stages, driven by the documents (see *Delivery and Acquisition from documents* below). **Delivery:** upload the Notice of Delivery and the Expected Items List, check what was read, and save a Delivery Record with an automatic Delivery ID (`DEL-2026-001`), the notice details, the expected items and the original files. **Acquisition:** upload the Delivered Items List of a record; it is read, compared with the items still expected (Complete, Incomplete, Excess, Item Discrepancy) and shown side by side, and the officer confirms it with remarks, the reason for any discrepancy and follow-up actions. Delivered and remaining quantities, progress and the status (Pending, Partially Delivered, Delivered) follow on their own; nothing is received beyond the expected quantity. Notice details and expected items can be corrected until the first acquisition. Deleting a record moves it to the Supply and Property Officer's Archive. Records made with the earlier typed form stay viewable and can take acquisitions. Each record's Export button opens a printable Delivery Record with its acquisitions.
- **Property and MOOE, and Common-Use Supplies (Supply and Property Officer):** two lists filled from imported files (Excel, PDF or CSV) that keep the columns of the files. Before saving, a preview shows which rows are new, updated, unchanged or not imported (headings and totals). A row updates the record with the same property or stock number (and description, when items share a number), or the same description when there is no number; an import never deletes. A Condition column, and in Property and MOOE a Remarks column, is added when the file has none; both can be typed in the preview, and a blank one keeps the saved value. The lists have a search over every column, filters made from the columns whose values repeat, sorting, an Excel export of what is shown that can be imported again, and deleting of ticked records. Imports, exports and deletions are logged. The rules are in `services/property_manager/property_records.py`. Needs migration `34_property_records.sql`.
- **Supply Distribution (Supply and Property Officer):** records what is given out of the common-use supplies: the date, school year and semester, employees or students (an office or group, or all), how many people were served, and the items with their quantities, what was left over and what was lacking. **Usage Trends** shows how much of each item one person uses in a semester and whether it rises or falls. **Plan Next Distribution** suggests a quantity for each item: the average of the last 6 semesters (newer ones count more) × the number of people + an allowance, rounded up, and what is still to request after the stock; at least 3 semesters of history are needed. A distribution is subtracted from the stock of Common-Use Supplies only when that box is ticked, and gives it back when it is edited or deleted. Deleted ones go to the Archive. The rules are in `services/property_manager/supply_distribution.py`. Needs migration `38_supply_distributions.sql`.
- **Import & Export History (every role that imports or exports):** each file imported to or exported from the system, with its page, records, filters and who did it, and the file itself to download again. Each role sees its own history and the Super Administrator sees every role's; nothing in it can be edited or deleted. The files are kept in the database (`transfer_files`, migration `39_transfer_files.sql`), so they can be downloaded on any device, with a copy in `uploads/transfer_history`. Files made before that migration are added when the page is opened on the computer that has them. The rules are in `services/shared/transfer_history.py`. Needs migration `35_transfer_history.sql`; without it, imports and exports work as before and are not recorded. View shows the whole file as a table (`services/shared/file_table.py`). Files the Laboratory Custodian imported before this page was there are added once with `flask add-older-imports` (`--list` only shows them).
- **Laboratory Custodian and Supply and Property Officer:** besides their own pages, both have Activity Logs (the work of every account in their position), Notifications (with pop-ups) and an Archive of the notifications they deleted (the Supply and Property Officer's also holds deleted delivery records, and the Laboratory Custodian's the deleted laboratories, maintenance schedules and maintenance records: each is kept whole and can be restored as it was, with its PCs or items, or deleted permanently; the rules are in `services/shared/deleted_records.py`, and until migration `37_deleted_records.sql` is run these are deleted permanently at once). After signing in, the Supply and Property Officer opens on Delivery and Acquisition and the Laboratory Custodian on IT Equipment Management. The Supply and Property Officer is notified when a delivery is expected today or overdue.
- **IT Equipment Management (Laboratory Custodian):** the IT inventory is filled from imported files: Excel (`.xlsx`, `.xls`), PDF (with text, or scanned with Tesseract OCR) or CSV. Every import gets its own reference (`IMP-2026-0007`) and its own display with the file's own columns, kept in Import History and never merged with another. Before saving, a preview shows what the file holds and which assets its rows belong to; sheets and columns are recognized automatically, and all the sheets of a workbook that list assets are read together (the file's own Remarks and Condition columns are used, each is added when the file has none, and both can be edited there; where the file gives no value, the asset's saved one is kept (noted as from the previous record), a different one is shown with the saved one and replaces it only after Confirm, and one that neither has stays blank). Rows are connected to the same physical assets by Property Number and Serial Number, whatever the columns are called; the file is followed as it is: its Property Number decides, then its Serial Number, with a note when they differ from the saved ones; a row with neither is kept in the import only. An import fills in empty official details (codes, description, acquisition date and cost, office) but never replaces them (the acquisition year is the file's Acquisition Date or, when that is blank, the first four digits of the property number, until a file gives a real date), so age, serviceable life and warranty continue; condition, location, accountable person, assigned user and remarks follow the newest import, and a blank cell never empties a saved value. After Confirm the main page shows the newest import in the same six columns for every file (property code, acquisition date, description, cost, location and condition; no value where an item has no condition); the others, such as the accountable person, are on the View page and found by the search. Each asset's page lists every import it appears in. The rules are in `services/lab_custodian/asset_imports.py`; the displays are JSON in `it_asset_imports.report`, so new columns need no migration. The inventory has search, filters, sorting and pages; only Condition, Location, Accountable Person, Assigned To and Remarks can be edited, and every change is logged. Needs migration `19_it_assets.sql`.
- **IT Maintenance (Laboratory Custodian):** what needs maintenance and when. The page lists every item on a schedule, laboratory by laboratory, with its condition, last maintenance, next due date and status, and a button that records its maintenance. The filters are status, equipment (Windows PC, Mac PC, Printer, Air Conditioner), laboratory and condition. **Scheduling**, its button, is the table of the equipment that is maintained automatically: a name (Windows PC, Mac PC, Printer, Air Conditioner, or any other word, such as Projector), an interval of 1 to 60 weeks or months, and the date it comes to, counted from today (Date Equivalent). An item goes on the schedule of its equipment as soon as it is imported; a PC when it is assigned to a laboratory, and it leaves it when it is taken out. Windows PCs and Mac PCs start with every week, printers with every 3 months and air conditioners with every 6 months; a row can be changed, added or deleted. Each item is due from its own acquisition date, and an asset belongs to one maintenance at most (`services/lab_custodian/cleaning_schedules.py`, `maintenance_scheduling.py`). Each is Overdue, Due Soon (within 30 days, or the last third of an interval in weeks) or Up to Date, with search, filters, sorting and exports, and the sidebar shows how many items are due today or overdue. Those are marked in red (due soon: amber) in the list, on the asset's page and in the notification, read or not, until the maintenance is recorded. A maintenance done has a date, the condition after (which also updates the item), the work done and remarks. Record on a row is for that item only; items ticked in the list are recorded together and share them, and those of a notification are recorded one at a time; the user who records it is the one who performed it. The next due date is the latest maintenance plus the interval. Maintenance History, a panel of its own, keeps every record with the schedule's name and the due date as they were; deleting an item's latest record puts its due date and condition back. Every change is logged. The Laboratory Custodian is notified (with pop-ups) when items are due soon and again when they are overdue, one notification per maintenance and due date (`services/lab_custodian/maintenance_reminders.py`). The rules are in `services/lab_custodian/asset_maintenance.py`. Needs migration `33_asset_maintenance.sql`; intervals in weeks also need `36_maintenance_weeks.sql`.
- **Equipment Disposal (Laboratory Custodian):** the condemned equipment. An item for repair or unserviceable, and a PC at the end of its serviceable life, has a Condemn button, which opens an assessment form (date, who assessed and approved it, findings, recommended disposal); the PCs of a Serviceable Life page can be ticked and share one form. A condemned item leaves the equipment list, its laboratory and its maintenance schedule, and is listed here with the reason, the date and who condemned it. Condemning is final: a condemned item cannot be restored (`services/lab_custodian/equipment_disposal.py`). Needs migration `44_condemned_equipment.sql`.
- **Transfer Report (Laboratory Custodian):** the equipment moved from a laboratory to another, or to the Storage Room. A PC of a laboratory, several that are ticked, or one item from its page is transferred with a form: destination, date, reason, and who released, received and approved it. A PC takes the first vacant PC number of its new laboratory, or the next one; the other items at it go along, the Location follows, and the Accountable Person stays that of the file. Macs and Windows PCs do not share a laboratory; the limit of 40 PCs is for the automatic assignment only. Each transfer keeps its report (`PTR-2027-0001`) with the items as they were, and a printable accountability form with the places for the signatures (`services/lab_custodian/equipment_transfers.py`). Needs migration `45_equipment_transfers.sql`.
- **Other equipment of a laboratory (Laboratory Custodian):** an item that is not a PC (an air conditioner, a printer, ...) is assigned to a laboratory by the user only, with Assign to Laboratory on its page. Its Location becomes that laboratory, the laboratory lists it under Other Equipment, and Transfer moves it (`services/lab_custodian/laboratory_items.py`). Needs migration `46_laboratory_items.sql`.
- **Laboratories (Laboratory Custodian):** the computer laboratories and their stations (PC-01, PC-02, ...). Add Laboratory asks for its name and lists the PCs and Macs in no laboratory, of which up to 40 can be chosen for it. When waiting PCs are too few for an automatic laboratory and the others are full, their Assign button opens it with them chosen. The list shows how many PCs each laboratory has, and can be filtered by what is recorded about them: the Working, Issue and Remarks columns of its file and the conditions of its items (a PC with nothing recorded counts as Not Checked). A laboratory's page lists its stations with the IT assets at each one (System Unit, Monitor, Keyboard, Mouse, UPS, by Property Number) and the station's condition, which can be changed from its cell. Putting an asset at a station sets its Location to the laboratory's name; choosing an asset that is at another station moves it. A station or laboratory can be deleted only when no equipment is at it. After an IT asset file is imported, its PCs that are in no laboratory yet are highlighted and a pop-up asks whether to assign them now or later; on Yes, Assign Now they are placed, oldest acquisition date first: laboratories with fewer than 40 PCs are filled first, then new ones are added; PCs already in a laboratory stay (`services/lab_custodian/pc_distribution.py`). Files are imported in IT Equipment Management only, not in a laboratory. Every change is logged. Needs migration `20_laboratories.sql`.
- **File viewer:** every uploaded file (event documents, proposal documents, purchase orders, proofs of delivery and appointment certificates) opens in the same in-page viewer: name, type, size and details, then the file itself with zoom (PDF and images), Download, Open in new tab and Close. Word, Excel and PowerPoint files show their details with Download. It is one component: `templates/shared/_file_viewer.html`, `static/js/file_viewer.js` and `static/css/file_viewer.css`; a link opens it when made with `m.file_attrs()`, `m.view_file_button()` or `m.file_entry()` from `templates/shared/macros.html`.
- **Search:** the lists of items and records first look for the words as they are typed ("Laboratory 1"); when no record has them so, every record with at least one of the words is shown, those with more of them first ("floor cpu": the floor mounted air conditioners and the CPUs). Users, sessions, logs and histories need every word (`services/shared/search.py`, `static/js/table_filter.js`).
- **Export (Excel):** events, proposals and delivery records can be exported to `.xlsx`, following the search and filters in use. Importing edited delivery records (and the items of one record) with a review before saving is built but switched off: set `IMPORT_ENABLED = True` in `users/procurement_officer/excel_files.py` to turn it on.
- Activity Logs, Notifications and My Profile.

**Everywhere**
- Every action that changes data is recorded in Activity Logs (passwords, codes and form values are never stored).
- Pages follow the theme and position colours set by the Administrator. Confirmations and notifications use the system dialog and toast.

## Requirements

- Python 3.11 or newer
- PostgreSQL 14 or newer
- A Resend account for email

## Setup (Windows / PowerShell)

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and fill in the database URL, a random `SECRET_KEY`, a separate random `OTP_PEPPER`, the Resend settings, and the Super Administrator details. Never commit `.env`. Generate each secret with:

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

**Existing databases.** If your database was created from an older copy of this project, back it up and run the scripts in `migrations/manual` in numbered order (`01_` to `42_`). Every script is safe to run more than once, so you can run all of them. A database created from the current `schema.sql` does not need them. The same changes are available as Alembic revisions in `migrations/versions` (`flask db upgrade`).

After `11_remove_calendar_reference.sql` you may delete the old `uploads/institutional_calendars` folder.

`12_rename_events_table.sql` renames the events table to `program_events` (data, IDs and links are unchanged). Backups made before the rename can still be restored.

## Delivery and Acquisition from documents

The documents can be PDFs (with text, scanned or password-protected) or photos (JPG, PNG), several pages each. They are
read with the same readers as the proposals (`services/shared/proposal_import.py`): pdfplumber for PDFs with text, and OpenCV
with **Tesseract OCR** for scans and photos. Nothing depends on one layout:

- **Notice details** (`services/property_manager/delivery_reading.py`) are found by their labels wherever they are (a table, "Label: value"
  lines, or a label starting a line), tolerating OCR mistakes: Control No., Date, P.R. No., C.A.F.O.A. No., Contract/P.O.
  No., Delivery Receipt/Sales Invoice, A.I.R. No. and more. No supplier is recorded (the column was dropped in
  `27_delivery_item_columns.sql`). Any other labelled value is kept as written
  (`delivery_records.notice_fields`, JSONB) and flagged for review.
- **Item tables** are recognised by their headings in any order (No., Qty, Unit, Description, Particulars, U/M...) or,
  without headings, from their content. Wrapped text is joined to its item, totals are skipped, and lines such as
  `18 1000 pc(s) ENVELOPE, brown long` are read when there is no table. Requisition and Issue Slips work as they are:
  a heading over two rows ("Requisition" over "Description"), a second Quantity column (kept as "Issuance Quantity"),
  Stock No. and Remarks.
- **Any columns:** each record keeps the columns of its items table in the document's order
  (`delivery_records.item_columns`, JSONB; `migrations/manual/27_delivery_item_columns.sql`) and the other columns'
  values per item (`delivery_items.details`, JSONB). The Delivered Items List of each acquisition does the same
  (`delivery_acquisitions.item_columns`, `delivery_received_rows.details`;
  `migrations/manual/28_acquisition_item_columns.sql`). The review sheets, the details page and the printed record show
  those columns; the officer can add, rename or remove columns. Description, Quantity and Unit are always there: the
  delivery is compared on them.
- **Photos** are turned the right way up when taken sideways, small pictures are enlarged and the light evened out.
  Tables ruled only between their columns are read column by column, with the rows lined up by height (a photo is
  seldom flat), an item running from the line with its quantity to the next.
- Uncertain values are highlighted, and saving asks the officer to confirm they were checked.
- **Comparison** (`services/property_manager/delivery_compare.py`) standardises descriptions and units (pc / pcs / pc(s) / piece) before
  pairing rows; the officer can pair a row by hand ("Match to").
- The files, what was read, the officer's corrections and each confirmed comparison are kept (`delivery_documents`,
  `delivery_acquisitions`, `delivery_received_rows`; `migrations/manual/26_delivery_acquisition.sql`).

The steps are in `services/property_manager/delivery_flow.py` and the pages in `users/property_manager/delivery_acquisition.py`. Uploads waiting for review
are kept in `uploads/delivery_pending` for up to 3 hours; saved documents are in `uploads/delivery_documents`.

## Document readers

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
| `flask system-unlock` | Turn off maintenance mode, unblock every address and account, and open every module, when nobody can sign in to do it |
| `flask check-db` | Check the database connection and schema |
| `flask send-procurement-reminders` | Send email reminders, then create the on-screen reminders |
| `flask create-event-reminders` | Create the on-screen reminders and notifications only (e.g. every 15 minutes) |

A reminder is due from 08:00 Asia/Manila on its date for 23 hours; a missed one is not created late.

## Email

- **Email (Resend):** set `RESEND_API_KEY` and a verified sender in `MAIL_FROM`. Without it the app starts but cannot deliver codes.

## Security notes

- OTPs are stored as HMAC digests with expiry, resend cooldown, resend cap and attempt limits.
- Sessions end when an account's status changes.
- Flask-Limiter uses in-memory storage for development; configure a shared Redis storage URI for production.
- Maintenance mode, blocked addresses, the security policy, module access, active sessions, incidents, performance figures, the backup schedule and the error list are files in `instance/` (`SYSTEM_STATE_FOLDER`), not in the database: they work while the database is down, and are not part of a backup.
- Behind a reverse proxy, set it up so the app sees the visitor's own address; otherwise every visitor shares the proxy's address and it must not be blocked.
- Restoring a backup replaces all data in one transaction after a safety copy, signs everyone out, and requires typing `RESTORE` plus the administrator password.

## Project structure

```text
app.py, config.py, extensions.py   Application factory, settings, extensions
auth/ account/                     Sign-in and registration; My Profile (every role)
users/                             Pages of each role: super_admin/, admin/, procurement_officer/, property_manager/
                                   (Supply and Property Officer), lab_custodian/; shared/ for two or more roles
services/                          Business logic (archive, proposals, reminders, ...), in the same six folders
database/models.py                 SQLAlchemy models
schema.sql                         Full PostgreSQL schema
migrations/manual/                 Numbered upgrade scripts for existing databases
migrations/versions/               Alembic revisions
templates/                         Jinja templates, a folder per role, auth/, account/ and shared/
                                   (layouts/app_shell.html is the shared shell)
static/                            CSS and JS: a folder per role and auth/; css/ and js/ for two or more roles
tools/check_project.py             Offline project check
uploads/                           Uploaded files (not committed)
```

Conventions: a page loads its stylesheet through `{% block page_css %}`; templates contain no `<style>` blocks; page scripts get Jinja values through `data-` attributes; sub-pages use `{{ m.back_button(url, 'Page name') }}` from `templates/shared/macros.html`.

## Checking the project

```powershell
python tools/check_project.py
```

Needs no database or network. It parses every Python file and checks that templates, static files, `url_for` endpoints and CSS references resolve.
