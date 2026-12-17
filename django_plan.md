# TPEMS: Full-Parity Migration Plan to Standalone Django Repository

**Target Repository:** `/Users/gvp/Desktop/github/practicalevaluationsystem-gvp-django`  
**Source Reference:** `/Users/gvp/Desktop/github/practicalevaluationsystem-new`

---

## 1. Executive Overview & Approved Architecture Decisions

This plan migrates **100% of the current functionalities** of **TPEMS (Transparent Practical Evaluation & Management System)** from Streamlit into a dedicated, production-ready **Django 5.2 LTS** repository at `/Users/gvp/Desktop/github/practicalevaluationsystem-gvp-django`.

### Locked Architectural Choices
- **Framework & Frontend:** **Django 5.2 LTS** + **HTMX** + **Custom CSS** preserving the current Gujarat Vidyapith theme (from `.streamlit/config.toml` and `assets/styles.css`).
- **Database Strategy:** **MySQL 8** (`PyMySQL` / `mysqlclient`) for production + **SQLite** for local development, using **fresh Django-managed migrations** plus an idempotent legacy data import command (`manage.py import_legacy_tpems`) to migrate existing data from `tpems.db` or legacy MySQL if needed.
- **AI Evaluation:** Upgrade Sarvam AI code review to support **both single-file GitHub URLs** (`blob`/`raw`) **and full multi-file GitHub repository scanning** via GitHub Trees API (with file extension filtering and token-budget truncation), executed via HTMX without holding DB connections open.
- **Production Deployment:** **Gunicorn** (multi-worker WSGI) + **WhiteNoise** static serving + **Dockerfile & `docker-compose.yml`** (App + Nginx + MySQL 8) sized for **200–300+ daily and concurrent users**.

Moving to Django directly resolves Streamlit's single-process WebSocket bottleneck by introducing:
- **Multi-worker WSGI execution** instead of a single stateful Python process.
- **On-demand PDF/Excel generation** via HTTP download endpoints (eliminating eager per-rerun ReportLab rendering).
- **ORM query optimization** (`select_related`, `prefetch_related`, SQL `Count`/`GroupBy` aggregations, and server-side pagination) eliminating all N+1 loops.
- **Standard Django migrations & startup** (no per-request schema introspection or seeding).
- **HTMX + server-rendered Django templates** for snappy partial updates (AI code analysis, inline edits, filters, modals, and confirmation dialogs) without full-page reloads.

---

## 2. Target Repository Structure

```text
practicalevaluationsystem-gvp-django/
├── manage.py
├── requirements.txt
├── Dockerfile
├── docker-compose.yml              # App (Gunicorn) + Nginx + MySQL/PostgreSQL (optional)
├── .env.example
├── config/                         # Django project package
│   ├── __init__.py
│   ├── settings/
│   │   ├── base.py
│   │   ├── dev.py
│   │   └── prod.py
│   ├── urls.py
│   ├── wsgi.py
│   └── asgi.py
├── apps/
│   ├── core/                       # RBAC decorators/mixins, AuditLog, logging, healthcheck, seed & legacy import commands
│   │   └── management/commands/
│   │       ├── seed_tpems.py
│   │       └── import_legacy_tpems.py
│   ├── accounts/                   # Custom User, bcrypt auth backend, Google OAuth, Student self-reg, LoginLog, PasswordReset
│   ├── academics/                  # Department, Program, Subject, FacultySubject, Practical, Assignment, Bulk Excel imports
│   ├── evaluations/                # Submission (create/edit/delete), Evaluation, Sarvam AI review (HTMX), PDF headers & signatures
│   ├── reports/                    # Monochrome ReportLab PDF service (Master & Student), XLSX/CSV/PDF admin exports
│   └── dashboard/                  # Admin interactive analytics, Faculty subject analytics, Student dashboard
├── static/
│   ├── css/tpems.css               # Institutional design system (adapted from assets/styles.css)
│   ├── js/htmx.min.js
│   └── images/gujarat-vidyapith-logo.png
├── media/
│   └── signatures/                 # Uploaded faculty/subject digital signature images
├── templates/
│   ├── base.html                   # Sidebar layout, role indicator, Admin "View as Faculty" switcher, flash messages
│   ├── accounts/                   # Login, Student self-registration, Google onboarding, Password reset
│   ├── administration/             # Master data (Programmes, Departments, Subjects), Faculty, Users, Bulk Imports, Reports, Permissions
│   ├── faculty/                    # Practical CRUD (subject-scoped), Assign to students, Evaluate + AI modal, PDF header settings, Progress
│   ├── student/                    # Subject-grouped practicals, Submit/Edit/Delete modal, Grades & PDF download
│   ├── dashboard/                  # Role-based dashboards + analytics partials
│   └── components/                 # Reusable HTMX partials, pagination, confirmation modals
└── tests/                          # pytest-django + Django TestCase test suite covering full parity
```

---

## 3. Complete Feature Parity Matrix (Source → Django Target)

Every capability currently implemented in `practicalevaluationsystem-new` will be replicated:

### A. Authentication, Security & RBAC (`apps/accounts`, `apps/core`)
- **Local Login & Lockout:** Username/enrollment or email + `$2b$` bcrypt verification (`services/auth_service.py`), 5 failed attempts account lockout (`MAX_FAILED_ATTEMPTS = 5`), `is_active` check, `last_login` update, and `LoginLog` audit entries (IP, browser, OS, status).
- **Django Session Security:** Native server-side/signed cookie sessions with `SESSION_COOKIE_AGE = SESSION_TIMEOUT_MINUTES * 60` (replaces Streamlit query-param token workaround).
- **Student Self-Registration:** Validates `@gujaratvidyapith.org` institutional email, extracts 9- or 12-digit enrollment number, dynamically filters Department → Programme → Semester (`1..total_semesters`), enforces min password length & uniqueness (`services/registration_service.py`).
- **Google OAuth 2.0 (Feature-Flagged):** Controlled by `ENABLE_GOOGLE_LOGIN` & `GOOGLE_HOSTED_DOMAIN` (`services/oauth_service.py`):
  - Auto-provisions/promotes `Administrator` for `ADMIN_EMAILS`.
  - Auto-registers non-student institutional emails as `Faculty`.
  - Routes first-time student emails (`FIRST_TIME_STUDENT_SETUP` / `NEEDS_STUDENT_PROFILE`) to Department/Programme/Semester onboarding.
- **Password Reset & SMTP:** SHA-256 hashed 30-minute reset tokens (`PasswordReset`) and HTML email delivery (`services/email_service.py`).
- **RBAC & Admin Role Switcher:** `Role`, `Permission`, `RolePermission` with `Administrator`, `Faculty`, `Student`, `External Examiner`, `Coordinator` + session-based `"View as Faculty"` switcher for Administrators (`app.py`).

### B. Administrator Workspace (`apps/academics`, `apps/accounts`, `apps/reports`)
- **Master Data CRUD:**
  - **Programmes:** Create/Update/Delete (`code`, `name`, `duration_months`, `total_semesters`, `department`) with enrolled-student delete guard; Bulk assign subjects to Programme & Semester.
  - **Departments:** Create/Update/Delete with subject-count delete guard.
  - **Subjects:** Create/Update/Delete (`code`, `name`, `semester`, `department`, `program`) with practical/faculty delete guards; Bulk Subject Excel Import with validation preview & template download.
- **Faculty Management:** Create new faculty or promote existing user, assign/replace subject mappings (`FacultySubject`), edit active status/password, guarded delete.
- **User Management:** Student roster filterable by Programme and grouped by Semester, All Users view, Create/Update/Delete (with student-profile/practical/evaluation/self-delete guards), and Bulk User Excel Import (`student`, `faculty`, `admin` templates, validation preview, duplicate/format checks).
- **Permissions Management:** Create custom permissions and grant permissions to roles.
- **Evaluation Exports:** Admin-wide `CSV`, `XLSX`, and `PDF` reports (`ui/reports.py`).

### C. Faculty Workspace (`apps/academics`, `apps/evaluations`, `apps/reports`)
- **Practical Creation (Due Date Required):**
  - Scoped to faculty's assigned subjects (`subjects_for_faculty`).
  - Auto-increments `practical_number` per subject.
  - Strictly enforces non-empty `title` and required `submission_date` (due date).
  - Supports `description`, `learning_outcome`, `difficulty` (`Easy`/`Medium`/`Hard`), and optional PDF fields (`unit_name`, `practical_code`, `assigned_date`).
  - Bulk Practical Excel Import scoped to assigned subjects with template download and preview.
- **Subject-Scoped Practical Editing & Deletion:**
  - Select Subject → Select Practical of that subject.
  - Edit **all stored fields**: `practical_number` (validated unique per subject), `title`, `description`, `learning_outcome`, `difficulty`, `max_marks`, `submission_date` (due date), `submission_days`, `unit_name`, `practical_code`, `assigned_date`.
  - **Deadline Sync:** Updating `submission_date` automatically updates `Assignment.deadline` (`datetime.combine(new_date, time.max)`) for all assigned students and recalculates `is_late` / `status` (`Submitted` vs `Late`) for ungraded submissions while preserving `Evaluated` records untouched.
  - Delete practical (blocked if any student submissions exist).
- **Assign Practicals to Students:** Auto-targets enrolled students matching the Subject's Programme and Semester; supports one-click "Assign to all eligible" or selective multi-student assignment, plus already-assigned roster status table.
- **Evaluation Queue & Sarvam AI Review:**
  - Subject-filtered queue of `Submitted` / `Late` submissions.
  - Displays practical context, student details, deadline, GitHub repo/file link button, and late-submission notice (restricting grades to `B–F` when `is_late=True`, `A–F` when on time).
  - HTMX **"Analyze Code with AI"** button calling `apps/evaluations/ai_service.py` (no open DB transaction held during external HTTP/LLM calls), supporting **both single-file URLs (`blob`/`raw`) and full multi-file GitHub repository scanning** via GitHub Trees API, returning suggested `remarks`, `suggestions`, and `viva_questions`.
  - Publish evaluation (`Evaluation.published = True`, `Assignment.status = "Evaluated"`, audit log).
- **PDF Header Settings & Signature Upload:**
  - Per-subject `SubjectHeaderConfig` CRUD (`institution_name`, `department_name`, `course_name`, `academic_year`, `subject_teacher`, `subject_title`).
  - Upload/remove digital signature image stored in `MEDIA_ROOT/signatures/`.
  - On-demand download of **Blank Master Practical List PDF**.
- **Student Progress & Reports:**
  - Per-subject student completion roster (Submitted/Graded/Pending + % progress bar) computed in a single aggregated query.
  - On-demand per-student **Personalized Practical List PDF** download endpoint + individual student practical drill-down.

### D. Student Workspace (`apps/evaluations`, `apps/reports`)
- **My Practicals (Grouped by Subject):**
  - Top-level and per-subject metrics (`Total`, `Pending`, `Submitted`, `Graded`) + progress bar + sorted status badges (`Pending`, `Overdue`, `Submitted`, `Late`, `Graded`).
  - On-demand per-subject **Practical List PDF** download endpoint.
  - Submit GitHub URL (repo root, GitHub blob file URL, or raw GitHub file URL), `branch`, and `documentation`/remarks; late submissions accepted with `is_late=True` flagging.
  - **Edit & Delete Submission (Ungraded Only):**
    - When `evaluation` exists (published or in progress) or `status == "Evaluated"`: read-only grade/marks/remarks/suggestions view — **no edit and no delete**.
    - When **not graded**: students can **Edit** their submission and **Delete** their submission (with confirmation modal), reverting assignment status to `Assigned` and recording a `DELETE_SUBMISSION` audit log.

### E. Dashboards & Analytics (`apps/dashboard`)
- **Admin Dashboard:**
  - *Practical Tracking View:* Search & status filter table (paginated + `select_related`).
  - *Interactive Analytics View:* Global filters (academic year, department, semester, subject, faculty, practical, student, grade, status, date range), executive KPI cards (Average/Highest/Lowest Grade, Pass %, Fail %), Plotly/Chart.js visualizations, and CSV export.
- **Faculty Dashboard:** Subject analytics overview (Graded / Pending Evaluation / Pending Submission per subject) + searchable practical status table scoped to faculty's assigned subjects.
- **Student Dashboard:** KPI summary cards, Assigned / Submitted / Pending / Graded tables, and Grades feedback accordion.

---

## 4. Phased Implementation Roadmap

### Phase 1: Repository Bootstrap & Data Layer (`practicalevaluationsystem-gvp-django`)
1. Initialize Django 5.2 LTS project (`config/`, `apps/`, `templates/`, `static/`, `media/`, `requirements.txt`, `.env.example`, `Dockerfile`, `docker-compose.yml`).
2. Configure split settings (`dev.py` with SQLite, `prod.py` with MySQL 8 + connection pooling `CONN_MAX_AGE`) and JSON rotating logging (`JSONFormatter`).
3. Define all 17 ORM models with indexes matching `models/schema.py` (`Role`, `Department`, `Program`, `User`, `Student`, `Subject`, `FacultySubject`, `Practical`, `Assignment`, `Submission`, `Evaluation`, `AuditLog`, `Permission`, `RolePermission`, `LoginLog`, `PasswordReset`, `SubjectHeaderConfig`) and generate initial Django migrations.
4. Implement `manage.py seed_tpems` (idempotent `seed.py` parity) and `manage.py import_legacy_tpems --source <sqlite_or_mysql_url>` to migrate existing users, students, subjects, practicals, assignments, submissions, evaluations, header configs, signatures, and logs without password re-hashing.

### Phase 2: Accounts, Auth, OAuth & RBAC
1. Implement `BcryptAuthBackend` (`$2b$` compatibility + lockout + `LoginLog`).
2. Build login, logout, student self-registration, Google OAuth 2.0 + first-time student/faculty/admin onboarding, and password reset views + templates.
3. Build RBAC permission decorators/mixins (`@role_required`, `@permission_required`) and Admin `"View as Faculty"` session switcher.

### Phase 3: Core Academics, Evaluation & Student Submission Flows
1. Build Admin views for Master Data (`Program`, `Department`, `Subject`), Faculty assignment, User management, Permissions, and Bulk Excel Imports (`openpyxl`/`pandas`).
2. Build Faculty views for Practical Create (required due date), Subject-scoped Practical Edit (all fields + deadline sync), Practical Delete, Assign to Students, and Evaluation + HTMX Sarvam AI review.
3. Build Student views for Practicals list, Submit, Edit (ungraded only), Delete with confirmation modal (ungraded only), and Grade feedback.

### Phase 4: PDF Service, Reports & Analytics Dashboards
1. Port `services/pdf_service.py` (ReportLab monochrome institutional PDFs including the single-page row-chunking fix) as on-demand `HttpResponse` streaming endpoints (`GET /reports/subject/<id>/master-pdf/`, `GET /reports/subject/<id>/student/<sid>/pdf/`).
2. Port Subject Header Settings + Signature image upload to `MEDIA_ROOT`.
3. Port Admin CSV/XLSX/PDF exports and Role Dashboards using SQL aggregations (`annotate`, `Count`, `Avg`) and `select_related`/`prefetch_related`.

### Phase 5: Verification, Performance Testing & Deployment Config
1. Port and expand pytest suite (`tests/` using `pytest-django`) covering auth/lockout, OAuth, registration, practical validation & deadline sync, ungraded submission edit/delete, grading restrictions, bulk imports, and PDF generation.
2. Verify zero N+1 hotspots (`assertNumQueries`) on key dashboard and roster views.
3. Configure Gunicorn (`wsgi.py`) + WhiteNoise/Nginx static & media serving for 200–300+ concurrent/daily users.
