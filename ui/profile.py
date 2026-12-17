import os
import streamlit as st
from services.core_services import change_user_password, subjects_for_faculty, update_user_signature

SIGNATURE_ROLES = {"Faculty", "External Examiner", "Coordinator", "Administrator"}


def profile_page(db, user) -> None:
    st.title("Profile & security")
    role_name = user.role.name if getattr(user, "role", None) else "User"
    can_manage_signature = role_name in SIGNATURE_ROLES
    st.caption(
        "View your account details, change your password"
        + (", and manage your digital signature." if can_manage_signature else ".")
    )

    with st.container(border=True):
        st.subheader("Account details")
        c1, c2 = st.columns(2)
        c1.text_input("Full name", value=user.full_name, disabled=True)
        c2.text_input("Username", value=user.username, disabled=True)
        c3, c4 = st.columns(2)
        c3.text_input("Email", value=user.email or "-", disabled=True)
        c4.text_input("Role", value=role_name, disabled=True)
        if getattr(user, "student", None):
            s1, s2 = st.columns(2)
            s1.text_input("Enrollment number", value=user.student.enrollment_no, disabled=True)
            s2.text_input(
                "Programme & semester",
                value=f"{user.student.program or '-'} · Semester {user.student.semester}",
                disabled=True,
            )
        if can_manage_signature:
            assigned = subjects_for_faculty(db, user.id)
            if assigned:
                st.caption("Assigned subjects: " + ", ".join(f"{s.code} ({s.name})" for s in assigned))

    with st.container(border=True):
        st.subheader("Change password")
        with st.form("change_password_form", clear_on_submit=True):
            current_pw = st.text_input("Current password", type="password")
            new_pw = st.text_input("New password (min 6 characters)", type="password")
            confirm_pw = st.text_input("Confirm new password", type="password")
            if st.form_submit_button("Update password", type="primary"):
                try:
                    change_user_password(db, user.id, current_pw, new_pw, confirm_pw)
                    st.success("Your password has been updated.")
                except ValueError as err:
                    st.error(str(err))

    if can_manage_signature:
        with st.container(border=True):
            st.subheader("Personal digital signature")
            st.caption(
                "Used as your default evaluator signature on student practical-list PDFs "
                "(unless overridden per subject in PDF Header Settings)."
            )
            current_sig = getattr(user, "signature_image_path", None)
            if current_sig and os.path.isfile(current_sig):
                st.image(current_sig, width=180, caption="Current profile signature")
                if st.button("🗑️ Remove signature", key="profile_remove_sig"):
                    try:
                        update_user_signature(db, user.id, remove=True)
                        st.success("Profile signature removed.")
                        st.rerun()
                    except ValueError as err:
                        st.error(str(err))

            uploaded_sig = st.file_uploader(
                "Upload signature image (PNG / JPG / WEBP)",
                type=["png", "jpg", "jpeg", "webp"],
                key="profile_sig_uploader",
            )
            if uploaded_sig is not None:
                st.image(uploaded_sig, width=180, caption="Preview")
                if st.button("💾 Save profile signature", type="primary", key="profile_save_sig"):
                    try:
                        update_user_signature(db, user.id, uploaded_sig.getvalue(), uploaded_sig.name)
                        st.success("Profile signature updated.")
                        st.rerun()
                    except ValueError as err:
                        st.error(str(err))
