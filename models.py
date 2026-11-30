from datetime import date, datetime, timezone

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy


db = SQLAlchemy()


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    student_id = db.Column(db.String(40), unique=True)
    department = db.Column(db.String(100))
    semester = db.Column(db.String(30))
    institution = db.Column(db.String(160))
    phone = db.Column(db.String(40))
    role = db.Column(db.String(20), nullable=False, default="student")
    password_hash = db.Column(db.String(255), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    enrollments = db.relationship("Enrollment", back_populates="user", cascade="all, delete-orphan")
    tasks = db.relationship("StudyTask", back_populates="user", cascade="all, delete-orphan")
    usage_records = db.relationship("UsageRecord", back_populates="user", cascade="all, delete-orphan")

    @property
    def is_active(self):
        return self.active


class TeacherProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    institution = db.Column(db.String(160), nullable=False, default="")
    teacher_id = db.Column(db.String(40), nullable=False, default="")
    department = db.Column(db.String(100), nullable=False, default="")
    subjects_handled = db.Column(db.Text, nullable=False, default="")
    phone = db.Column(db.String(40))
    verified = db.Column(db.Boolean, nullable=False, default=False)
    verified_at = db.Column(db.DateTime)
    user = db.relationship("User", foreign_keys=[user_id])


class ParentProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    contact = db.Column(db.String(40), nullable=False, default="")
    parent_id = db.Column(db.String(40), unique=True)
    user = db.relationship("User", foreign_keys=[user_id])


class ParentStudentRelationship(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="pending")
    relationship_type = db.Column(db.String(40), nullable=False, default="")
    invite_token = db.Column(db.String(64), unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    approved_at = db.Column(db.DateTime)
    parent = db.relationship("User", foreign_keys=[parent_id])
    student = db.relationship("User", foreign_keys=[student_id])
    __table_args__ = (db.UniqueConstraint("parent_id", "student_id", name="uq_parent_student"),)


class ConsentRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    consent_type = db.Column(db.String(40), nullable=False)
    granted = db.Column(db.Boolean, nullable=False, default=False)
    granted_at = db.Column(db.DateTime)
    revoked_at = db.Column(db.DateTime)
    details = db.Column(db.Text, nullable=False, default="")
    student = db.relationship("User", foreign_keys=[student_id])


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), index=True)
    subject_user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), index=True)
    action = db.Column(db.String(80), nullable=False)
    details = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    code = db.Column(db.String(30), unique=True, nullable=False)
    description = db.Column(db.Text, default="")
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    teacher = db.relationship("User", foreign_keys=[teacher_id])
    enrollments = db.relationship("Enrollment", back_populates="course", cascade="all, delete-orphan")


class Enrollment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="CASCADE"), nullable=False)
    joined_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    __table_args__ = (db.UniqueConstraint("user_id", "course_id", name="uq_enrollment"),)
    user = db.relationship("User", back_populates="enrollments")
    course = db.relationship("Course", back_populates="enrollments")


class StudyMaterial(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, default="")
    filename = db.Column(db.String(255), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="SET NULL"))
    uploader_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    access_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    course = db.relationship("Course")
    uploader = db.relationship("User", foreign_keys=[uploader_id])


class Discussion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="SET NULL"))
    subject = db.Column(db.String(100), nullable=False)
    title = db.Column(db.String(180), nullable=False)
    body = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    author = db.relationship("User", foreign_keys=[author_id])
    replies = db.relationship("Reply", back_populates="discussion", cascade="all, delete-orphan", order_by="Reply.created_at")


class Reply(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    discussion_id = db.Column(db.Integer, db.ForeignKey("discussion.id", ondelete="CASCADE"), nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    discussion = db.relationship("Discussion", back_populates="replies")
    author = db.relationship("User", foreign_keys=[author_id])


class StudyTask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    subject = db.Column(db.String(100), nullable=False)
    due_date = db.Column(db.Date, nullable=False)
    reminder = db.Column(db.String(120))
    completed = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    user = db.relationship("User", back_populates="tasks")


class StudySession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("study_task.id", ondelete="SET NULL"))
    studied_on = db.Column(db.Date, nullable=False, default=date.today)
    minutes = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    task = db.relationship("StudyTask")


class UsageRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    platform = db.Column(db.String(80), nullable=False)
    minutes = db.Column(db.Integer, nullable=False)
    purpose = db.Column(db.String(240), nullable=False)
    category = db.Column(db.String(20), nullable=False)
    recorded_on = db.Column(db.Date, nullable=False, default=date.today)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    user = db.relationship("User", back_populates="usage_records")


class AcademicRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    label = db.Column(db.String(100), nullable=False)
    value = db.Column(db.Float, nullable=False)
    record_date = db.Column(db.Date, nullable=False)
    user = db.relationship("User", foreign_keys=[user_id])


class Announcement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="CASCADE"), nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    course = db.relationship("Course")
    author = db.relationship("User", foreign_keys=[author_id])


class MaterialAccess(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    material_id = db.Column(db.Integer, db.ForeignKey("study_material.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    accessed_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class Report(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content_type = db.Column(db.String(30), nullable=False)
    content_id = db.Column(db.Integer, nullable=False)
    reporter_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    reason = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="open")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    reporter = db.relationship("User", foreign_keys=[reporter_id])


class AppUsageCategory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    package_name = db.Column(db.String(180), unique=True, nullable=False, index=True)
    category = db.Column(db.String(30), nullable=False)
    display_name = db.Column(db.String(120), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class ScreenTimeRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    recorded_on = db.Column(db.Date, nullable=False, index=True)
    package_name = db.Column(db.String(180), nullable=False)
    app_name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(30), nullable=False)
    minutes = db.Column(db.Integer, nullable=False)
    source = db.Column(db.String(30), nullable=False, default="android")
    synced_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    __table_args__ = (
        db.UniqueConstraint("student_id", "recorded_on", "package_name", name="uq_screen_time_day_app"),
        db.Index("ix_screen_time_student_date", "student_id", "recorded_on"),
    )


class ScreenTimeDevice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = db.Column(db.String(120), nullable=False)
    device_name = db.Column(db.String(120), nullable=False, default="Android companion")
    tracking_enabled = db.Column(db.Boolean, nullable=False, default=True)
    last_sync_at = db.Column(db.DateTime)
    last_sync_status = db.Column(db.String(40), nullable=False, default="awaiting_sync")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    __table_args__ = (
        db.UniqueConstraint("student_id", "device_id", name="uq_screen_time_student_device"),
    )


class StudyGoal(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    subject = db.Column(db.String(100), nullable=False)
    target_minutes = db.Column(db.Integer, nullable=False)
    goal_date = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class Assignment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    title = db.Column(db.String(180), nullable=False)
    instructions = db.Column(db.Text, default="")
    due_date = db.Column(db.Date, nullable=False)
    max_marks = db.Column(db.Float, nullable=False, default=100)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    course = db.relationship("Course", foreign_keys=[course_id])
    teacher = db.relationship("User", foreign_keys=[teacher_id])
    submissions = db.relationship("AssignmentSubmission", back_populates="assignment",
                                  cascade="all, delete-orphan")


class AssignmentSubmission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey("assignment.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    submitted_at = db.Column(db.DateTime)
    status = db.Column(db.String(20), nullable=False, default="pending")
    marks = db.Column(db.Float)
    feedback = db.Column(db.Text, default="")
    assignment = db.relationship("Assignment", back_populates="submissions")
    student = db.relationship("User", foreign_keys=[student_id])
    __table_args__ = (db.UniqueConstraint("assignment_id", "student_id", name="uq_assignment_submission"),)


class Quiz(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    title = db.Column(db.String(180), nullable=False)
    max_marks = db.Column(db.Float, nullable=False, default=100)
    quiz_date = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    course = db.relationship("Course", foreign_keys=[course_id])
    teacher = db.relationship("User", foreign_keys=[teacher_id])
    results = db.relationship("QuizResult", back_populates="quiz",
                              cascade="all, delete-orphan")


class QuizResult(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quiz.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    marks = db.Column(db.Float, nullable=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    recorded_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    quiz = db.relationship("Quiz", back_populates="results")
    student = db.relationship("User", foreign_keys=[student_id])
    recorder = db.relationship("User", foreign_keys=[recorded_by])
    __table_args__ = (db.UniqueConstraint("quiz_id", "student_id", name="uq_quiz_result"),)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    message = db.Column(db.Text, nullable=False)
    read_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    course = db.relationship("Course")
    __table_args__ = (db.UniqueConstraint("course_id", "code", name="uq_subject_course_code"),)


class AcademicResult(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id", ondelete="CASCADE"), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    term = db.Column(db.String(60), nullable=False)
    internal_marks = db.Column(db.Float, nullable=False, default=0)
    assignment_marks = db.Column(db.Float, nullable=False, default=0)
    exam_marks = db.Column(db.Float, nullable=False, default=0)
    max_marks = db.Column(db.Float, nullable=False, default=100)
    published = db.Column(db.Boolean, nullable=False, default=True)
    recorded_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    student = db.relationship("User", foreign_keys=[student_id])
    subject = db.relationship("Subject")
    teacher = db.relationship("User", foreign_keys=[teacher_id])
    __table_args__ = (
        db.UniqueConstraint("student_id", "subject_id", "term", name="uq_academic_result"),
        db.Index("ix_academic_result_student_term", "student_id", "term"),
    )

    @property
    def total_marks(self):
        return self.internal_marks + self.assignment_marks + self.exam_marks

    @property
    def percentage(self):
        return (self.total_marks / self.max_marks * 100) if self.max_marks else 0

    @property
    def grade(self):
        percentage = self.percentage
        if percentage >= 90:
            return "A+"
        if percentage >= 80:
            return "A"
        if percentage >= 70:
            return "B"
        if percentage >= 60:
            return "C"
        if percentage >= 50:
            return "D"
        return "F"


class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id", ondelete="CASCADE"), nullable=False, index=True)
    attendance_date = db.Column(db.Date, nullable=False)
    present = db.Column(db.Boolean, nullable=False, default=True)
    recorded_by = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    recorded_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    student = db.relationship("User", foreign_keys=[student_id])
    course = db.relationship("Course")
    __table_args__ = (
        db.UniqueConstraint("student_id", "course_id", "attendance_date", name="uq_attendance_day"),
        db.Index("ix_attendance_student_date", "student_id", "attendance_date"),
    )


class ScreenTimeLimit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), index=True)
    daily_social_media_minutes = db.Column(db.Integer, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_by = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    __table_args__ = (db.UniqueConstraint("student_id", name="uq_screen_time_limit_student"),)


class APIToken(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    name = db.Column(db.String(80), nullable=False, default="Android companion")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    last_used_at = db.Column(db.DateTime)


class PasswordResetToken(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)