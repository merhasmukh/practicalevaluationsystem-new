from datetime import date, datetime, timedelta
import pandas as pd
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from core.database import Base
from services.auth_service import ensure_role, hash_password, verify_password
from models.schema import Assignment, Department, FacultySubject, Practical, Student, Subject, Submission, User
from ui.reports import excel_report, pdf_report
from services.core_services import (
    assign_faculty_subjects,
    assign_practical,
    build_practical_import_template,
    create_practical,
    delete_department,
    delete_practical,
    delete_subject,
    delete_submission,
    delete_user,
    faculty_practicals,
    grade_submission,
    import_practicals_from_dataframe,
    save_submission,
    set_user_active_status,
    subjects_for_faculty,
    submissions_for_faculty,
    update_practical,
    validate_bulk_user_import,
    validate_practical_import,
)


def setup_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def seed_world(db):
    faculty_role = ensure_role(db, "Faculty")
    student_role = ensure_role(db, "Student")
    admin_role = ensure_role(db, "Administrator")
    department = Department(name="CS", code="CS")
    db.add(department); db.flush()
    admin = User(username="admin", full_name="Admin", email="a@x", password_hash="x", role=admin_role)
    faculty = User(username="faculty", full_name="Faculty", email="f@x", password_hash="x", role=faculty_role)
    subject = Subject(code="CS1", name="Lab", semester=1, department=department)
    other_subject = Subject(code="CS2", name="Other Lab", semester=1, department=department)
    student_user = User(username="student", full_name="Student", email="s@x", password_hash="x", role=student_role)
    student = Student(user=student_user, enrollment_no="E1", semester=1)
    other_student_user = User(username="student2", full_name="Student 2", email="s2@x", password_hash="x", role=student_role)
    other_student = Student(user=other_student_user, enrollment_no="E2", semester=1)
    db.add_all([admin, faculty, subject, other_subject, student_user, student, other_student_user, other_student]); db.commit()
    return {
        "db": db,
        "department": department,
        "admin": admin,
        "faculty": faculty,
        "subject": subject,
        "other_subject": other_subject,
        "student": student,
        "other_student": other_student,
    }


def test_password_roundtrip():
    value = hash_password("secret")
    assert verify_password("secret", value)
    assert not verify_password("wrong", value)


def test_assign_submit_and_grade():
    db = setup_db()
    world = seed_world(db)
    practical = Practical(subject=world["subject"], practical_number=1, title="Build", created_by=world["faculty"].id, submission_days=7)
    db.add(practical); db.commit()
    assert assign_practical(db, practical, world["faculty"].id) == 2
    assignment = db.scalar(select(Assignment).where(Assignment.student_id == world["student"].id))
    submission = save_submission(db, assignment.id, "https://github.com/example/repo", world["student"].user_id)
    evaluation = grade_submission(db, submission.id, world["faculty"].id, "A", "Good", "Keep testing")
    assert evaluation.grade == "A"
    assert len(excel_report(db).getvalue()) > 0
    assert len(pdf_report(db).getvalue()) > 0


def test_github_file_url_accepted():
    """Students can submit a direct file link (blob or raw) instead of a repo root."""
    db = setup_db()
    world = seed_world(db)
    practical = Practical(subject=world["subject"], practical_number=2, title="File Submit", created_by=world["faculty"].id, submission_days=7)
    db.add(practical); db.commit()
    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(select(Assignment).where(Assignment.student_id == world["student"].id, Assignment.practical_id == practical.id))

    # GitHub blob URL with .java extension
    blob_url = "https://github.com/student123/java-labs/blob/main/Practical1/Solution.java"
    sub = save_submission(db, assignment.id, blob_url, world["student"].user_id)
    assert sub.github_url == blob_url

    # Updating to a raw GitHub URL with .py extension
    raw_url = "https://raw.githubusercontent.com/student123/python-labs/main/lab1.py"
    sub2 = save_submission(db, assignment.id, raw_url, world["student"].user_id)
    assert sub2.github_url == raw_url


def test_commit_hash_kwarg_is_silently_ignored():
    """Passing commit_hash= should not raise; it's accepted but dropped."""
    db = setup_db()
    world = seed_world(db)
    practical = Practical(subject=world["subject"], practical_number=3, title="Commit Test", created_by=world["faculty"].id, submission_days=7)
    db.add(practical); db.commit()
    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(select(Assignment).where(Assignment.student_id == world["student"].id, Assignment.practical_id == practical.id))
    sub = save_submission(
        db, assignment.id, "https://github.com/example/repo",
        world["student"].user_id, commit_hash="abc1234",
    )
    assert sub is not None


def test_invalid_repository_url_is_rejected():
    db = setup_db()
    with pytest.raises(ValueError, match="valid GitHub URL"):
        save_submission(db, 999, "https://example.com/not-github", 1)


def test_partial_github_url_is_rejected():
    """A URL that looks like GitHub but isn't a valid repo or file path is rejected."""
    db = setup_db()
    with pytest.raises(ValueError, match="valid GitHub URL"):
        save_submission(db, 999, "https://github.com/", 1)


def test_invalid_grade_is_rejected():
    db = setup_db()
    with pytest.raises(ValueError, match="Grade must be one"):
        grade_submission(db, 999, 1, "A+", "Good", "Keep testing")


def test_assignment_uses_practical_submission_date():
    db = setup_db()
    world = seed_world(db)
    submission_date = date.today() + timedelta(days=10)
    practical = Practical(subject=world["subject"], practical_number=1, title="Build", created_by=world["faculty"].id, submission_date=submission_date)
    db.add(practical); db.commit()

    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(select(Assignment).where(Assignment.student_id == world["student"].id))
    assert assignment.deadline.date() == submission_date


def test_assign_faculty_subjects_and_scoping():
    db = setup_db()
    world = seed_world(db)
    assign_faculty_subjects(db, world["faculty"].id, [world["subject"].id], world["admin"].id)
    assert {subject.id for subject in subjects_for_faculty(db, world["faculty"].id)} == {world["subject"].id}
    assert subjects_for_faculty(db, world["other_student"].user_id) == []

    # replace the assignment set
    assign_faculty_subjects(db, world["faculty"].id, [world["other_subject"].id], world["admin"].id)
    assert {subject.id for subject in subjects_for_faculty(db, world["faculty"].id)} == {world["other_subject"].id}

    # idempotent
    assign_faculty_subjects(db, world["faculty"].id, [world["other_subject"].id], world["admin"].id)
    links = db.scalars(select(FacultySubject)).all()
    assert len(links) == 1


def test_faculty_only_sees_practicals_and_submissions_for_assigned_subjects():
    db = setup_db()
    world = seed_world(db)
    assign_faculty_subjects(db, world["faculty"].id, [world["subject"].id], world["admin"].id)
    my_practical = Practical(subject=world["subject"], practical_number=1, title="Mine", created_by=world["faculty"].id, submission_days=7)
    other_practical = Practical(subject=world["other_subject"], practical_number=1, title="Not mine", created_by=world["faculty"].id, submission_days=7)
    db.add_all([my_practical, other_practical]); db.commit()

    visible = faculty_practicals(db, world["faculty"].id)
    assert {p.title for p in visible} == {"Mine"}

    assign_practical(db, my_practical, world["faculty"].id)
    assignment = db.scalar(select(Assignment).where(Assignment.student_id == world["student"].id))
    save_submission(db, assignment.id, "https://github.com/example/repo", world["student"].user_id)
    queue = submissions_for_faculty(db, world["faculty"].id)
    assert {s.assignment.practical.title for s in queue} == {"Mine"}


def test_assign_practical_to_selected_students():
    db = setup_db()
    world = seed_world(db)
    practical = Practical(subject=world["subject"], practical_number=1, title="Build", created_by=world["faculty"].id, submission_days=7)
    db.add(practical); db.commit()
    created = assign_practical(db, practical, world["faculty"].id, student_ids=[world["student"].id])
    assert created == 1
    assignments = db.scalars(select(Assignment)).all()
    assert [a.student_id for a in assignments] == [world["student"].id]


def test_create_practical_stores_grade_and_increments_number():
    db = setup_db()
    world = seed_world(db)
    first = create_practical(db, world["subject"].id, "One", "d", "B", date.today(), world["faculty"].id)
    second = create_practical(db, world["subject"].id, "Two", "d", "A", date.today(), world["faculty"].id)
    assert (first.practical_number, second.practical_number) == (1, 2)
    assert first.grade == "B"
    assert second.grade == "A"


def test_invalid_grade_rejected_on_create():
    db = setup_db()
    world = seed_world(db)
    with pytest.raises(ValueError, match="Grade must be one"):
        create_practical(db, world["subject"].id, "One", "d", "A+", date.today(), world["faculty"].id)


def test_update_practical_changes_grade():
    db = setup_db()
    world = seed_world(db)
    practical = create_practical(db, world["subject"].id, "One", "d", "B", date.today(), world["faculty"].id)
    update_practical(db, practical.id, world["faculty"].id, grade="C", title="Updated")
    db.refresh(practical)
    assert practical.grade == "C"
    assert practical.title == "Updated"


def test_delete_practical_blocked_with_submissions():
    db = setup_db()
    world = seed_world(db)
    practical = create_practical(db, world["subject"].id, "Build", "d", "A", date.today(), world["faculty"].id)
    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(select(Assignment).where(Assignment.student_id == world["student"].id))
    save_submission(db, assignment.id, "https://github.com/example/repo", world["student"].user_id)
    with pytest.raises(ValueError, match="submissions"):
        delete_practical(db, practical.id, world["faculty"].id)


def test_delete_department_blocked_with_subjects():
    db = setup_db()
    world = seed_world(db)
    with pytest.raises(ValueError, match="subject"):
        delete_department(db, world["department"].id, world["admin"].id)


def test_delete_subject_blocked_with_practicals():
    db = setup_db()
    world = seed_world(db)
    create_practical(db, world["subject"].id, "Build", "d", "A", date.today(), world["faculty"].id)
    with pytest.raises(ValueError, match="practicals"):
        delete_subject(db, world["subject"].id, world["admin"].id)


def test_delete_subject_blocked_when_assigned_to_faculty():
    db = setup_db()
    world = seed_world(db)
    assign_faculty_subjects(db, world["faculty"].id, [world["subject"].id], world["admin"].id)
    with pytest.raises(ValueError, match="assigned to faculty"):
        delete_subject(db, world["subject"].id, world["admin"].id)


def test_delete_user_blocked_for_student_profile_and_self():
    db = setup_db()
    world = seed_world(db)
    with pytest.raises(ValueError, match="student profile"):
        delete_user(db, world["student"].user_id, world["admin"].id)
    with pytest.raises(ValueError, match="own account"):
        delete_user(db, world["admin"].id, world["admin"].id)


def test_validate_bulk_user_import_marks_missing_and_duplicate_rows():
    from models.schema import Program
    from services.core_services import create_program
    db = setup_db()
    world = seed_world(db)
    create_program(db, "MCA", "Master of Computer Applications", total_semesters=4, department_id=world["department"].id)

    rows = pd.DataFrame(
        [
            {"Enrollment No.": "250160450001", "Student Name": "Alice 12-digit", "Email": "250160450001.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "210160450", "Student Name": "Dave 9-digit", "Email": "210160450.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "", "Student Name": "Bob", "Email": "250160450002.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "250160450001", "Student Name": "Alice 2", "Email": "250160450001.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "12345", "Student Name": "Short", "Email": "12345.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "1234567890", "Student Name": "TenDigits", "Email": "1234567890.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "250160450003", "Student Name": "Charlie", "Email": "charlie@gmail.com", "Programme": "MCA", "Semester": 3},
        ]
    )

    preview = validate_bulk_user_import(rows, "student", db)

    assert preview[0]["ready"] is True
    assert preview[1]["ready"] is True
    assert preview[2]["ready"] is False
    assert "required" in preview[2]["reason"].lower()
    assert preview[3]["duplicate"] is True
    assert preview[4]["ready"] is False
    assert "9 or 12 digits" in preview[4]["reason"]
    assert preview[5]["ready"] is False
    assert "9 or 12 digits" in preview[5]["reason"]
    assert preview[6]["ready"] is False
    assert "gujaratvidyapith.org" in preview[6]["reason"]


def test_build_practical_import_template_returns_bytes():
    template = build_practical_import_template()
    assert len(template) > 0


def test_validate_practical_import_scopes_to_assigned_subjects():
    db = setup_db()
    world = seed_world(db)
    assign_faculty_subjects(db, world["faculty"].id, [world["subject"].id], world["admin"].id)
    rows = pd.DataFrame(
        [
            {"Subject Code": "CS1", "Practical Title": "Lab 1", "Description": "d", "Learning Outcome": "o", "Difficulty": "Medium", "Submission Date": ""},
            {"Subject Code": "CS2", "Practical Title": "Other", "Description": "d", "Learning Outcome": "o", "Difficulty": "Medium", "Submission Date": ""},
            {"Subject Code": "CS1", "Practical Title": "", "Description": "d", "Learning Outcome": "o", "Difficulty": "Medium", "Submission Date": ""},
        ]
    )
    preview = validate_practical_import(rows, db, world["faculty"].id)
    assert preview[0]["ready"] is True
    assert preview[1]["ready"] is False
    assert "not assigned" in preview[1]["error_message"]
    assert preview[2]["ready"] is False


def test_import_practicals_from_dataframe():
    db = setup_db()
    world = seed_world(db)
    assign_faculty_subjects(db, world["faculty"].id, [world["subject"].id], world["admin"].id)
    rows = pd.DataFrame(
        [
            {"Subject Code": "CS1", "Practical Title": "Lab 1", "Description": "d", "Learning Outcome": "o", "Difficulty": "Medium", "Submission Date": ""},
            {"Subject Code": "CS1", "Practical Title": "Lab 2", "Description": "d", "Learning Outcome": "o", "Difficulty": "Hard", "Submission Date": ""},
            {"Subject Code": "CS2", "Practical Title": "Other", "Description": "d", "Learning Outcome": "o", "Difficulty": "Easy", "Submission Date": ""},
        ]
    )
    summary = import_practicals_from_dataframe(rows, db, world["faculty"].id, world["faculty"].id)
    assert summary["imported"] == 2  # CS2 is not assigned so gets skipped
    assert summary["skipped"] == 1
    practicals = db.scalars(select(Practical)).all()
    titles = {p.title for p in practicals}
    assert titles == {"Lab 1", "Lab 2"}
    numbers = {p.practical_number for p in practicals}
    assert numbers == {1, 2}


def test_program_department_subject_student_linkages():
    from models.schema import Program
    from services.core_services import create_program, update_program, bulk_assign_subjects_to_program

    db = setup_db()
    world = seed_world(db)

    # 1. Create Program linked to Department
    prog = create_program(db, "MCA", "Master of Computer Applications", duration_months=24, total_semesters=4, department_id=world["department"].id)
    assert prog.department_id == world["department"].id
    assert prog.department.code == "CS"

    # 2. Update Program
    prog_updated = update_program(db, prog.id, world["admin"].id, name="MCA 2-Year", total_semesters=4)
    assert prog_updated.name == "MCA 2-Year"

    # 3. Bulk assign existing subjects to Program and Semester
    count = bulk_assign_subjects_to_program(db, [world["subject"].id, world["other_subject"].id], prog.id, semester=3)
    assert count == 2
    assert world["subject"].program_id == prog.id
    assert world["subject"].semester == 3
    assert world["other_subject"].program_id == prog.id

    # 4. Link student to program
    world["student"].program_id = prog.id
    world["student"].semester = 3
    db.commit()
    assert world["student"].program_ref.code == "MCA"

    # 5. Assign practical to specific student
    practical = Practical(subject=world["subject"], practical_number=1, title="Lab P1", created_by=world["faculty"].id, submission_days=7)
    db.add(practical); db.commit()

    # Assign only to world["student"]
    assigned_count = assign_practical(db, practical, world["faculty"].id, student_ids=[world["student"].id])
    assert assigned_count == 1
    assignments = db.scalars(select(Assignment).where(Assignment.practical_id == practical.id)).all()
    assert len(assignments) == 1
    assert assignments[0].student_id == world["student"].id


def test_student_bulk_import_simplified_format():
    from models.schema import Program, Student, User
    from services.core_services import create_program, import_bulk_users_from_dataframe

    db = setup_db()
    world = seed_world(db)
    prog = create_program(db, "MCA", "Master of Computer Applications", department_id=world["department"].id)

    rows = pd.DataFrame(
        [
            {"Enrollment No.": "250160450101", "Student Name": "Rohan Sharma", "Email": "250160450101.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
            {"Enrollment No.": "250160450102", "Student Name": "Pooja Patel", "Email": "250160450102.gvp@gujaratvidyapith.org", "Programme": "MCA", "Semester": 3},
        ]
    )

    summary = import_bulk_users_from_dataframe(rows, "student", db, actor_id=world["admin"].id)
    assert summary["imported"] == 2
    assert summary["failed"] == 0

    student1 = db.scalar(select(Student).where(Student.enrollment_no == "250160450101"))
    assert student1 is not None
    assert student1.program_id == prog.id
    assert student1.user.full_name == "Rohan Sharma"
    assert student1.user.email == "250160450101.gvp@gujaratvidyapith.org"
    assert student1.program_id == prog.id
    assert student1.program == "MCA"
    assert student1.semester == 3


def test_late_submission_allowed_after_deadline():
    """A first-time submission after the deadline is accepted and flagged is_late=True."""
    db = setup_db()
    world = seed_world(db)
    # Create a practical whose deadline is already in the past
    past_deadline = datetime.utcnow() - timedelta(days=2)
    practical = Practical(
        subject=world["subject"],
        practical_number=10,
        title="Late Test",
        created_by=world["faculty"].id,
        submission_days=7,
    )
    db.add(practical); db.commit()
    assign_practical(db, practical, world["faculty"].id)

    # Force the assignment deadline to the past
    assignment = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["student"].id,
            Assignment.practical_id == practical.id,
        )
    )
    assignment.deadline = past_deadline
    db.commit()

    # Submission should succeed — no exception raised
    sub = save_submission(
        db, assignment.id,
        "https://github.com/example/late-repo",
        world["student"].user_id,
    )
    assert sub.is_late is True
    db.refresh(assignment)
    assert assignment.status == "Late"


def test_late_resubmission_updates_url():
    """Updating a submission after the deadline keeps is_late=True and updates the URL."""
    db = setup_db()
    world = seed_world(db)
    practical = Practical(
        subject=world["subject"],
        practical_number=11,
        title="Resubmit Late Test",
        created_by=world["faculty"].id,
        submission_days=7,
    )
    db.add(practical); db.commit()
    assign_practical(db, practical, world["faculty"].id)

    assignment = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["student"].id,
            Assignment.practical_id == practical.id,
        )
    )

    # First submit — on time
    save_submission(
        db, assignment.id,
        "https://github.com/example/on-time",
        world["student"].user_id,
    )

    # Move deadline to the past to simulate it passing
    assignment.deadline = datetime.utcnow() - timedelta(days=1)
    db.commit()

    # Update submission after deadline — should succeed and mark late
    sub = save_submission(
        db, assignment.id,
        "https://github.com/example/updated-late",
        world["student"].user_id,
    )
    assert sub.github_url == "https://github.com/example/updated-late"
    assert sub.is_late is True
    db.refresh(assignment)
    assert assignment.status == "Late"


def test_create_practical_requires_submission_date():
    db = setup_db()
    world = seed_world(db)
    with pytest.raises(ValueError, match="due date is required"):
        create_practical(
            db,
            world["subject"].id,
            "No Due Date",
            "desc",
            "A",
            None,
            world["faculty"].id,
        )


def test_update_practical_updates_due_date_and_all_fields():
    db = setup_db()
    world = seed_world(db)
    initial_date = date.today() + timedelta(days=5)
    new_date = date.today() + timedelta(days=15)
    assigned_dt = date.today()
    practical = create_practical(
        db,
        world["subject"].id,
        "Initial Title",
        "Initial Desc",
        "A",
        initial_date,
        world["faculty"].id,
        learning_outcome="Initial Outcome",
        difficulty="Easy",
    )

    updated = update_practical(
        db,
        practical.id,
        world["faculty"].id,
        practical_number=3,
        title="Updated Title",
        description="Updated Desc",
        learning_outcome="Updated Outcome",
        difficulty="Hard",
        max_marks=50,
        submission_date=new_date,
        submission_days=21,
        unit_name="Unit-2",
        practical_code="U2-P3",
        assigned_date=assigned_dt,
    )
    assert updated.practical_number == 3
    assert updated.title == "Updated Title"
    assert updated.description == "Updated Desc"
    assert updated.learning_outcome == "Updated Outcome"
    assert updated.difficulty == "Hard"
    assert updated.max_marks == 50
    assert updated.submission_date == new_date
    assert updated.submission_days == 21
    assert updated.unit_name == "Unit-2"
    assert updated.practical_code == "U2-P3"
    assert updated.assigned_date == assigned_dt


def test_update_practical_syncs_assignment_deadlines_and_preserves_evaluated():
    db = setup_db()
    world = seed_world(db)
    past_date = date.today() - timedelta(days=3)
    future_date = date.today() + timedelta(days=10)

    practical = create_practical(
        db, world["subject"].id, "Sync Test", "desc", "A", past_date, world["faculty"].id
    )
    assign_practical(db, practical, world["faculty"].id)

    a1 = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["student"].id,
            Assignment.practical_id == practical.id,
        )
    )
    a2 = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["other_student"].id,
            Assignment.practical_id == practical.id,
        )
    )

    # Student 1 submits after past_date -> marked Late (ungraded)
    sub1 = save_submission(db, a1.id, "https://github.com/example/s1", world["student"].user_id)
    assert sub1.is_late is True
    assert a1.status == "Late"

    # Student 2 submits and gets graded -> Evaluated
    sub2 = save_submission(db, a2.id, "https://github.com/example/s2", world["other_student"].user_id)
    grade_submission(db, sub2.id, world["faculty"].id, "B", "Good", "")
    db.refresh(a2)
    assert a2.status == "Evaluated"

    # Faculty extends due date into the future
    update_practical(db, practical.id, world["faculty"].id, submission_date=future_date)
    db.refresh(a1)
    db.refresh(sub1)
    db.refresh(a2)
    db.refresh(sub2)

    assert a1.deadline.date() == future_date
    assert sub1.is_late is False
    assert a1.status == "Submitted"
    assert a2.deadline.date() == future_date
    assert a2.status == "Evaluated"


def test_update_practical_rejects_invalid_inputs():
    db = setup_db()
    world = seed_world(db)
    p1 = create_practical(db, world["subject"].id, "P1", "d", "A", date.today(), world["faculty"].id)
    p2 = create_practical(db, world["subject"].id, "P2", "d", "A", date.today(), world["faculty"].id)

    with pytest.raises(ValueError, match="title is required"):
        update_practical(db, p1.id, world["faculty"].id, title="   ")
    with pytest.raises(ValueError, match="due date is required"):
        update_practical(db, p1.id, world["faculty"].id, submission_date=None)
    with pytest.raises(ValueError, match="already exists"):
        update_practical(db, p2.id, world["faculty"].id, practical_number=p1.practical_number)


def test_delete_submission_ungraded_resets_assignment_status():
    db = setup_db()
    world = seed_world(db)
    practical = create_practical(
        db, world["subject"].id, "Delete Sub", "d", "A", date.today() + timedelta(days=5), world["faculty"].id
    )
    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["student"].id,
            Assignment.practical_id == practical.id,
        )
    )
    sub = save_submission(db, assignment.id, "https://github.com/example/repo", world["student"].user_id)
    sub_id = sub.id
    assert assignment.status == "Submitted"

    delete_submission(db, assignment.id, world["student"].user_id)
    db.refresh(assignment)
    assert assignment.submission is None
    assert assignment.status == "Assigned"
    assert db.get(Submission, sub_id) is None

    # Student can submit again after deleting
    resub = save_submission(db, assignment.id, "https://github.com/example/repo2", world["student"].user_id)
    assert resub.github_url == "https://github.com/example/repo2"
    db.refresh(assignment)
    assert assignment.status == "Submitted"


def test_delete_and_edit_submission_blocked_when_graded():
    db = setup_db()
    world = seed_world(db)
    practical = create_practical(
        db, world["subject"].id, "Graded Sub", "d", "A", date.today() + timedelta(days=5), world["faculty"].id
    )
    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["student"].id,
            Assignment.practical_id == practical.id,
        )
    )
    sub = save_submission(db, assignment.id, "https://github.com/example/repo", world["student"].user_id)
    grade_submission(db, sub.id, world["faculty"].id, "A", "Great", "None")

    with pytest.raises(ValueError, match="already been graded"):
        delete_submission(db, assignment.id, world["student"].user_id)
    with pytest.raises(ValueError, match="already been graded"):
        save_submission(db, assignment.id, "https://github.com/example/new-repo", world["student"].user_id)


def test_delete_submission_blocked_for_other_student():
    db = setup_db()
    world = seed_world(db)
    practical = create_practical(
        db, world["subject"].id, "Auth Sub", "d", "A", date.today() + timedelta(days=5), world["faculty"].id
    )
    assign_practical(db, practical, world["faculty"].id)
    assignment = db.scalar(
        select(Assignment).where(
            Assignment.student_id == world["student"].id,
            Assignment.practical_id == practical.id,
        )
    )
    save_submission(db, assignment.id, "https://github.com/example/repo", world["student"].user_id)

    with pytest.raises(ValueError, match="only delete your own submission"):
        delete_submission(db, assignment.id, world["other_student"].user_id)


def test_deactivated_student_hidden_and_blocked():
    from models.schema import Program
    from services.auth_service import authenticate, create_password_reset, verify_password_reset
    from services.core_services import create_program, dashboard_counts, get_student_subject_progress
    from services.oauth_service import register_google_student
    from services.registration_service import register_student
    from ui.reports import marks_dataframe

    db = setup_db()
    world = seed_world(db)
    prog = create_program(db, "MCA", "Master of Computer Applications", department_id=world["department"].id)
    assign_faculty_subjects(db, world["faculty"].id, [world["subject"].id], world["admin"].id)

    # Create a GVP-format active student via self-registration
    stu_user, err = register_student(
        db,
        email="250160450888.gvp@gujaratvidyapith.org",
        password="password123",
        confirm_password="password123",
        full_name="Active Stu",
        program_id=prog.id,
        semester=1,
    )
    assert err is None
    stu = stu_user.student

    p = create_practical(db, world["subject"].id, "P1", "d", "A", date.today() + timedelta(days=5), world["faculty"].id)
    assert assign_practical(db, p, world["faculty"].id) == 3

    a_stu = db.scalar(select(Assignment).where(Assignment.practical_id == p.id, Assignment.student_id == stu.id))
    a_other = db.scalar(select(Assignment).where(Assignment.practical_id == p.id, Assignment.student_id == world["student"].id))
    save_submission(db, a_stu.id, "https://github.com/example/stu", stu_user.id)
    save_submission(db, a_other.id, "https://github.com/example/other", world["student"].user_id)
    _, reset_tok = create_password_reset(db, stu_user)
    db.commit()

    # Deactivate student
    set_user_active_status(db, stu_user.id, False, world["admin"].id)

    # Blocked from auth, reset, self-reg, google onboarding
    assert authenticate(db, stu_user.username, "password123") is None
    assert verify_password_reset(db, reset_tok) is None
    _, reg_err = register_student(db, "250160450888.gvp@gujaratvidyapith.org", "password123", "password123", "Active Stu", prog.id, 1)
    assert "deactivated" in reg_err.lower()
    _, g_err = register_google_student(db, {"email": "250160450888.gvp@gujaratvidyapith.org", "name": "Active Stu"}, prog.id, 1)
    assert "deactivated" in g_err.lower()

    # Hidden from faculty queue, progress, dashboard counts, reports, and new assignments
    assert stu.id not in {s.assignment.student_id for s in submissions_for_faculty(db, world["faculty"].id)}
    assert stu.id not in {r["student_id"] for r in get_student_subject_progress(db, world["subject"].id)}
    assert dashboard_counts(db)["students"] == 2
    assert "250160450888" not in set(marks_dataframe(db)["Enrollment"])

    p2 = create_practical(db, world["subject"].id, "P2", "d", "A", date.today() + timedelta(days=6), world["faculty"].id)
    assert assign_practical(db, p2, world["faculty"].id) == 2

    # Reactivate restores visibility
    set_user_active_status(db, stu_user.id, True, world["admin"].id)
    assert stu.id in {r["student_id"] for r in get_student_subject_progress(db, world["subject"].id)}
    assert dashboard_counts(db)["students"] == 3


def test_bulk_toggle_and_semester_promotion():
    from services.core_services import (
        bulk_set_students_active_status,
        create_program,
        promote_students_semester,
    )

    db = setup_db()
    world = seed_world(db)
    prog = create_program(db, "MCA", "Master of Computer Applications", total_semesters=4, department_id=world["department"].id)
    world["student"].program_id = prog.id
    world["student"].program = "MCA"
    world["other_student"].program_id = prog.id
    world["other_student"].program = "MCA"
    db.commit()

    # Bulk deactivate and re-activate
    assert bulk_set_students_active_status(db, [world["student"].user_id, world["other_student"].user_id], False, world["admin"].id) == 2
    db.refresh(world["student"].user)
    db.refresh(world["other_student"].user)
    assert world["student"].user.is_active is False and world["other_student"].user.is_active is False

    assert bulk_set_students_active_status(db, [world["student"].user_id, world["other_student"].user_id], True, world["admin"].id) == 2
    db.refresh(world["student"].user)
    db.refresh(world["other_student"].user)
    assert world["student"].user.is_active is True and world["other_student"].user.is_active is True

    # Promote only student from Sem 1 -> Sem 2
    res1 = promote_students_semester(db, prog.id, 1, world["admin"].id, student_ids=[world["student"].id])
    assert res1 == {"promoted": 1, "graduated_deactivated": 0, "to_semester": 2}
    db.refresh(world["student"])
    db.refresh(world["other_student"])
    assert world["student"].semester == 2
    assert world["other_student"].semester == 1

    # Final semester graduation deactivates
    world["student"].semester = prog.total_semesters
    db.commit()
    res_grad = promote_students_semester(db, prog.id, prog.total_semesters, world["admin"].id, student_ids=[world["student"].id])
    assert res_grad == {"promoted": 0, "graduated_deactivated": 1, "to_semester": 4}
    db.refresh(world["student"].user)
    assert world["student"].user.is_active is False


def test_github_url_reachability_and_duplicate_detection():
    from unittest.mock import patch
    import requests as req_lib
    from services.core_services import duplicate_submissions_map, normalize_github_url

    db = setup_db()
    world = seed_world(db)
    p = create_practical(db, world["subject"].id, "Integrity", "d", "A", date.today() + timedelta(days=5), world["faculty"].id)
    p2 = create_practical(db, world["subject"].id, "Other", "d", "A", date.today() + timedelta(days=5), world["faculty"].id)
    assign_practical(db, p, world["faculty"].id)
    assign_practical(db, p2, world["faculty"].id)

    a1 = db.scalar(select(Assignment).where(Assignment.practical_id == p.id, Assignment.student_id == world["student"].id))
    a2 = db.scalar(select(Assignment).where(Assignment.practical_id == p.id, Assignment.student_id == world["other_student"].id))
    a1_p2 = db.scalar(select(Assignment).where(Assignment.practical_id == p2.id, Assignment.student_id == world["student"].id))

    assert normalize_github_url("https://github.com/User/Repo/") == normalize_github_url("https://github.com/user/repo")

    class FakeResp:
        def __init__(self, status_code, url="https://github.com/user/repo"):
            self.status_code = status_code
            self.url = url
        def close(self):
            pass

    with patch("requests.head", return_value=FakeResp(404)):
        with pytest.raises(ValueError, match="HTTP 404"):
            save_submission(db, a1.id, "https://github.com/user/missing", world["student"].user_id, verify_reachable=True)

    with patch("requests.head", return_value=FakeResp(403)):
        with pytest.raises(ValueError, match="private"):
            save_submission(db, a1.id, "https://github.com/user/private", world["student"].user_id, verify_reachable=True)

    with patch("requests.head", side_effect=req_lib.Timeout("timeout")):
        sub1 = save_submission(db, a1.id, "https://github.com/User/Shared/", world["student"].user_id, verify_reachable=True)
    assert getattr(sub1, "_reachability_warning", None) is not None

    with patch("requests.head", return_value=FakeResp(200)):
        sub2 = save_submission(db, a2.id, "https://github.com/user/shared", world["other_student"].user_id, verify_reachable=True)
    assert getattr(sub2, "_reachability_warning", None) is None

    sub_other = save_submission(db, a1_p2.id, "https://github.com/user/shared", world["student"].user_id)

    dup_map = duplicate_submissions_map(db, [p.id, p2.id])
    assert sub1.id in dup_map and sub2.id in dup_map
    assert sub_other.id not in dup_map
    assert dup_map[sub1.id][0]["enrollment_no"] == world["other_student"].enrollment_no


def test_unlock_user_account_resets_lockout_and_audits():
    from models.schema import AuditLog
    from services.auth_service import authenticate, hash_password
    from services.core_services import unlock_user_account

    db = setup_db()
    world = seed_world(db)
    stu_user = world["student"].user
    stu_user.password_hash = hash_password("Secret@123")
    stu_user.account_locked = True
    stu_user.failed_attempts = 5
    db.commit()

    # Locked account cannot authenticate even with right password
    assert authenticate(db, stu_user.username, "Secret@123") is None

    # Admin unlocks account -> clears lockout, resets failed_attempts, creates UNLOCK_ACCOUNT audit entry
    unlocked = unlock_user_account(db, stu_user.id, world["admin"].id)
    assert unlocked.account_locked is False
    assert unlocked.failed_attempts == 0

    audit_entry = db.scalar(
        select(AuditLog).where(AuditLog.action == "UNLOCK_ACCOUNT", AuditLog.entity == "User", AuditLog.entity_id == stu_user.id)
    )
    assert audit_entry is not None
    assert audit_entry.actor_id == world["admin"].id

    # Subsequent authentication succeeds
    authed = authenticate(db, stu_user.username, "Secret@123")
    assert authed is not None and authed.id == stu_user.id

    with pytest.raises(ValueError, match="User not found"):
        unlock_user_account(db, 999999, world["admin"].id)


def test_profile_password_signature_and_external_examiner_scoping(tmp_path, monkeypatch):
    from models.schema import AuditLog
    from services.core_services import (
        change_user_password,
        external_examiner_subjects,
        submissions_for_examiner,
        update_user_signature,
    )

    monkeypatch.chdir(tmp_path)
    db = setup_db()
    world = seed_world(db)

    stu_user = world["student"].user
    stu_user.password_hash = hash_password("oldpass12")
    db.commit()

    # Invalid current password / short password / mismatch rejected
    with pytest.raises(ValueError, match="Current password"):
        change_user_password(db, stu_user.id, "wrong", "newpass12", "newpass12")
    with pytest.raises(ValueError, match="at least 6"):
        change_user_password(db, stu_user.id, "oldpass12", "123", "123")
    with pytest.raises(ValueError, match="do not match"):
        change_user_password(db, stu_user.id, "oldpass12", "newpass12", "different")

    # Valid change updates hash and audits
    change_user_password(db, stu_user.id, "oldpass12", "newpass12", "newpass12")
    db.refresh(stu_user)
    assert verify_password("newpass12", stu_user.password_hash)
    assert db.scalar(select(AuditLog).where(AuditLog.actor_id == stu_user.id, AuditLog.action == "CHANGE_PASSWORD")) is not None

    # Profile digital signature upload & removal
    ext_role = ensure_role(db, "External Examiner")
    ext_user = User(username="ext_user", full_name="Examiner", email="ext@x.org", password_hash=hash_password("extpass12"), role=ext_role)
    db.add(ext_user)
    db.commit()

    with pytest.raises(ValueError, match="PNG"):
        update_user_signature(db, ext_user.id, b"not-an-image", "sig.txt")

    saved_path = update_user_signature(db, ext_user.id, b"\x89PNG\r\n\x1a\n", "sig.png")
    db.refresh(ext_user)
    assert saved_path and ext_user.signature_image_path == saved_path
    update_user_signature(db, ext_user.id, remove=True)
    db.refresh(ext_user)
    assert ext_user.signature_image_path is None

    # External Examiner scoping & read-only submissions query
    p1 = create_practical(db, world["subject"].id, "Viva P1", "d", "A", date.today() + timedelta(days=5), world["faculty"].id)
    p2 = create_practical(db, world["other_subject"].id, "Viva P2", "d", "A", date.today() + timedelta(days=5), world["faculty"].id)
    assign_practical(db, p1, world["faculty"].id)
    assign_practical(db, p2, world["faculty"].id)
    a1 = db.scalar(select(Assignment).where(Assignment.practical_id == p1.id, Assignment.student_id == world["student"].id))
    a2 = db.scalar(select(Assignment).where(Assignment.practical_id == p2.id, Assignment.student_id == world["student"].id))
    save_submission(db, a1.id, "https://github.com/u/p1", world["student"].user_id)
    save_submission(db, a2.id, "https://github.com/u/p2", world["student"].user_id)

    all_subjs, scoped_flag = external_examiner_subjects(db, ext_user.id)
    assert scoped_flag is False
    assert {s.id for s in all_subjs} == {world["subject"].id, world["other_subject"].id}
    assert len(submissions_for_examiner(db, {s.id for s in all_subjs})) == 2

    assign_faculty_subjects(db, ext_user.id, [world["subject"].id], world["admin"].id)
    scoped_subjs, scoped_flag2 = external_examiner_subjects(db, ext_user.id)
    assert scoped_flag2 is True
    assert [s.id for s in scoped_subjs] == [world["subject"].id]
    assert len(submissions_for_examiner(db, {s.id for s in scoped_subjs})) == 1


