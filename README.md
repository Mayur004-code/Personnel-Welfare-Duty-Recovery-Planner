<img src="assets/army_welfare_96.png" align="right" width="88" alt="Welfare Planner emblem">

# Personnel Welfare & Duty Recovery Planner

A Python desktop application for comparing planned shifts with actual duty hours, calculating rest between shifts, and tracking welfare follow-ups.

**Python · CustomTkinter · SQLite · Matplotlib · ReportLab**

[Windows setup](#windows-setup) · [Code guide](#code-guide) · [Tests](#tests) · [Project presentation](Personnel_Welfare_Project_Presentation.pptx)

> **Academic prototype for fictional data.** The review indicators help a person decide what to look into. They cannot diagnose a medical condition or determine fitness for duty. The application has no official certification for operational use.

## How it works

Suppose a fictional staff member is scheduled to finish duty at 22:00. The shift actually ends at 00:30 the next morning, and the next shift starts at 07:00. The schedule suggests **9 hours** of rest. The recorded times show **6 hours and 30 minutes**.

The planner keeps both timelines so a reviewer can see the difference, check the underlying records and document any follow-up.

| Task | What the application does |
| --- | --- |
| Record duty | Keeps schedules and actual duty records separate, checks for overlapping entries and handles overnight shifts. |
| Check recovery time | Calculates rest intervals and compares them with configurable thresholds. |
| Collect voluntary feedback | Records sleep, fatigue, stress, energy and overall wellbeing. Paper entry supports English and Hindi. CSV and read-only Google Sheets imports are also available. |
| Review a case | Shows the reasons behind each attention level and distinguishes insufficient data from low concern. Reviewers can assign a case, add notes and track its history. |
| Report findings | Exports CSV and PDF reports covering planned versus actual duty, rest intervals and wellbeing. PDFs can be password protected. |

## Windows setup

Install Git and Python 3.11 with Tkinter. Open PowerShell in the folder where you want to keep the project and run these commands.

```powershell
git clone https://github.com/Mayur004-code/Personnel-Welfare-Duty-Recovery-Planner.git
cd Personnel-Welfare-Duty-Recovery-Planner
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

On first launch, create the **Administrator** account. Add a fictional personnel record and enter two completed shifts on consecutive dates. Open **Rest Analysis** to check the interval between them. You can try this workflow without connecting Google Sheets.

### Data and access

- **Accounts** — Administrator and Duty Clerk roles control access to screens and actions. The app uses Argon2id password hashing and checks for inactive sessions.
- **Local storage** — On Windows, the default folder is `%LOCALAPPDATA%\PersonnelWelfarePlanner`. It contains `welfare_planner.db` and separate folders for backups, exports and logs. Set `PWP_DATA_DIR` to choose a different location.
- **Optional Google Sheets import** — Set `PWP_GOOGLE_CREDENTIALS_FILE` to the local path of a service-account JSON file. Give the service account read access only to the intended test spreadsheet.
- **Repository privacy** — Keep credentials, local environment files, databases, reports and backups out of Git. Use fictional records in demos and screenshots.

## Code guide

| Start here | What to look for |
| --- | --- |
| [Entry point](main.py) and [application window](ui/app_window.py) | Startup, navigation, permission checks and session expiry |
| [Duty management](modules/duty_management.py) | Schedule validation and overlap checks |
| [Welfare rules](modules/welfare_rules.py) | How records and voluntary ratings contribute to an attention level |
| [Review service](modules/welfare_review.py) | Reviewer assignment, case history and transitions from Pending to In Review to Resolved |
| [Google Sheets and CSV imports](modules/google_sheets.py) | Input validation and rejection details |
| [Database schema](database/schema.py) and [reports](modules/reports.py) | SQLite storage and report generation |

## Tests

From the project folder, install the development dependencies and run the test suite.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

The tests cover [overnight and month-end shifts](tests/test_duty_calculations.py), [duplicate responses and corrections](tests/test_wellbeing.py), and [review thresholds and incomplete records](tests/test_welfare_review.py).
