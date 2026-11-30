import unittest
from datetime import date
from io import BytesIO
import tempfile

from werkzeug.security import generate_password_hash

from app import create_app
from models import AcademicResult, Announcement, Assignment, AssignmentSubmission, Attendance, ConsentRecord, Course, Discussion, Enrollment, MaterialAccess, Notification, ParentProfile, ParentStudentRelationship, PasswordResetToken, Quiz, QuizResult, Report, ScreenTimeDevice, ScreenTimeLimit, ScreenTimeRecord, StudyGoal, StudySession, StudyTask, StudyMaterial, Subject, TeacherProfile, UsageRecord, User, db


class EduConnectTestCase(unittest.TestCase):
    def setUp(self):
        self.upload_dir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": self.upload_dir.name,
            "SECRET_KEY": "test-only-key",
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.drop_all()
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        self.upload_dir.cleanup()

    def register_student(self, email="student@example.test", student_id="S-100"):
        return self.client.post("/register", data={
            "name": "Taylor Student",
            "email": email,
            "student_id": student_id,
            "department": "Science",
            "semester": "2",
            "institution": "Demo College",
            "password": "StudentPass123",
            "confirm_password": "StudentPass123",
        }, follow_redirects=True)

    def add_user(self, email, role):
        with self.app.app_context():
            user = User(name=role.title(), email=email, role=role,
                        password_hash=generate_password_hash("AccountPass123"))
            db.session.add(user)
            db.session.commit()
            return user.id

    def test_registration_creates_student_and_dashboard(self):
        response = self.register_student()
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Taylor", response.data)
        with self.app.app_context():
            user = User.query.filter_by(email="student@example.test").one()
            self.assertEqual(user.role, "student")
            self.assertNotEqual(user.password_hash, "StudentPass123")

    def test_login_and_role_restrictions(self):
        self.add_user("teacher@example.test", "teacher")
        response = self.client.post("/login", data={
            "email": "teacher@example.test", "password": "AccountPass123"
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/planner").status_code, 403)
        self.assertEqual(self.client.get("/teacher").status_code, 200)

    def test_usage_record_is_saved_and_student_only(self):
        self.register_student()
        response = self.client.post("/usage", data={
            "platform": "YouTube", "minutes": "35", "category": "academic",
            "purpose": "Lecture review", "recorded_on": date.today().isoformat(),
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            record = UsageRecord.query.one()
            self.assertEqual(record.minutes, 35)
            self.assertEqual(record.category, "academic")
        self.client.post("/logout")
        self.add_user("teacher@example.test", "teacher")
        self.client.post("/login", data={"email": "teacher@example.test", "password": "AccountPass123"})
        self.assertEqual(self.client.get("/usage").status_code, 403)

    def test_task_data_is_owner_scoped(self):
        self.register_student()
        self.client.post("/planner", data={
            "title": "Read chapter", "subject": "Biology", "due_date": date.today().isoformat()
        })
        with self.app.app_context():
            task_id = StudyTask.query.one().id
        self.client.post("/logout")
        self.register_student("other@example.test", "S-200")
        response = self.client.post(f"/planner/{task_id}/toggle")
        self.assertEqual(response.status_code, 403)
        with self.app.app_context():
            self.assertFalse(db.session.get(StudyTask, task_id).completed)

    def test_pdf_upload_rejects_non_pdf_signature(self):
        self.register_student()
        response = self.client.post("/materials", data={
            "title": "Not really a PDF",
            "description": "Validation check",
            "file": (BytesIO(b"plain text"), "notes.pdf"),
        }, content_type="multipart/form-data", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"valid PDF", response.data)

    def test_reports_are_available_to_student(self):
        self.register_student()
        response = self.client.get("/reports")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Actual device screen time", response.data)
        self.assertIn(b"voluntary self-check-ins", response.data)

    def test_pdf_upload_and_authorized_download(self):
        self.register_student()
        response = self.client.post("/materials", data={
            "title": "Lecture notes",
            "description": "Week one",
            "file": (BytesIO(b"%PDF-1.4\nexample"), "lecture.pdf"),
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            material = StudyMaterial.query.one()
            material_id = material.id
        download = self.client.get(f"/materials/{material_id}/download")
        self.assertEqual(download.status_code, 200)
        self.assertTrue(download.data.startswith(b"%PDF-"))
        download.close()
        with self.app.app_context():
            self.assertEqual(StudyMaterial.query.one().access_count, 1)
            self.assertEqual(MaterialAccess.query.count(), 1)

    def test_study_minutes_are_saved_and_reported(self):
        self.register_student()
        self.client.post("/planner", data={
            "title": "Review chapter", "subject": "Biology", "due_date": date.today().isoformat()
        })
        with self.app.app_context():
            task_id = StudyTask.query.one().id
        self.client.post(f"/planner/{task_id}/toggle", data={"minutes": "42"})
        with self.app.app_context():
            session = StudySession.query.one()
            self.assertEqual(session.minutes, 42)
            self.assertTrue(db.session.get(StudyTask, task_id).completed)
        report = self.client.get("/reports")
        self.assertEqual(report.status_code, 200)
        self.assertIn(b"42", report.data)

    def test_teacher_can_publish_course_announcement(self):
        teacher_id = self.add_user("teacher@example.test", "teacher")
        with self.app.app_context():
            db.session.add(Course(name="Biology", code="BIO-201", teacher_id=teacher_id))
            db.session.commit()
            course_id = Course.query.one().id
        self.client.post("/login", data={"email": "teacher@example.test", "password": "AccountPass123"})
        response = self.client.post("/teacher", data={
            "course_id": str(course_id), "title": "Reading", "body": "Review chapter one."
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            self.assertEqual(Announcement.query.one().title, "Reading")

    def test_admin_can_create_course_and_assign_a_teacher(self):
        admin_id = self.add_user("admin@example.test", "admin")
        teacher_id = self.add_user("teacher@example.test", "teacher")
        self.client.post("/login", data={"email": "admin@example.test", "password": "AccountPass123"})
        self.assertEqual(self.client.get("/admin").status_code, 200)
        response = self.client.post("/admin", data={
            "action": "course", "name": "Research Methods", "code": "RES-110",
            "description": "Research foundations", "teacher_id": str(teacher_id),
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            course = Course.query.one()
            self.assertEqual(course.teacher_id, teacher_id)
            self.assertIsNotNone(db.session.get(User, admin_id))

    def test_discussion_reply_and_report_moderation(self):
        self.register_student()
        self.client.post("/discussions", data={
            "title": "Question", "subject": "Biology", "body": "How does this work?"
        })
        with self.app.app_context():
            discussion_id = Discussion.query.one().id
        self.client.post(f"/discussions/{discussion_id}", data={"body": "Here is a helpful answer."})
        self.client.post(f"/discussions/{discussion_id}/report", data={"reason": "Needs review"})
        with self.app.app_context():
            self.assertEqual(len(db.session.get(Discussion, discussion_id).replies), 1)
            report_id = Report.query.one().id
            self.assertEqual(db.session.get(Discussion, discussion_id).status, "reported")
        self.client.post("/logout")
        self.add_user("admin@example.test", "admin")
        self.client.post("/login", data={"email": "admin@example.test", "password": "AccountPass123"})
        self.client.post("/admin", data={"action": "moderate", "report_id": str(report_id), "decision": "keep"})
        with self.app.app_context():
            self.assertEqual(db.session.get(Report, report_id).status, "resolved")
            self.assertEqual(db.session.get(Discussion, discussion_id).status, "active")

    def test_teacher_registration_requires_verification(self):
        response = self.client.post("/register", data={
            "account_type": "teacher",
            "name": "New Teacher",
            "email": "new-teacher@example.test",
            "institution": "Demo College",
            "teacher_id": "T-101",
            "department": "Science",
            "subjects": "Biology",
            "password": "TeacherPass123",
            "confirm_password": "TeacherPass123",
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            user = User.query.filter_by(email="new-teacher@example.test").one()
            self.assertEqual(user.role, "teacher")
            profile = TeacherProfile.query.filter_by(user_id=user.id).one()
            self.assertFalse(profile.verified)
            self.assertEqual(profile.teacher_id, "T-101")
        login = self.client.post("/login", data={
            "email": "new-teacher@example.test", "password": "TeacherPass123"
        }, follow_redirects=True)
        self.assertIn(b"awaiting administrator verification", login.data)

    def test_pdf_report_is_generated_for_student(self):
        self.register_student()
        response = self.client.get("/reports/pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF"))

    def test_study_goal_and_focus_session_are_saved_for_student(self):
        self.register_student()
        goal = self.client.post("/planner", data={
            "action": "goal",
            "subject": "Biology",
            "target_minutes": "60",
            "goal_date": date.today().isoformat(),
        })
        self.assertEqual(goal.status_code, 302)
        focus = self.client.post("/focus/complete", data={
            "subject": "Biology",
            "minutes": "25",
        })
        self.assertEqual(focus.status_code, 302)
        with self.app.app_context():
            self.assertEqual(StudyGoal.query.one().target_minutes, 60)
            session = StudySession.query.one()
            self.assertEqual(session.minutes, 25)
            self.assertEqual(session.studied_on, date.today())

    def test_android_api_requires_consent_and_syncs_usage(self):
        self.register_student()
        login = self.client.post("/api/auth/login", json={
            "email": "student@example.test",
            "password": "StudentPass123",
        })
        self.assertEqual(login.status_code, 201)
        token = login.get_json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        denied = self.client.post("/api/screen-time/sync", headers=headers, json={
            "usage": [{"recorded_on": date.today().isoformat(), "package_name": "com.example.study",
                       "app_name": "Study App", "category": "educational", "minutes": 45}],
        })
        self.assertEqual(denied.status_code, 403)

        consent = self.client.post("/api/consent", headers=headers, json={
            "consent_type": "android_usage_tracking",
            "granted": True,
        })
        self.assertEqual(consent.status_code, 200)
        synced = self.client.post("/api/screen-time/sync", headers=headers, json={
            "device_id": "test-device-1",
            "device_name": "Test Android",
            "usage": [
                {"recorded_on": date.today().isoformat(), "package_name": "com.example.study",
                 "app_name": "Study App", "category": "educational", "minutes": 45},
                {"recorded_on": date.today().isoformat(), "package_name": "com.example.game",
                 "app_name": "Test Game", "category": "gaming", "minutes": 30},
            ],
        })
        self.assertEqual(synced.status_code, 200)
        status = self.client.get("/api/screen-time/status", headers=headers)
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.get_json()["today_total"], 75)
        self.assertEqual(status.get_json()["today_categories"]["gaming"], 30)
        report = self.client.get("/api/screen-time/report", headers=headers)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.get_json()["screen_time"]["top_apps"][0]["minutes"], 45)
        unauthorized = self.client.get("/api/screen-time/report?student_id=999", headers=headers)
        self.assertEqual(unauthorized.status_code, 403)
        dashboard = self.client.get("/dashboard")
        self.assertIn(b"Screen-time overview", dashboard.data)
        self.assertIn(b"75 min", dashboard.data)
        usage_page = self.client.get("/usage")
        self.assertIn(b"Tracking status", usage_page.data)
        with self.app.app_context():
            self.assertEqual(ConsentRecord.query.count(), 1)
            self.assertEqual(ScreenTimeRecord.query.count(), 2)
            self.assertEqual(ScreenTimeDevice.query.one().device_name, "Test Android")

    def test_teacher_screen_time_view_requires_assignment_and_student_consent(self):
        student_id = self.add_user("student@example.test", "student")
        with self.app.app_context():
            student = db.session.get(User, student_id)
            student.student_id = "S-100"
            teacher_id = self.add_user("teacher@example.test", "teacher")
            course = Course(name="Biology", code="BIO-201", teacher_id=teacher_id)
            db.session.add(course)
            db.session.flush()
            db.session.add(Enrollment(user_id=student_id, course_id=course.id))
            db.session.add(ConsentRecord(
                student_id=student_id,
                consent_type="teacher_usage_access",
                granted=True,
            ))
            db.session.add(ScreenTimeRecord(
                student_id=student_id,
                recorded_on=date.today(),
                package_name="com.example.reader",
                app_name="Reader",
                category="educational",
                minutes=30,
            ))
            db.session.commit()

        self.client.post("/login", data={
            "email": "teacher@example.test",
            "password": "AccountPass123",
        })
        report = self.client.get(f"/teacher/students/{student_id}/screen-time")
        self.assertEqual(report.status_code, 200)
        self.assertIn(b"Reader", report.data)
        self.assertEqual(self.client.get("/teacher/students/999/screen-time").status_code, 404)

    def test_parent_child_link_requires_student_approval(self):
        self.register_student()
        with self.app.app_context():
            student = User.query.filter_by(email="student@example.test").one()
            student_id = student.id
        self.client.post("/logout")
        registration = self.client.post("/register", data={
            "account_type": "parent",
            "name": "Parent User",
            "parent_id": "P-100",
            "email": "parent@example.test",
            "contact": "555-0100",
            "child_student_id": "S-100",
            "relationship_type": "Mother",
            "password": "ParentPass123",
            "confirm_password": "ParentPass123",
        })
        self.assertEqual(registration.status_code, 302)
        with self.app.app_context():
            relationship = ParentStudentRelationship.query.one()
            relationship_id = relationship.id
            parent = User.query.filter_by(email="parent@example.test").one()
            self.assertEqual(parent.role, "parent")
            profile = ParentProfile.query.filter_by(user_id=parent.id).one()
            self.assertEqual(profile.parent_id, "P-100")
            self.assertEqual(relationship.relationship_type, "Mother")
            self.assertEqual(relationship.status, "pending")
        self.client.post("/logout")
        self.client.post("/login", data={
            "email": "student@example.test", "password": "StudentPass123"
        })
        self.client.post(f"/relationships/{relationship_id}/approve")
        with self.app.app_context():
            relationship = db.session.get(ParentStudentRelationship, relationship_id)
            self.assertEqual(relationship.status, "approved")
            self.assertEqual(student_id, relationship.student_id)
            db.session.add(ConsentRecord(
                student_id=student_id,
                consent_type="parent_usage_access",
                granted=True,
            ))
            db.session.add(ScreenTimeRecord(
                student_id=student_id,
                recorded_on=date.today(),
                package_name="com.example.social",
                app_name="Sample Social App",
                category="social_media",
                minutes=20,
            ))
            db.session.commit()
        self.client.post("/logout")
        self.client.post("/login", data={
            "email": "parent@example.test",
            "password": "ParentPass123",
        })
        parent_dashboard = self.client.get("/parent")
        self.assertEqual(parent_dashboard.status_code, 200)
        self.assertIn(b"Today 20 min", parent_dashboard.data)
        self.assertIn(b"Sample Social App", parent_dashboard.data)

    def test_registration_role_tabs_show_distinct_forms_and_buttons(self):
        expected = {
            "student": (b"Create Student Account", b"Class / Semester", b"Student ID"),
            "teacher": (b"Create Teacher Account", b"Subject specialization", b"Teacher ID"),
            "parent": (b"Create Parent Account", b"Relationship to student", b"Parent ID"),
        }
        for role, markers in expected.items():
            response = self.client.get(f"/register?role={role}")
            self.assertEqual(response.status_code, 200)
            for marker in markers:
                self.assertIn(marker, response.data)
            other_buttons = {
                b"student": b"Create Student Account",
                b"teacher": b"Create Teacher Account",
                b"parent": b"Create Parent Account",
            }
            for other_role, button in other_buttons.items():
                if other_role != role.encode():
                    self.assertNotIn(button, response.data)

    def test_registration_rejects_mismatched_password_confirmation(self):
        response = self.client.post("/register?role=teacher", data={
            "account_type": "teacher",
            "name": "New Teacher",
            "teacher_id": "T-201",
            "email": "teacher@example.test",
            "department": "Science",
            "institution": "Demo College",
            "subjects": "Biology",
            "password": "TeacherPass123",
            "confirm_password": "DifferentPass123",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Create Teacher Account", response.data)
        with self.app.app_context():
            self.assertIsNone(User.query.filter_by(email="teacher@example.test").first())

    def test_teacher_assignment_submission_quiz_and_marks(self):
        student_id = self.add_user("student@example.test", "student")
        with self.app.app_context():
            db.session.get(User, student_id).student_id = "S-100"
            teacher_id = self.add_user("teacher@example.test", "teacher")
            with self.app.app_context():
                pass
        with self.app.app_context():
            teacher = User.query.filter_by(email="teacher@example.test").one()
            db.session.add(TeacherProfile(user_id=teacher.id, institution="Demo College",
                                          teacher_id="T-100", department="Science",
                                          subjects_handled="Biology", verified=True))
            course = Course(name="Biology", code="BIO-201", teacher_id=teacher.id)
            db.session.add(course)
            db.session.flush()
            db.session.add(Enrollment(user_id=student_id, course_id=course.id))
            db.session.commit()
            course_id = course.id

        self.client.post("/login", data={
            "email": "teacher@example.test", "password": "AccountPass123"
        })
        response = self.client.post("/assignments", data={
            "action": "create",
            "course_id": str(course_id),
            "title": "Chapter review",
            "instructions": "Complete the review questions.",
            "due_date": date.today().isoformat(),
            "max_marks": "100",
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            assignment = Assignment.query.one()
            submission = AssignmentSubmission.query.one()
            self.assertEqual(submission.status, "pending")
            assignment_id = assignment.id
            submission_id = submission.id
            quiz_response = self.client.post("/quizzes", data={
                "course_id": str(course_id),
                "title": "Week one quiz",
                "quiz_date": date.today().isoformat(),
                "max_marks": "50",
            })
            self.assertEqual(quiz_response.status_code, 302)
            quiz = Quiz.query.one()
            quiz_id = quiz.id

            result_response = self.client.post(f"/quizzes/{quiz_id}/result", data={
                "student_id": str(student_id),
                "marks": "42",
            })
            self.assertEqual(result_response.status_code, 302)
            self.assertEqual(QuizResult.query.one().marks, 42)

        self.client.post("/logout")
        self.client.post("/login", data={
            "email": "student@example.test", "password": "AccountPass123"
        })
        submission_page = self.client.post(
            f"/assignments/{submission_id}/submit"
        )
        self.assertEqual(submission_page.status_code, 302)
        with self.app.app_context():
            submission = db.session.get(AssignmentSubmission, submission_id)
            self.assertEqual(submission.status, "submitted")

    def test_teacher_publishes_academic_result_attendance_and_notification(self):
        student_id = self.add_user("student@example.test", "student")
        with self.app.app_context():
            db.session.get(User, student_id).student_id = "S-100"
            teacher_id = self.add_user("teacher@example.test", "teacher")
            teacher = db.session.get(User, teacher_id)
            db.session.add(TeacherProfile(
                user_id=teacher.id,
                institution="Demo College",
                teacher_id="T-100",
                department="Science",
                subjects_handled="Biology",
                verified=True,
            ))
            course = Course(name="Biology", code="BIO-201", teacher_id=teacher.id)
            db.session.add(course)
            db.session.flush()
            subject = Subject(course_id=course.id, name="Human Biology", code="BIO")
            db.session.add(subject)
            db.session.add(Enrollment(user_id=student_id, course_id=course.id))
            db.session.commit()
            course_id = course.id
            subject_id = subject.id

        self.client.post("/login", data={
            "email": "teacher@example.test",
            "password": "AccountPass123",
        })
        response = self.client.post("/teacher", data={
            "action": "academic_result",
            "student_id": str(student_id),
            "subject_id": str(subject_id),
            "term": "Semester 1",
            "internal_marks": "20",
            "assignment_marks": "25",
            "exam_marks": "45",
            "max_marks": "100",
        })
        self.assertEqual(response.status_code, 302)
        attendance = self.client.post("/teacher", data={
            "action": "attendance",
            "student_id": str(student_id),
            "course_id": str(course_id),
            "attendance_date": date.today().isoformat(),
            "present": "yes",
        })
        self.assertEqual(attendance.status_code, 302)
        with self.app.app_context():
            result = AcademicResult.query.one()
            self.assertEqual(result.total_marks, 90)
            self.assertEqual(result.grade, "A+")
            self.assertEqual(Attendance.query.one().present, True)
            self.assertEqual(Notification.query.filter_by(user_id=student_id).one().title,
                             "New academic result published")

    def test_admin_manages_subject_and_screen_limit(self):
        admin_id = self.add_user("admin@example.test", "admin")
        with self.app.app_context():
            db.session.add(Course(name="Biology", code="BIO-201"))
            db.session.commit()
            course_id = Course.query.one().id
        self.client.post("/login", data={
            "email": "admin@example.test",
            "password": "AccountPass123",
        })
        subject_response = self.client.post("/admin", data={
            "action": "subject",
            "course_id": str(course_id),
            "name": "Human Biology",
            "code": "BIO",
        })
        limit_response = self.client.post("/admin", data={
            "action": "screen_limit",
            "student_id": "",
            "daily_limit": "180",
        })
        self.assertEqual(subject_response.status_code, 302)
        self.assertEqual(limit_response.status_code, 302)
        with self.app.app_context():
            self.assertEqual(Subject.query.one().code, "BIO")
            self.assertEqual(ScreenTimeLimit.query.one().daily_social_media_minutes, 180)
            self.assertIsNotNone(db.session.get(User, admin_id))

    def test_password_reset_and_android_consent_revocation(self):
        self.register_student()
        recovery = self.client.post("/forgot-password", data={
            "email": "student@example.test",
        }, follow_redirects=True)
        self.assertIn(b"If this account is registered", recovery.data)
        recovery_text = recovery.data.decode("utf-8")
        marker = "/reset-password/"
        reset_start = recovery_text.find(marker)
        self.assertNotEqual(reset_start, -1)
        reset_token = recovery_text[reset_start + len(marker):].split("<", 1)[0]
        with self.app.app_context():
            reset = PasswordResetToken.query.one()
            self.assertIsNone(reset.used_at)

        reset_response = self.client.post(f"/reset-password/{reset_token}", data={
            "password": "ReplacementPass123",
            "confirm_password": "ReplacementPass123",
        }, follow_redirects=True)
        self.assertIn(b"password has been changed", reset_response.data)

        self.client.post("/logout")
        login = self.client.post("/api/auth/login", json={
            "email": "student@example.test",
            "password": "ReplacementPass123",
        })
        token = login.get_json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        self.client.post("/api/consent", headers=headers, json={
            "consent_type": "android_usage_tracking",
            "granted": True,
        })
        revoked = self.client.post("/api/consent", headers=headers, json={
            "consent_type": "android_usage_tracking",
            "granted": False,
        })
        self.assertEqual(revoked.status_code, 200)
        with self.app.app_context():
            self.assertEqual(ConsentRecord.query.filter_by(
                consent_type="android_usage_tracking",
                granted=False,
            ).count(), 1)


if __name__ == "__main__":
    unittest.main()