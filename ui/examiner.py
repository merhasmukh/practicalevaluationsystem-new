import pandas as pd
import streamlit as st
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from core.rbac import has_permission
from models.schema import Assignment, Practical, Student, Subject, Submission, User
from services.core_services import (
    _github_url_type,
    duplicate_submissions_map,
    external_examiner_subjects,
    get_student_subject_progress,
    submissions_for_examiner,
)
from services.pdf_service import generate_practical_list_pdf


def examiner_page(db, user) -> None:
    st.title("External examiner viva workspace")
    if not (user and has_permission(db, user, "faculty.access")):
        st.error("You do not have permission to access the External Examiner workspace.")
        return

    subjects, is_assigned_scoped = external_examiner_subjects(db, user.id)
    if not subjects:
        st.info("No subjects are available yet. Contact the administrator.")
        return

    subject_labels = {subject.id: f"{subject.code} · {subject.name}" for subject in subjects}
    subj_ids = set(subject_labels.keys())
    scope_prefix = "Assigned subjects" if is_assigned_scoped else "Read-only access across all subjects"
    st.caption(f"{scope_prefix} ({len(subjects)}): {', '.join(subject_labels.values())}")

    prac_count = len(list(db.scalars(select(Practical.id).where(Practical.subject_id.in_(subj_ids)))))
    all_submissions = submissions_for_examiner(db, subj_ids)
    graded_count = sum(1 for item in all_submissions if item.evaluation is not None)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Subjects in scope", len(subjects))
    c2.metric("Practicals", prac_count)
    c3.metric("Student submissions", len(all_submissions))
    c4.metric("Evaluated submissions", graded_count)

    tab_viva, tab_marks = st.tabs(["🎓 Viva & AI Questions", "📊 Marks & Progress"])
    with tab_viva:
        _examiner_viva_ui(db, subject_labels, all_submissions)
    with tab_marks:
        _examiner_marks_ui(db, subjects, subject_labels)


def _examiner_viva_ui(db, subject_labels: dict[int, str], submissions: list[Submission]) -> None:
    st.subheader("Inspect student submissions (Read-only)")
    subject_filter = st.selectbox(
        "Filter by subject",
        [None] + list(subject_labels),
        format_func=lambda v: "All subjects" if v is None else subject_labels[v],
        key="examiner_subj_filter",
    )
    filtered = [
        item
        for item in submissions
        if subject_filter is None or item.assignment.practical.subject_id == subject_filter
    ]
    if not filtered:
        st.info("No student submissions available for the selected filter.")
        return

    dup_map = duplicate_submissions_map(db, [item.assignment.practical_id for item in filtered])
    sub_choices = {
        item.id: (
            f"{item.assignment.practical.subject.code} · P{item.assignment.practical.practical_number} · "
            f"{item.assignment.student.enrollment_no}"
            + (f" [{item.evaluation.grade}]" if item.evaluation else "")
            + (" [⚠️ Duplicate URL]" if item.id in dup_map else "")
        )
        for item in filtered
    }
    selected_id = st.selectbox(
        "Select submission",
        list(sub_choices),
        format_func=lambda v: sub_choices[v],
        key="examiner_submission_select",
    )
    submission = db.get(Submission, selected_id)
    if not submission:
        st.info("Submission not found.")
        return

    prac = submission.assignment.practical
    stu = submission.assignment.student
    st.markdown("---")
    st.subheader(f"{prac.subject.code} · P{prac.practical_number}: {prac.title}")

    col_a, col_b, col_c = st.columns(3)
    col_a.write(f"**Student:** {stu.user.full_name} ({stu.enrollment_no})")
    col_b.write(
        f"**Submitted:** {submission.submitted_at.strftime('%d %b %Y, %I:%M %p') if submission.submitted_at else '-'}"
    )
    col_c.write(f"**Deadline:** {submission.assignment.deadline.strftime('%d %b %Y, %I:%M %p')}")

    if prac.description:
        st.info(f"**Practical Description:**\n\n{prac.description}")
    if getattr(prac, "learning_outcome", None):
        st.caption(f"**Learning outcome:** {prac.learning_outcome}")
    if submission.is_late:
        st.warning("⏰ **Late submission** — submitted after the due date.")

    dup_peers = dup_map.get(submission.id, [])
    if dup_peers:
        peer_text = ", ".join(f"**{p['enrollment_no']}** ({p['full_name']})" for p in dup_peers)
        st.warning(
            f"⚠️ **Duplicate GitHub URL Detected:** Also submitted for this practical by: {peer_text}."
        )

    btn_label = "📄 Open submitted file" if _github_url_type(submission.github_url) == "file" else "📂 Open GitHub repository"
    st.link_button(btn_label, submission.github_url)

    ai_key_questions = f"examiner_ai_questions_{submission.id}"
    ai_key_summary = f"examiner_ai_summary_{submission.id}"
    if st.button("🤖 Generate AI Viva Questions", key=f"examiner_ai_btn_{submission.id}", type="primary"):
        with st.spinner("Fetching code and generating viva questions with Sarvam AI..."):
            try:
                from services.ai_service import analyze_code_with_sarvam, fetch_github_code

                code_content = fetch_github_code(submission.github_url, branch=submission.branch or "main")
                ai_result = analyze_code_with_sarvam(
                    practical_title=prac.title,
                    practical_desc=prac.description or "No description provided.",
                    code_content=code_content,
                )
                st.session_state[ai_key_questions] = ai_result.get("viva_questions", [])
                st.session_state[ai_key_summary] = ai_result.get("remarks", "")
                st.rerun()
            except Exception as err:
                st.error(str(err))

    viva_questions = st.session_state.get(ai_key_questions, [])
    ai_summary = st.session_state.get(ai_key_summary, "")
    if viva_questions or ai_summary:
        with st.container(border=True):
            st.markdown("#### 🎓 Suggested Viva Questions")
            if ai_summary:
                st.caption(f"AI code summary: {ai_summary}")
            for idx, q in enumerate(viva_questions, 1):
                st.markdown(f"**Q{idx}:** {q}")

    with st.container(border=True):
        st.markdown("#### Evaluation & marks summary (Read-only)")
        ev = submission.evaluation
        if ev:
            ec1, ec2, ec3 = st.columns(3)
            ec1.metric("Grade", ev.grade)
            ec2.metric("Marks", f"{ev.total_marks}" if ev.total_marks is not None else "-")
            evaluator_name = ev.evaluator.full_name if ev.evaluator else "-"
            ec3.write(f"**Evaluator:** {evaluator_name}")
            st.write(f"**Remarks:** {ev.remarks or '-'}")
            st.write(f"**Suggestions:** {ev.suggestions or '-'}")
        else:
            st.info("Not graded by faculty yet.")


def _examiner_marks_ui(db, subjects: list[Subject], subject_labels: dict[int, str]) -> None:
    st.subheader("Student marks & completion overview (Read-only)")
    selected_subj_id = st.selectbox(
        "Select subject",
        list(subject_labels),
        format_func=lambda v: subject_labels[v],
        key="examiner_marks_subj",
    )
    selected_subj = next((s for s in subjects if s.id == selected_subj_id), subjects[0])
    progress_rows = get_student_subject_progress(db, selected_subj.id)
    if not progress_rows:
        st.info(f"No active student assignments found for {selected_subj.code}.")
        return

    total_students = len(progress_rows)
    total_prac = progress_rows[0]["total"]
    fully_submitted = sum(1 for r in progress_rows if r["submitted"] == r["total"])
    fully_graded = sum(1 for r in progress_rows if r["graded"] == r["total"])

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Students", total_students)
    m2.metric("Total practicals", total_prac)
    m3.metric("Fully submitted", fully_submitted)
    m4.metric("Fully graded", fully_graded)

    summary_df = pd.DataFrame([
        {
            "Enrollment": r["enrollment_no"],
            "Student": r["full_name"],
            "Submitted": f"{r['submitted']}/{r['total']}",
            "Graded": f"{r['graded']}/{r['total']}",
            "Completion (%)": r["completion_pct"],
        }
        for r in progress_rows
    ])
    st.dataframe(summary_df, hide_index=True, width="stretch")

    st.markdown("---")
    st.markdown("#### Inspect student practical marks")
    stu_choices = {r["student_id"]: f"{r['enrollment_no']} · {r['full_name']}" for r in progress_rows}
    selected_sid = st.selectbox(
        "Select student",
        list(stu_choices),
        format_func=stu_choices.get,
        key="examiner_marks_student",
    )
    assignments = list(
        db.scalars(
            select(Assignment)
            .join(Assignment.practical)
            .join(Assignment.student)
            .join(Student.user)
            .options(
                joinedload(Assignment.practical),
                joinedload(Assignment.submission).joinedload(Submission.evaluation),
            )
            .where(
                Assignment.student_id == selected_sid,
                Practical.subject_id == selected_subj.id,
                User.is_active.is_(True),
            )
            .order_by(Practical.practical_number)
        )
    )
    if assignments:
        detail_df = pd.DataFrame([
            {
                "Practical": f"P{a.practical.practical_number} · {a.practical.title}",
                "Status": a.status,
                "Grade": a.submission.evaluation.grade if (a.submission and a.submission.evaluation) else "-",
                "Marks": a.submission.evaluation.total_marks if (a.submission and a.submission.evaluation) else "-",
                "Remarks": (a.submission.evaluation.remarks or "-") if (a.submission and a.submission.evaluation) else "-",
                "GitHub Link": a.submission.github_url if a.submission else "-",
            }
            for a in assignments
        ])
        st.dataframe(detail_df, hide_index=True, width="stretch")
        try:
            pdf_bytes = generate_practical_list_pdf(db, selected_subj.id, selected_sid)
            st.download_button(
                "📥 Download Student Practical List PDF",
                pdf_bytes,
                file_name=f"Practical_List_{selected_subj.code}_{stu_choices[selected_sid].split(' · ')[0]}.pdf",
                mime="application/pdf",
                key=f"examiner_pdf_{selected_subj.id}_{selected_sid}",
            )
        except Exception as err:
            st.caption(f"PDF unavailable: {err}")
