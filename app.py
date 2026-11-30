import os
import secrets
import hashlib
import io
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import func
from sqlalchemy import inspect as sqlalchemy_inspect, text
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from models import AcademicResult, APIToken, AcademicRecord, Announcement, AppUsageCategory, Assignment, AssignmentSubmission, Attendance, AuditLog, ConsentRecord, Course, Discussion, Enrollment, MaterialAccess, Notification, ParentProfile, ParentStudentRelationship, PasswordResetToken, Quiz, QuizResult, Reply, Report, ScreenTimeDevice, ScreenTimeLimit, ScreenTimeRecord, StudyGoal, StudyMaterial, StudySession, StudyTask, Subject, TeacherProfile, UsageRecord, User, db, utc_now


BASE_DIR = Path(__file__).resolve().parent
ALLOWED_UPLOAD_EXTENSIONS = {"pdf"}


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("EDUCONNECT_SECRET_KEY", "dev-key-change-before-deployment"),
        SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", f"sqlite:///{Path(app.instance_path) / 'educonnect.db'}"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        MAX_CONTENT_LENGTH=9 * 1024 * 1024,
        UPLOAD_FOLDER=os.environ.get("UPLOAD_FOLDER", str(Path(app.instance_path) / "uploads")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    db.init_app(app)
    csrf = CSRFProtect(app)

    login_manager = LoginManager()
    login_manager.login_view = "login"
    login_manager.login_message_category = "info"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @app.after_request
    def set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "public, max-age=86400")
            response.headers.setdefault("Expires", "Fri, 31 Dec 2027 23:59:59 GMT")
        else:
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.context_processor
    def inject_template_values():
        unread_notifications = 0
        if current_user.is_authenticated:
            unread_notifications = Notification.query.filter_by(
                user_id=current_user.id,
                read_at=None,
            ).count()
        return {
            "today": date.today(),
            "date": date,
            "unread_notifications": unread_notifications,
        }

    with app.app_context():
        db.create_all()
        existing_columns = {
            "user": {"institution": "VARCHAR(160)", "phone": "VARCHAR(40)"},
            "teacher_profile": {"phone": "VARCHAR(40)"},
            "parent_profile": {"parent_id": "VARCHAR(40)"},
            "parent_student_relationship": {"relationship_type": "VARCHAR(40) NOT NULL DEFAULT ''"},
        }
        inspector = sqlalchemy_inspect(db.engine)
        for table_name, columns in existing_columns.items():
            if not inspector.has_table(table_name):
                continue
            present = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, column_type in columns.items():
                if column_name not in present:
                    db.session.execute(text(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"
                    ))
        db.session.commit()

    register_routes(app, csrf)

    @app.cli.command("seed-demo")
    def seed_demo():
        """Create demonstration accounts and sample courses when missing."""
        users = [
            ("Avery Student", "student@educonnect.test", "student", "STU-1001"),
            ("Jordan Teacher", "teacher@educonnect.test", "teacher", None),
            ("Casey Admin", "admin@educonnect.test", "admin", None),
        ]
        for name, email, role, student_id in users:
            if not User.query.filter_by(email=email).first():
                db.session.add(User(name=name, email=email, role=role, student_id=student_id,
                                    password_hash=generate_password_hash("DemoPass123!")))
        db.session.commit()
        teacher = User.query.filter_by(email="teacher@educonnect.test").first()
        if not Course.query.filter_by(code="BIO-201").first():
            courses = [
                Course(name="Human Biology", code="BIO-201", description="Systems, health and evidence-based learning.", teacher_id=teacher.id),
                Course(name="Research Methods", code="RES-110", description="Build strong questions and thoughtful studies.", teacher_id=teacher.id),
            ]
            db.session.add_all(courses)
            db.session.commit()
            student = User.query.filter_by(email="student@educonnect.test").first()
            db.session.add(Enrollment(user_id=student.id, course_id=courses[0].id))
            db.session.add(Announcement(course_id=courses[0].id, author_id=teacher.id,
                                        title="Welcome to Human Biology", body="Share useful resources and bring your questions to the forum."))
            db.session.add(Discussion(author_id=student.id, course_id=courses[0].id, subject="Human Biology",
                                      title="How should I organize revision notes?", body="I am looking for a practical way to connect lecture notes with the readings."))
            db.session.commit()
        print("Demo accounts use password DemoPass123!: student@educonnect.test, teacher@educonnect.test, admin@educonnect.test")

    return app


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def add_notification(user_id, title, message):
    db.session.add(Notification(user_id=user_id, title=title, message=message))


def can_manage_course(course):
    return current_user.role == "admin" or course.teacher_id == current_user.id


def api_token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def screen_time_summary(student_id, today=None):
    today = today or date.today()
    month_start = today.replace(day=1)
    window_start = today - timedelta(days=29)
    rows = ScreenTimeRecord.query.filter(
        ScreenTimeRecord.student_id == student_id,
        ScreenTimeRecord.recorded_on >= window_start,
        ScreenTimeRecord.recorded_on <= today,
    ).all()
    daily_totals = {}
    today_categories = {
        "social_media": 0,
        "gaming": 0,
        "educational": 0,
        "entertainment": 0,
        "productivity": 0,
        "other": 0,
    }
    daily_category_totals = {}
    category_totals = dict(today_categories)
    app_totals = {}
    observed_week_days = set()
    observed_month_days = set()
    for row in rows:
        day = row.recorded_on
        daily_totals[day] = daily_totals.get(day, 0) + row.minutes
        day_categories = daily_category_totals.setdefault(day, {})
        day_categories[row.category] = day_categories.get(row.category, 0) + row.minutes
        category_totals[row.category] = category_totals.get(row.category, 0) + row.minutes
        app_totals[row.package_name] = app_totals.get(row.package_name, {
            "package_name": row.package_name,
            "app_name": row.app_name,
            "minutes": 0,
            "category": row.category,
        })
        app_totals[row.package_name]["minutes"] += row.minutes
        app_totals[row.package_name]["app_name"] = row.app_name
        if day == today:
            today_categories[row.category] = today_categories.get(row.category, 0) + row.minutes
        if today - timedelta(days=6) <= day <= today:
            observed_week_days.add(day)
        if month_start <= day <= today:
            observed_month_days.add(day)

    week_start = today - timedelta(days=6)
    weekly_total = sum(minutes for day, minutes in daily_totals.items() if week_start <= day <= today)
    month_total = sum(minutes for day, minutes in daily_totals.items() if month_start <= day <= today)
    devices = ScreenTimeDevice.query.filter_by(student_id=student_id).order_by(
        ScreenTimeDevice.last_sync_at.desc(),
    ).all()
    latest_sync = next((device.last_sync_at for device in devices if device.last_sync_at), None)
    if latest_sync is None and rows:
        latest_sync = max(row.synced_at for row in rows)
    consent = ConsentRecord.query.filter_by(
        student_id=student_id,
        consent_type="android_usage_tracking",
        granted=True,
    ).order_by(ConsentRecord.id.desc()).first()
    if not consent:
        tracking_status = "Consent not enabled"
    elif latest_sync is None:
        tracking_status = "Consent enabled; waiting for first device sync"
    elif latest_sync < utc_now() - timedelta(hours=24):
        tracking_status = "Sync overdue"
    else:
        tracking_status = "Receiving Android data"
    return {
        "has_data": bool(rows),
        "tracking_enabled": bool(consent),
        "tracking_status": tracking_status,
        "last_sync_at": latest_sync,
        "today_total": daily_totals.get(today, 0),
        "yesterday_total": daily_totals.get(today - timedelta(days=1), 0),
        "weekly_total": weekly_total,
        "weekly_average": round(weekly_total / len(observed_week_days), 1) if observed_week_days else 0,
        "weekly_days_observed": len(observed_week_days),
        "monthly_total": month_total,
        "monthly_average": round(month_total / len(observed_month_days), 1) if observed_month_days else 0,
        "monthly_days_observed": len(observed_month_days),
        "today_categories": today_categories,
        "category_totals": category_totals,
        "daily_labels": [(today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)],
        "daily_totals": [
            daily_totals.get(today - timedelta(days=offset))
            for offset in range(6, -1, -1)
        ],
        "daily_categories": {
            category: [
                daily_category_totals.get(today - timedelta(days=offset), {}).get(category)
                for offset in range(6, -1, -1)
            ]
            for category in today_categories
        },
        "top_apps": sorted(app_totals.values(), key=lambda item: item["minutes"], reverse=True)[:10],
        "device_statuses": [
            {
                "device_name": device.device_name,
                "tracking_enabled": device.tracking_enabled,
                "last_sync_at": device.last_sync_at,
                "last_sync_status": device.last_sync_status,
            }
            for device in devices
        ],
    }


def can_view_student_screen_time(user, student_id):
    if user.role == "student":
        return user.id == student_id
    if user.role == "parent":
        linked = ParentStudentRelationship.query.filter_by(
            parent_id=user.id,
            student_id=student_id,
            status="approved",
        ).first()
        consent_type = "parent_usage_access"
    elif user.role == "teacher":
        profile = TeacherProfile.query.filter_by(user_id=user.id).first()
        if profile and not profile.verified:
            return False
        course_ids = [course.id for course in Course.query.filter_by(teacher_id=user.id).all()]
        linked = Enrollment.query.filter(
            Enrollment.user_id == student_id,
            Enrollment.course_id.in_(course_ids),
        ).first() if course_ids else None
        consent_type = "teacher_usage_access"
    else:
        return False
    consent = ConsentRecord.query.filter_by(
        student_id=student_id,
        consent_type=consent_type,
        granted=True,
    ).first()
    return bool(linked and consent)


def authenticated_api_user():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    api_token = APIToken.query.filter_by(token_hash=api_token_hash(token)).first()
    if not api_token:
        return None
    api_token.last_used_at = utc_now()
    db.session.commit()
    return db.session.get(User, api_token.user_id)


def register_routes(app, csrf):
    @app.route("/")
    def home():
        courses = Course.query.order_by(Course.name).limit(3).all()
        return render_template("home.html", courses=courses)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        account_type = request.args.get("role", "student")
        form_data = {}
        if request.method == "POST":
            account_type = request.form.get("account_type", "student").strip().lower()
            form_data = request.form
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            student_id = request.form.get("student_id", "").strip()
            department = request.form.get("department", "").strip()
            semester = request.form.get("semester", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            institution = request.form.get("institution", "").strip()
            teacher_id = request.form.get("teacher_id", "").strip()
            subjects = request.form.get("subjects", "").strip()
            contact = request.form.get("contact", "").strip()
            parent_id = request.form.get("parent_id", "").strip()
            child_student_id = request.form.get("child_student_id", "").strip()
            relationship_type = request.form.get("relationship_type", "").strip()
            child = None
            if account_type not in {"student", "teacher", "parent"}:
                flash("Choose a valid account type.", "error")
            elif not all((name, email, password)):
                flash("Complete the required account fields.", "error")
            elif account_type == "student" and not all((student_id, department, semester, institution)):
                flash("Complete every student registration field.", "error")
            elif account_type == "teacher" and not all((institution, teacher_id, department, subjects)):
                flash("Complete every teacher verification field.", "error")
            elif account_type == "parent" and not all((parent_id, child_student_id, relationship_type, contact)):
                flash("Complete the parent ID, linked student's ID, and relationship fields.", "error")
            elif len(password) < 10:
                flash("Use a password with at least 10 characters.", "error")
            elif password != confirm_password:
                flash("The password and confirmation do not match.", "error")
            elif User.query.filter_by(email=email).first():
                flash("That email is already registered.", "error")
            elif account_type == "student" and User.query.filter_by(student_id=student_id).first():
                flash("That student ID is already registered.", "error")
            elif account_type == "teacher" and TeacherProfile.query.filter_by(teacher_id=teacher_id).first():
                flash("That teacher ID is already registered.", "error")
            elif account_type == "parent" and ParentProfile.query.filter_by(parent_id=parent_id).first():
                flash("That parent ID is already registered.", "error")
            elif account_type == "parent" and relationship_type not in {"Mother", "Father", "Guardian", "Other"}:
                flash("Choose a valid relationship to the student.", "error")
            else:
                if account_type == "parent":
                    child = User.query.filter_by(student_id=child_student_id, role="student").first()
                    if not child:
                        flash("No student account matches that Student ID.", "error")
                        return render_template("auth.html", mode="register",
                                               account_type=account_type, form_data=form_data)
                user = User(name=name, email=email,
                            student_id=student_id if account_type == "student" else None,
                            department=department if account_type in {"student", "teacher"} else None,
                            semester=semester if account_type == "student" else None,
                            institution=institution or None,
                            phone=contact or None,
                            role=account_type, password_hash=generate_password_hash(password))
                db.session.add(user)
                db.session.flush()
                if account_type == "teacher":
                    db.session.add(TeacherProfile(user_id=user.id, institution=institution,
                                                  teacher_id=teacher_id, department=department,
                                                  subjects_handled=subjects, phone=contact or None,
                                                  verified=False))
                elif account_type == "parent":
                    db.session.add(ParentProfile(user_id=user.id, contact=contact,
                                                 parent_id=parent_id))
                    db.session.add(ParentStudentRelationship(
                        parent_id=user.id,
                        student_id=child.id,
                        status="pending",
                        invite_token=secrets.token_urlsafe(32),
                        relationship_type=relationship_type,
                    ))
                db.session.commit()
                if account_type == "teacher":
                    flash("Teacher account created. It will work after administrator verification.", "success")
                    return redirect(url_for("login", role="teacher"))
                elif account_type == "parent":
                    login_user(user)
                    flash("Your parent account is ready. The child-link request is waiting for student approval.", "success")
                    return redirect(url_for("parent_dashboard"))
                else:
                    login_user(user)
                    flash("Your account is ready. Welcome to EduConnect.", "success")
                return redirect(url_for("dashboard"))
        if account_type not in {"student", "teacher", "parent"}:
            account_type = "student"
        return render_template("auth.html", mode="register", account_type=account_type,
                               form_data=form_data)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            user = User.query.filter_by(email=email).first()
            if not user or not user.active or not check_password_hash(user.password_hash, password):
                flash("Email or password was not recognized.", "error")
            else:
                if user.role == "teacher":
                    profile = TeacherProfile.query.filter_by(user_id=user.id).first()
                    if profile and not profile.verified:
                        flash("Your teacher account is awaiting administrator verification.", "error")
                        return redirect(url_for("login"))
                login_user(user)
                return redirect(url_for("dashboard"))
        return render_template("auth.html", mode="login")

    @csrf.exempt
    @app.post("/api/auth/login")
    def api_login():
        data = request.get_json(silent=True) or {}
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        user = User.query.filter_by(email=email).first()
        if not user or not user.active or not check_password_hash(user.password_hash, password):
            return jsonify({"error": "Invalid credentials"}), 401
        if user.role not in {"student", "teacher", "parent"}:
            return jsonify({"error": "This account type cannot use the API"}), 403
        if user.role == "teacher":
            profile = TeacherProfile.query.filter_by(user_id=user.id).first()
            if profile and not profile.verified:
                return jsonify({"error": "Teacher verification is required"}), 403
        token = secrets.token_urlsafe(32)
        db.session.add(APIToken(user_id=user.id, token_hash=api_token_hash(token)))
        db.session.commit()
        return jsonify({
            "token": token,
            "user": {"id": user.id, "name": user.name, "role": user.role, "student_id": user.student_id},
        }), 201

    @csrf.exempt
    @app.post("/api/consent")
    def api_consent():
        user = authenticated_api_user()
        if not user or user.role != "student":
            return jsonify({"error": "A valid student API token is required"}), 401
        data = request.get_json(silent=True) or {}
        consent_type = str(data.get("consent_type", "")).strip()
        granted = data.get("granted")
        if consent_type not in {"android_usage_tracking", "teacher_usage_access", "parent_usage_access"} or not isinstance(granted, bool):
            return jsonify({"error": "Provide a valid consent type and granted boolean"}), 400
        record = ConsentRecord.query.filter_by(student_id=user.id, consent_type=consent_type).order_by(ConsentRecord.id.desc()).first()
        if not record:
            record = ConsentRecord(student_id=user.id, consent_type=consent_type)
        record.granted = granted
        record.granted_at = utc_now() if granted else record.granted_at
        record.revoked_at = utc_now() if not granted else None
        record.details = "Consent managed from the EduConnect Android companion."
        db.session.add(record)
        if consent_type == "android_usage_tracking" and not granted:
            APIToken.query.filter_by(user_id=user.id).delete()
            ScreenTimeDevice.query.filter_by(student_id=user.id).update({
                "tracking_enabled": False,
                "last_sync_status": "consent_revoked",
                "updated_at": utc_now(),
            })
        db.session.commit()
        return jsonify({"consent_type": consent_type, "granted": granted})

    @csrf.exempt
    @app.post("/api/screen-time/sync")
    def api_sync_screen_time():
        user = authenticated_api_user()
        if not user or user.role != "student":
            return jsonify({"error": "A valid student API token is required"}), 401
        consent = ConsentRecord.query.filter_by(student_id=user.id,
                                                consent_type="android_usage_tracking",
                                                granted=True).first()
        if not consent:
            return jsonify({"error": "Android usage consent is not granted"}), 403
        data = request.get_json(silent=True) or {}
        rows = data.get("usage")
        if not isinstance(rows, list) or len(rows) > 500:
            return jsonify({"error": "usage must be a list containing no more than 500 entries"}), 400
        device_id = str(data.get("device_id", "legacy-android")).strip()
        device_name = str(data.get("device_name", "Android companion")).strip()
        if not device_id or len(device_id) > 120 or not device_name or len(device_name) > 120:
            return jsonify({"error": "Provide a valid device_id and device_name"}), 400
        allowed_categories = {
            "educational", "productivity", "social_media", "gaming", "entertainment", "other",
        }
        saved = 0
        for row in rows:
            if not isinstance(row, dict):
                return jsonify({"error": "Each usage entry must be an object"}), 400
            try:
                recorded_on = date.fromisoformat(str(row["recorded_on"]))
                package_name = str(row["package_name"]).strip()[:180]
                app_name = str(row.get("app_name", package_name)).strip()[:120]
                category = str(row["category"]).strip()
                minutes = int(row["minutes"])
            except (KeyError, TypeError, ValueError):
                return jsonify({"error": "Invalid usage entry"}), 400
            if (not package_name or not app_name or category not in allowed_categories
                    or not 1 <= minutes <= 1440 or recorded_on > date.today()):
                return jsonify({"error": "Usage entry contains invalid values"}), 400
            record = ScreenTimeRecord.query.filter_by(student_id=user.id,
                                                      recorded_on=recorded_on,
                                                      package_name=package_name).first()
            if record:
                record.app_name = app_name
                record.category = category
                record.minutes = minutes
                record.synced_at = utc_now()
            else:
                db.session.add(ScreenTimeRecord(student_id=user.id, recorded_on=recorded_on,
                                                package_name=package_name, app_name=app_name,
                                                category=category, minutes=minutes))
            saved += 1
        social_total = db.session.query(func.coalesce(func.sum(ScreenTimeRecord.minutes), 0)).filter(
            ScreenTimeRecord.student_id == user.id,
            ScreenTimeRecord.recorded_on == date.today(),
            ScreenTimeRecord.category == "social_media",
        ).scalar()
        limit = ScreenTimeLimit.query.filter_by(student_id=user.id).first()
        if not limit:
            limit = ScreenTimeLimit.query.filter_by(student_id=None).first()
        if limit and social_total > limit.daily_social_media_minutes:
            today_start = datetime.combine(date.today(), datetime.min.time())
            already_alerted = Notification.query.filter(
                Notification.user_id == user.id,
                Notification.title == "Social media usage limit exceeded",
                Notification.created_at >= today_start,
            ).first()
            if not already_alerted:
                add_notification(
                    user.id,
                    "Social media usage limit exceeded",
                    f"Synchronized social media usage reached {social_total} minutes today, above the {limit.daily_social_media_minutes}-minute limit.",
                )
                approved_parents = ParentStudentRelationship.query.filter_by(
                    student_id=user.id,
                    status="approved",
                ).all()
                for relationship in approved_parents:
                    parent_consent = ConsentRecord.query.filter_by(
                        student_id=user.id,
                        consent_type="parent_usage_access",
                        granted=True,
                    ).first()
                    if parent_consent:
                        add_notification(
                            relationship.parent_id,
                            "Child social media usage limit exceeded",
                            f"{user.name} reached {social_total} social media minutes today.",
                        )
                course_ids = [enrollment.course_id for enrollment in user.enrollments]
                for course in Course.query.filter(Course.id.in_(course_ids)).all() if course_ids else []:
                    teacher_consent = ConsentRecord.query.filter_by(
                        student_id=user.id,
                        consent_type="teacher_usage_access",
                        granted=True,
                    ).first()
                    if course.teacher_id and teacher_consent:
                        add_notification(
                            course.teacher_id,
                            "Student social media usage limit exceeded",
                            f"{user.name} reached {social_total} social media minutes today.",
                        )
        db.session.add(AuditLog(actor_id=user.id, subject_user_id=user.id,
                                action="android_usage_synced",
                                details=f"{saved} usage summaries received"))
        device = ScreenTimeDevice.query.filter_by(
            student_id=user.id,
            device_id=device_id,
        ).first()
        synced_at = utc_now()
        if not device:
            device = ScreenTimeDevice(
                student_id=user.id,
                device_id=device_id,
                device_name=device_name,
            )
            db.session.add(device)
        device.device_name = device_name
        device.tracking_enabled = True
        device.last_sync_at = synced_at
        device.last_sync_status = "synced"
        device.updated_at = synced_at
        db.session.commit()
        return jsonify({
            "saved": saved,
            "synced_at": synced_at.isoformat(),
            "device_id": device_id,
        })

    @csrf.exempt
    @app.get("/api/screen-time/status")
    def api_screen_time_status():
        user = authenticated_api_user()
        if not user or user.role != "student":
            return jsonify({"error": "A valid student API token is required"}), 401
        summary = screen_time_summary(user.id)
        summary["device_statuses"] = [
            {
                **device_status,
                "last_sync_at": (
                    device_status["last_sync_at"].isoformat()
                    if device_status["last_sync_at"] else None
                ),
            }
            for device_status in summary["device_statuses"]
        ]
        if summary["last_sync_at"]:
            summary["last_sync_at"] = summary["last_sync_at"].isoformat()
        return jsonify(summary)

    @csrf.exempt
    @app.get("/api/screen-time/report")
    def api_screen_time_report():
        user = authenticated_api_user()
        if not user or user.role not in {"student", "parent", "teacher"}:
            return jsonify({"error": "A valid student, parent, or teacher API token is required"}), 401
        student_id = request.args.get("student_id", type=int)
        if user.role == "student":
            student_id = user.id if student_id is None else student_id
        if not student_id or not can_view_student_screen_time(user, student_id):
            return jsonify({"error": "Screen-time report access is not authorized"}), 403
        student = db.session.get(User, student_id)
        if not student or student.role != "student":
            return jsonify({"error": "Student account was not found"}), 404
        summary = screen_time_summary(student_id)
        summary["last_sync_at"] = summary["last_sync_at"].isoformat() if summary["last_sync_at"] else None
        summary["device_statuses"] = [
            {
                **device_status,
                "last_sync_at": device_status["last_sync_at"].isoformat() if device_status["last_sync_at"] else None,
            }
            for device_status in summary["device_statuses"]
        ]
        return jsonify({"student_id": student_id, "student_name": student.name, "screen_time": summary})

    @app.route("/notifications")
    @login_required
    def notifications():
        items = Notification.query.filter_by(user_id=current_user.id).order_by(
            Notification.created_at.desc(),
        ).all()
        return render_template("notifications.html", notifications=items)

    @app.post("/notifications/<int:notification_id>/read")
    @login_required
    def read_notification(notification_id):
        notification = db.session.get(Notification, notification_id)
        if not notification or notification.user_id != current_user.id:
            abort(403)
        notification.read_at = utc_now()
        db.session.commit()
        return redirect(url_for("notifications"))

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        if request.method == "POST":
            request_email = request.form.get("email", "").strip().lower()
            if request_email:
                user = User.query.filter_by(email=request_email).first()
                if user:
                    token = secrets.token_urlsafe(32)
                    db.session.query(PasswordResetToken).filter_by(
                        user_id=user.id,
                        used_at=None,
                    ).delete()
                    db.session.add(PasswordResetToken(
                        user_id=user.id,
                        token_hash=api_token_hash(token),
                        expires_at=utc_now() + timedelta(hours=1),
                    ))
                    db.session.commit()
                    if app.config["TESTING"]:
                        flash(f"Test reset link: {url_for('reset_password', token=token, _external=False)}", "info")
                    else:
                        app.logger.warning("Password reset requested for %s; configure an email provider to deliver recovery links.", request_email)
            flash("If this account is registered, a password recovery link will be delivered by the configured email provider.", "info")
            return redirect(url_for("forgot_password"))
        return render_template("forgot_password.html")

    @app.route("/reset-password/<token>", methods=["GET", "POST"])
    def reset_password(token):
        reset = PasswordResetToken.query.filter_by(token_hash=api_token_hash(token)).first()
        if (not reset or reset.used_at or reset.expires_at < utc_now()
                or not db.session.get(User, reset.user_id)):
            flash("This password-reset link is invalid or has expired.", "error")
            return redirect(url_for("login"))
        if request.method == "POST":
            password = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")
            if len(password) < 10:
                flash("Use a password with at least 10 characters.", "error")
            elif password != confirm:
                flash("The two passwords do not match.", "error")
            else:
                user = db.session.get(User, reset.user_id)
                user.password_hash = generate_password_hash(password)
                reset.used_at = utc_now()
                db.session.commit()
                flash("Your password has been changed. Log in with your new password.", "success")
                return redirect(url_for("login"))
        return render_template("forgot_password.html", reset_token=token)

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout():
        logout_user()
        flash("You have been signed out.", "info")
        return redirect(url_for("home"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        if current_user.role == "teacher":
            return redirect(url_for("teacher_dashboard"))
        if current_user.role == "parent":
            return redirect(url_for("parent_dashboard"))
        if current_user.role == "admin":
            return redirect(url_for("admin_dashboard"))
        today = date.today()
        tasks = StudyTask.query.filter_by(user_id=current_user.id, completed=False).order_by(StudyTask.due_date).limit(5).all()
        course_ids = [enrollment.course_id for enrollment in current_user.enrollments]
        announcements = Announcement.query.filter(Announcement.course_id.in_(course_ids)).order_by(Announcement.created_at.desc()).limit(4).all() if course_ids else []
        discussions = Discussion.query.filter_by(status="active").order_by(Discussion.created_at.desc()).limit(4).all()
        usage_total = db.session.query(func.coalesce(func.sum(UsageRecord.minutes), 0)).filter_by(
            user_id=current_user.id,
            recorded_on=today,
        ).scalar()
        screen_summary = screen_time_summary(current_user.id, today)
        enrolled_ids = {enrollment.course_id for enrollment in current_user.enrollments}
        pending_links = ParentStudentRelationship.query.filter_by(student_id=current_user.id,
                                                                  status="pending").all()
        return render_template("dashboard.html", tasks=tasks, announcements=announcements,
                       discussions=discussions, today_usage=usage_total,
                       screen_summary=screen_summary,
                       all_courses=Course.query.order_by(Course.name).all(), enrolled_ids=enrolled_ids,
                       now_date=today.strftime("%A, %B %d"), pending_links=pending_links)

    @app.route("/parent", methods=["GET", "POST"])
    @role_required("parent")
    def parent_dashboard():
        if request.method == "POST":
            student_id = request.form.get("student_id", "").strip()
            student = User.query.filter_by(student_id=student_id, role="student").first() if student_id else None
            if not student:
                flash("No student account matches that Student ID.", "error")
            else:
                existing = ParentStudentRelationship.query.filter_by(parent_id=current_user.id,
                                                                     student_id=student.id).first()
                if existing:
                    flash("A linking request already exists for this student.", "info")
                else:
                    db.session.add(ParentStudentRelationship(parent_id=current_user.id,
                                                              student_id=student.id,
                                                              status="pending",
                                                              invite_token=secrets.token_urlsafe(32)))
                    db.session.commit()
                    flash("Child-link request sent. The student must approve it.", "success")
        relationships = ParentStudentRelationship.query.filter_by(parent_id=current_user.id).order_by(
            ParentStudentRelationship.created_at.desc()).all()
        linked_students = [relationship.student for relationship in relationships if relationship.status == "approved"]
        child_usage = {}
        child_screen_summary = {}
        child_summaries = {}
        child_academics = {}
        child_attendance = {}
        for relationship in relationships:
            if relationship.status != "approved":
                continue
            start = date.today() - timedelta(days=6)
            study_minutes = db.session.query(func.coalesce(func.sum(StudySession.minutes), 0)).filter(
                StudySession.user_id == relationship.student_id,
                StudySession.studied_on >= start,
                StudySession.studied_on <= date.today(),
            ).scalar()
            course_ids = [enrollment.course_id for enrollment in relationship.student.enrollments]
            submissions = AssignmentSubmission.query.join(Assignment).filter(
                AssignmentSubmission.student_id == relationship.student_id,
                Assignment.course_id.in_(course_ids),
            ).all() if course_ids else []
            submitted_count = sum(1 for submission in submissions
                                  if submission.status in {"submitted", "graded"})
            quiz_results = QuizResult.query.filter_by(student_id=relationship.student_id).all()
            quiz_average = (sum(result.marks for result in quiz_results) /
                            len(quiz_results)) if quiz_results else None
            child_academics[relationship.student_id] = AcademicResult.query.filter_by(
                student_id=relationship.student_id,
                published=True,
            ).join(Subject).order_by(AcademicResult.recorded_at.desc()).all()
            attendance_rows = Attendance.query.filter_by(
                student_id=relationship.student_id,
            ).order_by(Attendance.attendance_date.desc()).all()
            attendance_total = len(attendance_rows)
            attendance_present = sum(1 for row in attendance_rows if row.present)
            attendance_percentage = (
                attendance_present / attendance_total * 100
                if attendance_total else None
            )
            child_attendance[relationship.student_id] = {
                "percentage": attendance_percentage,
                "present": attendance_present,
                "total": attendance_total,
            }
            parent_consent = ConsentRecord.query.filter_by(
                student_id=relationship.student_id,
                consent_type="parent_usage_access",
                granted=True,
            ).first()
            if parent_consent:
                usage_summary = screen_time_summary(relationship.student_id)
                child_screen_summary[relationship.student_id] = usage_summary
                child_usage[relationship.student_id] = usage_summary["top_apps"]
            child_summaries[relationship.student_id] = {
                "study_minutes": study_minutes,
                "submitted": submitted_count,
                "assignments": len(submissions),
                "quiz_average": quiz_average,
            }
        return render_template("parent.html", relationships=relationships,
                               linked_students=linked_students, child_usage=child_usage,
                               child_screen_summary=child_screen_summary,
                               child_summaries=child_summaries,
                               child_academics=child_academics,
                               child_attendance=child_attendance)

    @app.post("/relationships/<int:relationship_id>/<decision>")
    @role_required("student")
    def decide_relationship(relationship_id, decision):
        relationship = db.get_or_404(ParentStudentRelationship, relationship_id)
        if relationship.student_id != current_user.id or decision not in {"approve", "reject"}:
            abort(403)
        if decision == "approve":
            relationship.status = "approved"
            relationship.approved_at = utc_now()
            db.session.add(AuditLog(actor_id=current_user.id, subject_user_id=current_user.id,
                                    action="parent_link_approved",
                                    details=f"Parent user {relationship.parent_id} linked"))
            flash("Parent account linked.", "success")
        else:
            relationship.status = "rejected"
            flash("Parent-link request rejected.", "info")
        db.session.commit()
        return redirect(url_for("dashboard"))

    @app.post("/courses/<int:course_id>/join")
    @role_required("student")
    def join_course(course_id):
        course = db.get_or_404(Course, course_id)
        if not Enrollment.query.filter_by(user_id=current_user.id, course_id=course.id).first():
            db.session.add(Enrollment(user_id=current_user.id, course_id=course.id))
            db.session.commit()
            flash(f"You joined {course.name}.", "success")
        return redirect(request.referrer or url_for("dashboard"))

    @app.route("/materials", methods=["GET", "POST"])
    @login_required
    def materials():
        if request.method == "POST":
            if current_user.role not in {"student", "teacher"}:
                abort(403)
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            course_id = request.form.get("course_id", type=int)
            upload = request.files.get("file")
            if not title or not upload or not upload.filename:
                flash("Add a title and choose a PDF file.", "error")
            elif Path(upload.filename).suffix.lower() != ".pdf":
                flash("Only PDF files are accepted.", "error")
            elif not valid_pdf_upload(upload):
                flash("Choose a valid PDF file no larger than 8 MB.", "error")
            elif course_id and not course_is_accessible(course_id):
                abort(403)
            else:
                filename = secure_filename(upload.filename)
                stored_name = f"{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}_{filename}"
                upload.save(Path(app.config["UPLOAD_FOLDER"]) / stored_name)
                db.session.add(StudyMaterial(title=title, description=description, course_id=course_id,
                                             filename=stored_name, original_filename=filename, uploader_id=current_user.id))
                db.session.commit()
                flash("Study material uploaded.", "success")
                return redirect(url_for("materials"))
        items = StudyMaterial.query.order_by(StudyMaterial.created_at.desc()).all()
        courses = Course.query.order_by(Course.name).all()
        return render_template("materials.html", materials=items, courses=courses)

    def course_is_accessible(course_id):
        course = db.session.get(Course, course_id)
        if not course:
            return False
        return current_user.role == "admin" or course.teacher_id == current_user.id or bool(Enrollment.query.filter_by(user_id=current_user.id, course_id=course_id).first())

    def valid_pdf_upload(upload):
        upload.stream.seek(0, os.SEEK_END)
        size = upload.stream.tell()
        upload.stream.seek(0)
        return size <= 8 * 1024 * 1024 and upload.stream.read(5) == b"%PDF-" and upload.stream.seek(0) == 0

    @app.get("/materials/<int:material_id>/download")
    @login_required
    def download_material(material_id):
        material = db.get_or_404(StudyMaterial, material_id)
        if material.course_id and not course_is_accessible(material.course_id):
            abort(403)
        db.session.add(MaterialAccess(material_id=material.id, user_id=current_user.id))
        material.access_count += 1
        db.session.commit()
        return send_from_directory(app.config["UPLOAD_FOLDER"], material.filename,
                                   as_attachment=True, download_name=material.original_filename)

    @app.post("/materials/<int:material_id>/delete")
    @login_required
    def delete_material(material_id):
        material = db.get_or_404(StudyMaterial, material_id)
        if current_user.role != "admin" and material.uploader_id != current_user.id:
            abort(403)
        (Path(app.config["UPLOAD_FOLDER"]) / material.filename).unlink(missing_ok=True)
        db.session.delete(material)
        db.session.commit()
        flash("Study material removed.", "success")
        return redirect(url_for("materials"))

    @app.route("/discussions", methods=["GET", "POST"])
    @login_required
    def discussions():
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            body = request.form.get("body", "").strip()
            subject = request.form.get("subject", "").strip()
            if not title or not body or not subject:
                flash("Add a subject, question title and details.", "error")
            else:
                discussion = Discussion(author_id=current_user.id, title=title, body=body, subject=subject)
                db.session.add(discussion)
                db.session.commit()
                flash("Your question is now in the forum.", "success")
                return redirect(url_for("discussion_detail", discussion_id=discussion.id))
        query = request.args.get("q", "").strip()
        subject_filter = request.args.get("subject", "").strip()
        statement = Discussion.query.filter(Discussion.status == "active")
        if query:
            statement = statement.filter((Discussion.title.ilike(f"%{query}%")) | (Discussion.body.ilike(f"%{query}%")))
        if subject_filter:
            statement = statement.filter(Discussion.subject == subject_filter)
        items = statement.order_by(Discussion.created_at.desc()).all()
        subjects = [row[0] for row in db.session.query(Discussion.subject).distinct().order_by(Discussion.subject).all()]
        return render_template("discussions.html", discussions=items, subjects=subjects, query=query, subject_filter=subject_filter)

    @app.route("/discussions/<int:discussion_id>", methods=["GET", "POST"])
    @login_required
    def discussion_detail(discussion_id):
        discussion = db.get_or_404(Discussion, discussion_id)
        if discussion.status != "active" and current_user.role != "admin":
            abort(404)
        if request.method == "POST":
            body = request.form.get("body", "").strip()
            if body:
                db.session.add(Reply(discussion_id=discussion.id, author_id=current_user.id, body=body))
                db.session.commit()
                flash("Reply posted.", "success")
                return redirect(url_for("discussion_detail", discussion_id=discussion.id))
            flash("Write a reply before posting.", "error")
        return render_template("discussion_detail.html", discussion=discussion)

    @app.post("/discussions/<int:discussion_id>/report")
    @login_required
    def report_discussion(discussion_id):
        discussion = db.get_or_404(Discussion, discussion_id)
        reason = request.form.get("reason", "").strip()
        if reason:
            db.session.add(Report(content_type="discussion", content_id=discussion.id,
                                  reporter_id=current_user.id, reason=reason))
            discussion.status = "reported"
            db.session.commit()
            flash("Thanks. The report has been sent to an administrator.", "success")
        return redirect(url_for("discussions"))

    @app.route("/planner", methods=["GET", "POST"])
    @role_required("student")
    def planner():
        if request.method == "POST":
            if request.form.get("action") == "goal":
                subject = request.form.get("subject", "").strip()
                target_minutes = request.form.get("target_minutes", type=int)
                goal_date = request.form.get("goal_date", "")
                try:
                    parsed_goal_date = date.fromisoformat(goal_date)
                    if not subject or target_minutes is None or not 1 <= target_minutes <= 1440:
                        raise ValueError
                    goal = StudyGoal.query.filter_by(student_id=current_user.id,
                                                     subject=subject,
                                                     goal_date=parsed_goal_date).first()
                    if goal:
                        goal.target_minutes = target_minutes
                    else:
                        db.session.add(StudyGoal(student_id=current_user.id, subject=subject,
                                                 target_minutes=target_minutes,
                                                 goal_date=parsed_goal_date))
                    db.session.commit()
                    flash("Daily study goal saved.", "success")
                    return redirect(url_for("planner"))
                except ValueError:
                    flash("Enter a subject and a valid daily study target.", "error")

            title = request.form.get("title", "").strip()
            subject = request.form.get("subject", "").strip()
            due_date = request.form.get("due_date", "")
            reminder = request.form.get("reminder", "").strip()
            try:
                parsed_date = date.fromisoformat(due_date)
                if not title or not subject:
                    raise ValueError
                db.session.add(StudyTask(user_id=current_user.id, title=title, subject=subject,
                                         due_date=parsed_date, reminder=reminder or None))
                db.session.commit()
                flash("Study task added.", "success")
                return redirect(url_for("planner"))
            except ValueError:
                flash("Enter a task, subject and valid study date.", "error")
        tasks = StudyTask.query.filter_by(user_id=current_user.id).order_by(StudyTask.completed, StudyTask.due_date).all()
        today = date.today()
        goals = StudyGoal.query.filter_by(student_id=current_user.id, goal_date=today).all()
        completed_today = db.session.query(func.coalesce(func.sum(StudySession.minutes), 0)).filter(
            StudySession.user_id == current_user.id,
            StudySession.studied_on == today,
        ).scalar()
        today_sessions = StudySession.query.filter_by(user_id=current_user.id,
                                                      studied_on=today).order_by(
                                                          StudySession.created_at.desc()).limit(10).all()
        return render_template("planner.html", tasks=tasks, goals=goals,
                               completed_today=completed_today,
                               today_sessions=today_sessions)

    @app.post("/focus/complete")
    @role_required("student")
    def complete_focus_session():
        subject = request.form.get("subject", "").strip()
        minutes = request.form.get("minutes", type=int)
        if not subject or minutes is None or not 1 <= minutes <= 1440:
            flash("Enter a subject and a valid focus duration.", "error")
            return redirect(url_for("planner"))
        db.session.add(StudySession(user_id=current_user.id, studied_on=date.today(),
                                    minutes=minutes))
        db.session.commit()
        flash(f"{minutes}-minute focus session recorded.", "success")
        return redirect(url_for("planner"))

    @app.post("/planner/<int:task_id>/toggle")
    @role_required("student")
    def toggle_task(task_id):
        task = db.get_or_404(StudyTask, task_id)
        if task.user_id != current_user.id:
            abort(403)
        minutes = request.form.get("minutes", type=int)
        if not task.completed and minutes is not None:
            if not 1 <= minutes <= 1440:
                flash("Study time must be between 1 and 1440 minutes.", "error")
                return redirect(url_for("planner"))
            db.session.add(StudySession(user_id=current_user.id, task_id=task.id, minutes=minutes))
        task.completed = not task.completed
        db.session.commit()
        return redirect(url_for("planner"))

    @app.route("/usage", methods=["GET", "POST"])
    @role_required("student")
    def usage():
        if request.method == "POST":
            consent_action = request.form.get("consent_action")
            if consent_action in {"android_usage_tracking", "teacher_usage_access",
                                  "parent_usage_access"}:
                granted = request.form.get("granted") == "yes"
                record = ConsentRecord.query.filter_by(
                    student_id=current_user.id,
                    consent_type=consent_action,
                ).order_by(ConsentRecord.id.desc()).first()
                if not record:
                    record = ConsentRecord(student_id=current_user.id,
                                           consent_type=consent_action)
                record.granted = granted
                record.granted_at = utc_now() if granted else record.granted_at
                record.revoked_at = utc_now() if not granted else None
                record.details = "Consent managed from the EduConnect privacy settings."
                db.session.add(record)
                if consent_action == "android_usage_tracking" and not granted:
                    APIToken.query.filter_by(user_id=current_user.id).delete()
                    ScreenTimeDevice.query.filter_by(student_id=current_user.id).update({
                        "tracking_enabled": False,
                        "last_sync_status": "consent_revoked",
                        "updated_at": utc_now(),
                    })
                db.session.commit()
                flash("Usage-sharing consent updated.", "success")
                return redirect(url_for("usage"))

            platform = request.form.get("platform", "").strip()
            purpose = request.form.get("purpose", "").strip()
            category = request.form.get("category", "")
            recorded_on = request.form.get("recorded_on", "")
            minutes = request.form.get("minutes", type=int)
            try:
                parsed_date = date.fromisoformat(recorded_on)
                if not platform or not purpose or category not in {"academic", "recreational"} or not minutes or not 1 <= minutes <= 1440 or parsed_date > date.today():
                    raise ValueError
                db.session.add(UsageRecord(user_id=current_user.id, platform=platform, purpose=purpose,
                                           category=category, recorded_on=parsed_date, minutes=minutes))
                db.session.commit()
                flash("Your self-reported usage entry was saved privately.", "success")
                return redirect(url_for("usage"))
            except ValueError:
                flash("Check the platform, purpose, date, category and time (1 to 1440 minutes).", "error")
        entries = UsageRecord.query.filter_by(user_id=current_user.id).order_by(UsageRecord.recorded_on.desc(), UsageRecord.id.desc()).limit(20).all()
        synced_entries = ScreenTimeRecord.query.filter_by(student_id=current_user.id).order_by(
            ScreenTimeRecord.synced_at.desc(), ScreenTimeRecord.recorded_on.desc()).limit(20).all()
        consent = ConsentRecord.query.filter_by(student_id=current_user.id,
                                                consent_type="android_usage_tracking").order_by(
                                                    ConsentRecord.id.desc()).first()
        consent_types = {}
        for consent_type in ("android_usage_tracking", "teacher_usage_access",
                             "parent_usage_access"):
            consent_types[consent_type] = ConsentRecord.query.filter_by(
                student_id=current_user.id,
                consent_type=consent_type,
            ).order_by(ConsentRecord.id.desc()).first()
        screen_summary = screen_time_summary(current_user.id)
        return render_template("usage.html", entries=entries, synced_entries=synced_entries,
                               tracking_consent=consent, consent_types=consent_types,
                               screen_summary=screen_summary)

    @app.route("/reports", methods=["GET", "POST"])
    @role_required("student")
    def reports():
        if request.method == "POST":
            value = request.form.get("value", type=float)
            label = request.form.get("label", "").strip()
            record_date = request.form.get("record_date", "")
            try:
                parsed_date = date.fromisoformat(record_date)
                if value is None or value < 0 or value > 100 or not label or parsed_date > date.today():
                    raise ValueError
                db.session.add(AcademicRecord(user_id=current_user.id, value=value, label=label, record_date=parsed_date))
                db.session.commit()
                flash("Private academic record added.", "success")
                return redirect(url_for("reports"))
            except ValueError:
                flash("Enter a label, date and numeric result from 0 to 100.", "error")
        start = date.today() - timedelta(days=6)
        usage_rows = UsageRecord.query.filter(UsageRecord.user_id == current_user.id,
                              UsageRecord.recorded_on >= start,
                              UsageRecord.recorded_on <= date.today()).all()
        synced_usage_rows = ScreenTimeRecord.query.filter(
            ScreenTimeRecord.student_id == current_user.id,
            ScreenTimeRecord.recorded_on >= start,
            ScreenTimeRecord.recorded_on <= date.today(),
        ).all()
        tasks = StudyTask.query.filter(StudyTask.user_id == current_user.id, StudyTask.due_date >= start,
                           StudyTask.due_date <= date.today()).all()
        session_rows = db.session.query(StudySession.studied_on, func.coalesce(func.sum(StudySession.minutes), 0)).filter(
            StudySession.user_id == current_user.id,
            StudySession.studied_on >= start,
            StudySession.studied_on <= date.today(),
        ).group_by(StudySession.studied_on).all()
        study_minutes_by_day = {row[0]: row[1] for row in session_rows}
        daily_usage = {start + timedelta(days=offset): {"academic": 0, "recreational": 0} for offset in range(7)}
        for entry in usage_rows:
            daily_usage[entry.recorded_on][entry.category] += entry.minutes
        for entry in synced_usage_rows:
            bucket = "recreational" if entry.category in {"social_media", "entertainment"} else "academic"
            daily_usage[entry.recorded_on][bucket] += entry.minutes
        study_rows = db.session.query(StudyTask.due_date, func.count(StudyTask.id)).filter(
            StudyTask.user_id == current_user.id, StudyTask.completed.is_(True), StudyTask.due_date >= start
        ).group_by(StudyTask.due_date).all()
        completion_by_day = {row[0]: row[1] for row in study_rows}
        records = AcademicRecord.query.filter_by(user_id=current_user.id).order_by(AcademicRecord.record_date.desc()).all()
        week_start = datetime.combine(start, datetime.min.time())
        material_shared = StudyMaterial.query.filter(StudyMaterial.uploader_id == current_user.id,
                                                      StudyMaterial.created_at >= week_start).count()
        material_accessed = MaterialAccess.query.filter(MaterialAccess.user_id == current_user.id,
                                                         MaterialAccess.accessed_at >= week_start).count()
        discussion_participation = Discussion.query.filter(Discussion.author_id == current_user.id,
                                                            Discussion.created_at >= week_start).count()
        discussion_participation += Reply.query.filter(Reply.author_id == current_user.id,
                                                        Reply.created_at >= week_start).count()
        screen_summary = screen_time_summary(current_user.id)
        chart_data = {
            "labels": [day.strftime("%a") for day in daily_usage],
            "academic": [daily_usage[day]["academic"] for day in daily_usage],
            "recreational": [daily_usage[day]["recreational"] for day in daily_usage],
            "device_categories": screen_summary["daily_categories"],
            "study_minutes": [study_minutes_by_day.get(day, 0) for day in daily_usage],
            "completed": [completion_by_day.get(day, 0) for day in daily_usage],
            "pending": [sum(1 for task in tasks if task.due_date == day and not task.completed) for day in daily_usage],
            "academic_labels": [record.record_date.strftime("%b %d") for record in reversed(records)],
            "academic_values": [record.value for record in reversed(records)],
        }
        totals = {"academic": sum(row["academic"] for row in daily_usage.values()),
                  "recreational": sum(row["recreational"] for row in daily_usage.values()),
                  "device_today": screen_summary["today_total"],
                  "device_yesterday": screen_summary["yesterday_total"],
                  "device_weekly_average": screen_summary["weekly_average"],
                  "device_monthly_average": screen_summary["monthly_average"],
                  "study_minutes": sum(study_minutes_by_day.values()),
                  "completed": sum(task.completed for task in tasks), "tasks": len(tasks),
                  "material_shared": material_shared, "material_accessed": material_accessed,
                  "discussion_participation": discussion_participation}
        academic_results = AcademicResult.query.filter_by(
            student_id=current_user.id,
            published=True,
        ).join(Subject).order_by(AcademicResult.recorded_at.desc()).all()
        attendance_rows = Attendance.query.filter_by(student_id=current_user.id).all()
        attendance_percentage = (
            sum(1 for row in attendance_rows if row.present) / len(attendance_rows) * 100
            if attendance_rows else None
        )
        return render_template("reports.html", chart_data=chart_data, totals=totals,
                               records=records, academic_results=academic_results,
                               attendance_percentage=attendance_percentage,
                               screen_summary=screen_summary)

    @app.get("/reports/pdf")
    @login_required
    def pdf_report():
        target_id = request.args.get("student_id", type=int)
        if current_user.role == "student":
            student = current_user
        else:
            if not target_id:
                abort(400)
            student = db.session.get(User, target_id)
            if not student or student.role != "student":
                abort(404)
            if current_user.role == "teacher":
                course_ids = [course.id for course in
                              Course.query.filter_by(teacher_id=current_user.id).all()]
                authorized = Enrollment.query.filter(
                    Enrollment.course_id.in_(course_ids),
                    Enrollment.user_id == student.id,
                ).first() if course_ids else None
                consent = ConsentRecord.query.filter_by(
                    student_id=student.id,
                    consent_type="teacher_usage_access",
                    granted=True,
                ).first()
                if not authorized or not consent:
                    abort(403)
            elif current_user.role == "parent":
                relationship = ParentStudentRelationship.query.filter_by(
                    parent_id=current_user.id,
                    student_id=student.id,
                    status="approved",
                ).first()
                consent = ConsentRecord.query.filter_by(
                    student_id=student.id,
                    consent_type="parent_usage_access",
                    granted=True,
                ).first()
                if not relationship or not consent:
                    abort(403)
            else:
                abort(403)

        start = date.today() - timedelta(days=6)
        screen_rows = ScreenTimeRecord.query.filter(
            ScreenTimeRecord.student_id == student.id,
            ScreenTimeRecord.recorded_on >= start,
        ).all()
        study_minutes = db.session.query(func.coalesce(func.sum(StudySession.minutes), 0)).filter(
            StudySession.user_id == student.id,
            StudySession.studied_on >= start,
        ).scalar()
        submissions = AssignmentSubmission.query.join(Assignment).filter(
            AssignmentSubmission.student_id == student.id,
        ).all()
        submitted = sum(1 for submission in submissions
                        if submission.status in {"submitted", "graded"})
        quiz_results = QuizResult.query.filter_by(student_id=student.id).all()
        quiz_average = (sum(result.marks for result in quiz_results) /
                        len(quiz_results)) if quiz_results else None

        output = io.BytesIO()
        document = SimpleDocTemplate(output, pagesize=A4)
        styles = getSampleStyleSheet()
        story = [
            Paragraph("EduConnect Student Progress Report", styles["Title"]),
            Spacer(1, 12),
            Paragraph(f"<b>Student:</b> {student.name}", styles["BodyText"]),
            Paragraph(f"<b>Student ID:</b> {student.student_id or 'Unavailable'}", styles["BodyText"]),
            Paragraph(f"<b>Reporting period:</b> {start.isoformat()} to {date.today().isoformat()}",
                      styles["BodyText"]),
            Spacer(1, 12),
        ]
        if screen_rows:
            screen_total = sum(row.minutes for row in screen_rows)
            educational = sum(row.minutes for row in screen_rows
                              if row.category in {"educational", "productivity"})
            recreational = sum(row.minutes for row in screen_rows
                               if row.category in {"social_media", "entertainment"})
            story.append(Paragraph(
                f"<b>Synchronized screen time:</b> {screen_total} minutes; "
                f"educational/productivity {educational} minutes; "
                f"recreational {recreational} minutes.",
                styles["BodyText"],
            ))
            story.append(Paragraph(
                "Screen-time data is an observation and is not proof of academic performance.",
                styles["BodyText"],
            ))
        else:
            story.append(Paragraph(
                "<b>Screen-time data:</b> Unavailable or not authorized for this reporting period.",
                styles["BodyText"],
            ))
        story.append(Paragraph(f"<b>Completed focus/study minutes:</b> {study_minutes}",
                               styles["BodyText"]))
        story.append(Paragraph(
            f"<b>Assignments:</b> {submitted} submitted or graded out of {len(submissions)}.",
            styles["BodyText"],
        ))
        if quiz_average is not None:
            story.append(Paragraph(f"<b>Quiz average:</b> {quiz_average:.1f}",
                                   styles["BodyText"]))
        else:
            story.append(Paragraph("<b>Quiz average:</b> No recorded quiz results.",
                                   styles["BodyText"]))
        document.build(story)
        output.seek(0)
        return send_file(output, mimetype="application/pdf", as_attachment=True,
                         download_name=f"educonnect-{student.id}-report.pdf")

    @app.route("/teacher", methods=["GET", "POST"])
    @role_required("teacher")
    def teacher_dashboard():
        profile = TeacherProfile.query.filter_by(user_id=current_user.id).first()
        if profile and not profile.verified:
            abort(403)
        courses = Course.query.filter_by(teacher_id=current_user.id).order_by(Course.name).all()
        if request.method == "POST":
            action = request.form.get("action", "announcement")
            if action == "announcement":
                title = request.form.get("title", "").strip()
                body = request.form.get("body", "").strip()
                course_id = request.form.get("course_id", type=int)
                course = db.session.get(Course, course_id) if course_id else None
                if not course or not can_manage_course(course) or not title or not body:
                    flash("Choose one of your courses and complete the announcement fields.", "error")
                else:
                    db.session.add(Announcement(course_id=course.id, author_id=current_user.id, title=title, body=body))
                    db.session.commit()
                    flash("Announcement published to the course.", "success")
                return redirect(url_for("teacher_dashboard"))
            if action == "academic_result":
                student_id = request.form.get("student_id", type=int)
                subject_id = request.form.get("subject_id", type=int)
                term = request.form.get("term", "").strip()
                internal_marks = request.form.get("internal_marks", type=float)
                assignment_marks = request.form.get("assignment_marks", type=float)
                exam_marks = request.form.get("exam_marks", type=float)
                max_marks = request.form.get("max_marks", type=float) or 100
                subject = db.session.get(Subject, subject_id) if subject_id else None
                student = db.session.get(User, student_id) if student_id else None
                course = db.session.get(Course, subject.course_id) if subject else None
                enrolled = Enrollment.query.filter_by(course_id=course.id, user_id=student_id).first() if course and student else None
                marks = (internal_marks, assignment_marks, exam_marks)
                if (not subject or not student or not course or not can_manage_course(course)
                        or not enrolled or not term or any(mark is None or mark < 0 for mark in marks)
                        or max_marks <= 0 or sum(mark or 0 for mark in marks) > max_marks):
                    flash("Choose an assigned student and subject, then enter valid marks.", "error")
                else:
                    result = AcademicResult.query.filter_by(
                        student_id=student.id,
                        subject_id=subject.id,
                        term=term,
                    ).first()
                    if not result:
                        result = AcademicResult(
                            student_id=student.id,
                            subject_id=subject.id,
                            teacher_id=current_user.id,
                            term=term,
                        )
                        db.session.add(result)
                    result.internal_marks = internal_marks
                    result.assignment_marks = assignment_marks
                    result.exam_marks = exam_marks
                    result.max_marks = max_marks
                    result.published = True
                    add_notification(
                        student.id,
                        "New academic result published",
                        f"{subject.name} results for {term} are now available.",
                    )
                    db.session.commit()
                    flash("Academic result published.", "success")
                return redirect(url_for("teacher_dashboard"))
            if action == "attendance":
                student_id = request.form.get("student_id", type=int)
                course_id = request.form.get("course_id", type=int)
                attendance_date = request.form.get("attendance_date", "")
                present = request.form.get("present") == "yes"
                course = db.session.get(Course, course_id) if course_id else None
                student = db.session.get(User, student_id) if student_id else None
                try:
                    parsed_date = date.fromisoformat(attendance_date)
                    if parsed_date > date.today():
                        raise ValueError
                except ValueError:
                    parsed_date = None
                enrolled = Enrollment.query.filter_by(course_id=course_id, user_id=student_id).first() if course and student else None
                if not course or not student or not enrolled or not can_manage_course(course) or parsed_date is None:
                    flash("Choose a valid assigned student, course and date.", "error")
                else:
                    attendance = Attendance.query.filter_by(
                        student_id=student.id,
                        course_id=course.id,
                        attendance_date=parsed_date,
                    ).first()
                    if not attendance:
                        attendance = Attendance(
                            student_id=student.id,
                            course_id=course.id,
                            attendance_date=parsed_date,
                            recorded_by=current_user.id,
                        )
                        db.session.add(attendance)
                    attendance.present = present
                    db.session.commit()
                    flash("Attendance updated.", "success")
                return redirect(url_for("teacher_dashboard"))
        announcements = Announcement.query.filter(Announcement.author_id == current_user.id).order_by(Announcement.created_at.desc()).limit(8).all()
        questions = Discussion.query.filter_by(status="active").order_by(Discussion.created_at.desc()).limit(8).all()
        student_summaries = {}
        for course in courses:
            for enrollment in course.enrollments:
                student = enrollment.user
                consent = ConsentRecord.query.filter_by(
                    student_id=student.id,
                    consent_type="teacher_usage_access",
                    granted=True,
                ).first()
                screen_rows = ScreenTimeRecord.query.filter_by(
                    student_id=student.id).order_by(
                        ScreenTimeRecord.recorded_on.desc()).limit(7).all() if consent else []
                screen_summary = screen_time_summary(student.id) if consent else None
                study_minutes = db.session.query(func.coalesce(func.sum(StudySession.minutes), 0)).filter(
                    StudySession.user_id == student.id,
                    StudySession.studied_on >= date.today() - timedelta(days=6),
                ).scalar()
                student_summaries.setdefault(student.id, {
                    "student": student,
                    "screen_rows": screen_rows,
                    "screen_summary": screen_summary,
                    "study_minutes": study_minutes,
                })
        course_ids = [course.id for course in courses]
        subjects = Subject.query.filter(Subject.course_id.in_(course_ids)).order_by(
            Subject.name,
        ).all() if course_ids else []
        academic_results = AcademicResult.query.join(Subject).filter(
            Subject.course_id.in_(course_ids),
        ).order_by(AcademicResult.recorded_at.desc()).all() if course_ids else []
        attendance_rows = Attendance.query.filter(
            Attendance.course_id.in_(course_ids),
        ).order_by(Attendance.attendance_date.desc()).limit(20).all() if course_ids else []
        return render_template("teacher.html", courses=courses, announcements=announcements,
                               discussions=questions, student_summaries=student_summaries,
                               subjects=subjects, academic_results=academic_results,
                               attendance_rows=attendance_rows)

    @app.get("/teacher/students/<int:student_id>/screen-time")
    @role_required("teacher")
    def teacher_student_screen_time(student_id):
        profile = TeacherProfile.query.filter_by(user_id=current_user.id).first()
        if profile and not profile.verified:
            abort(403)
        student = db.session.get(User, student_id)
        if not student or student.role != "student":
            abort(404)
        if not can_view_student_screen_time(current_user, student_id):
            abort(403)
        screen_summary = screen_time_summary(student_id)
        return render_template(
            "student_screen_time.html",
            student=student,
            screen_summary=screen_summary,
            academic_results=AcademicResult.query.filter_by(
                student_id=student_id,
                published=True,
            ).join(Subject).order_by(AcademicResult.recorded_at.desc()).all(),
        )

    @app.route("/assignments", methods=["GET", "POST"])
    @login_required
    def assignments():
        if request.method == "POST":
            if current_user.role != "teacher":
                abort(403)
            action = request.form.get("action")
            course_id = request.form.get("course_id", type=int)
            course = db.session.get(Course, course_id) if course_id else None
            if not course or not can_manage_course(course):
                abort(403)

            if action == "create":
                title = request.form.get("title", "").strip()
                instructions = request.form.get("instructions", "").strip()
                due_date = request.form.get("due_date", "")
                max_marks = request.form.get("max_marks", type=float)
                try:
                    parsed_due_date = date.fromisoformat(due_date)
                    if not title or max_marks is None or max_marks <= 0:
                        raise ValueError
                except ValueError:
                    flash("Enter a valid title, due date and maximum mark.", "error")
                    return redirect(url_for("assignments"))

                assignment = Assignment(course_id=course.id, teacher_id=current_user.id,
                                        title=title, instructions=instructions,
                                        due_date=parsed_due_date, max_marks=max_marks)
                db.session.add(assignment)
                db.session.flush()
                for enrollment in Enrollment.query.filter_by(course_id=course.id).all():
                    db.session.add(AssignmentSubmission(assignment_id=assignment.id,
                                                        student_id=enrollment.user_id,
                                                        status="pending"))
                db.session.commit()
                flash("Assignment created for enrolled students.", "success")
                return redirect(url_for("assignments"))

            if action == "grade":
                submission = db.session.get(AssignmentSubmission,
                                            request.form.get("submission_id", type=int))
                marks = request.form.get("marks", type=float)
                feedback = request.form.get("feedback", "").strip()
                if not submission:
                    abort(404)
                assignment = db.session.get(Assignment, submission.assignment_id)
                managed_course = db.session.get(Course, assignment.course_id)
                if not can_manage_course(managed_course):
                    abort(403)
                if marks is None or marks < 0 or marks > assignment.max_marks:
                    flash("Enter marks within the assignment maximum.", "error")
                    return redirect(url_for("assignments"))
                submission.marks = marks
                submission.feedback = feedback
                db.session.commit()
                flash("Submission marks saved.", "success")
                return redirect(url_for("assignments"))

        if current_user.role == "student":
            course_ids = [enrollment.course_id for enrollment in current_user.enrollments]
            submissions = AssignmentSubmission.query.join(Assignment).filter(
                Assignment.course_id.in_(course_ids),
                AssignmentSubmission.student_id == current_user.id,
            ).order_by(Assignment.due_date).all() if course_ids else []
            quizzes = Quiz.query.filter(Quiz.course_id.in_(course_ids)).order_by(
                Quiz.quiz_date.desc()).all() if course_ids else []
            quiz_results = {result.quiz_id: result for result in
                            QuizResult.query.filter_by(student_id=current_user.id).all()}
            return render_template("assignments.html", submissions=submissions,
                                   quizzes=quizzes, quiz_results=quiz_results)

        if current_user.role == "teacher":
            courses = Course.query.filter_by(teacher_id=current_user.id).order_by(Course.name).all()
            course_ids = [course.id for course in courses]
            assignments = Assignment.query.filter(Assignment.course_id.in_(course_ids)).order_by(
                Assignment.due_date.desc()).all() if course_ids else []
            submissions = AssignmentSubmission.query.join(Assignment).filter(
                Assignment.course_id.in_(course_ids)).order_by(
                    AssignmentSubmission.submitted_at.desc()).all() if course_ids else []
            quizzes = Quiz.query.filter(Quiz.course_id.in_(course_ids)).order_by(
                Quiz.quiz_date.desc()).all() if course_ids else []
            quiz_results = QuizResult.query.join(Quiz).filter(
                Quiz.course_id.in_(course_ids)).all() if course_ids else []
            return render_template("assignments.html", courses=courses,
                                   assignments=assignments, submissions=submissions,
                                   quizzes=quizzes, quiz_results=quiz_results)

        abort(403)

    @app.post("/assignments/<int:submission_id>/submit")
    @role_required("student")
    def submit_assignment(submission_id):
        submission = db.session.get(AssignmentSubmission, submission_id)
        if not submission or submission.student_id != current_user.id:
            abort(403)
        submission.submitted_at = utc_now()
        submission.status = "submitted"
        db.session.commit()
        flash("Assignment marked as submitted.", "success")
        return redirect(url_for("assignments"))

    @app.post("/quizzes")
    @role_required("teacher")
    def create_quiz():
        course_id = request.form.get("course_id", type=int)
        course = db.session.get(Course, course_id) if course_id else None
        if not course or not can_manage_course(course):
            abort(403)
        title = request.form.get("title", "").strip()
        quiz_date = request.form.get("quiz_date", "")
        max_marks = request.form.get("max_marks", type=float)
        try:
            parsed_quiz_date = date.fromisoformat(quiz_date)
            if not title or max_marks is None or max_marks <= 0:
                raise ValueError
        except ValueError:
            flash("Enter a valid quiz title, date and maximum mark.", "error")
            return redirect(url_for("assignments"))
        db.session.add(Quiz(course_id=course.id, teacher_id=current_user.id, title=title,
                            quiz_date=parsed_quiz_date, max_marks=max_marks))
        db.session.commit()
        flash("Quiz created.", "success")
        return redirect(url_for("assignments"))

    @app.post("/quizzes/<int:quiz_id>/result")
    @role_required("teacher")
    def record_quiz_result(quiz_id):
        quiz = db.session.get(Quiz, quiz_id)
        if not quiz:
            abort(404)
        course = db.session.get(Course, quiz.course_id)
        if not can_manage_course(course):
            abort(403)
        student_id = request.form.get("student_id", type=int)
        marks = request.form.get("marks", type=float)
        enrolled = Enrollment.query.filter_by(course_id=course.id, user_id=student_id).first()
        if not enrolled or marks is None or marks < 0 or marks > quiz.max_marks:
            flash("Choose an enrolled student and valid marks.", "error")
            return redirect(url_for("assignments"))
        result = QuizResult.query.filter_by(quiz_id=quiz.id, student_id=student_id).first()
        if not result:
            result = QuizResult(quiz_id=quiz.id, student_id=student_id,
                                recorded_by=current_user.id)
            db.session.add(result)
        result.marks = marks
        result.recorded_by = current_user.id
        result.recorded_at = utc_now()
        db.session.commit()
        flash("Quiz result saved.", "success")
        return redirect(url_for("assignments"))

    @app.route("/admin", methods=["GET", "POST"])
    @role_required("admin")
    def admin_dashboard():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "verify_teacher":
                user = db.session.get(User, request.form.get("user_id", type=int))
                profile = TeacherProfile.query.filter_by(user_id=user.id).first() if user else None
                if profile:
                    profile.verified = True
                    profile.verified_at = utc_now()
                    db.session.add(AuditLog(actor_id=current_user.id, subject_user_id=user.id,
                                            action="teacher_verified"))
                    db.session.commit()
                    flash("Teacher account verified.", "success")
            elif action == "course":
                name = request.form.get("name", "").strip()
                code = request.form.get("code", "").strip().upper()
                description = request.form.get("description", "").strip()
                teacher_id = request.form.get("teacher_id", type=int)
                teacher = db.session.get(User, teacher_id) if teacher_id else None
                if not name or not code or Course.query.filter_by(code=code).first():
                    flash("Course name and a unique course code are required.", "error")
                else:
                    db.session.add(Course(name=name, code=code, description=description,
                                          teacher_id=teacher.id if teacher and teacher.role == "teacher" else None))
                    db.session.commit()
                    flash("Course created.", "success")
            elif action == "assign":
                course = db.session.get(Course, request.form.get("course_id", type=int))
                teacher = db.session.get(User, request.form.get("teacher_id", type=int))
                if not course or (teacher and teacher.role != "teacher"):
                    flash("Choose a valid course and teacher.", "error")
                else:
                    course.teacher_id = teacher.id if teacher else None
                    db.session.commit()
                    flash("Course assignment updated.", "success")
            elif action == "user":
                user = db.session.get(User, request.form.get("user_id", type=int))
                role = request.form.get("role")
                if not user or role not in {"student", "teacher", "parent", "admin"} or user.id == current_user.id:
                    flash("That account change is not allowed.", "error")
                else:
                    user.role = role
                    user.active = request.form.get("active") == "yes"
                    db.session.commit()
                    flash("Account settings updated.", "success")
            elif action == "delete_user":
                user = db.session.get(User, request.form.get("user_id", type=int))
                if not user or user.id == current_user.id:
                    flash("That account cannot be deleted.", "error")
                else:
                    db.session.delete(user)
                    db.session.commit()
                    flash("Account deleted.", "success")
            elif action == "subject":
                course = db.session.get(Course, request.form.get("course_id", type=int))
                name = request.form.get("name", "").strip()
                code = request.form.get("code", "").strip().upper()
                if not course or not name or not code or Subject.query.filter_by(
                        course_id=course.id, code=code).first():
                    flash("Choose a course and enter a unique subject code.", "error")
                else:
                    db.session.add(Subject(course_id=course.id, name=name, code=code))
                    db.session.commit()
                    flash("Subject added.", "success")
            elif action == "screen_limit":
                student_id = request.form.get("student_id", type=int)
                daily_limit = request.form.get("daily_limit", type=int)
                student = db.session.get(User, student_id) if student_id else None
                if not daily_limit or daily_limit < 1 or daily_limit > 1440:
                    flash("Enter a daily limit between 1 and 1440 minutes.", "error")
                elif student_id and (not student or student.role != "student"):
                    flash("Choose a valid student for the individual limit.", "error")
                else:
                    limit = ScreenTimeLimit.query.filter_by(student_id=student.id if student else None).first()
                    if not limit:
                        limit = ScreenTimeLimit(
                            student_id=student.id if student else None,
                            daily_social_media_minutes=daily_limit,
                            updated_by=current_user.id,
                        )
                        db.session.add(limit)
                    else:
                        limit.daily_social_media_minutes = daily_limit
                        limit.updated_at = utc_now()
                        limit.updated_by = current_user.id
                    db.session.commit()
                    flash("Screen-time limit updated.", "success")
            elif action == "moderate":
                report = db.session.get(Report, request.form.get("report_id", type=int))
                if report:
                    discussion = db.session.get(Discussion, report.content_id) if report.content_type == "discussion" else None
                    if request.form.get("decision") == "remove" and discussion:
                        discussion.status = "removed"
                    else:
                        if discussion and discussion.status == "reported":
                            discussion.status = "active"
                    report.status = "resolved"
                    db.session.commit()
                    flash("Moderation decision saved.", "success")
            return redirect(url_for("admin_dashboard"))
        users = User.query.order_by(User.created_at.desc()).all()
        teachers = User.query.filter_by(role="teacher", active=True).order_by(User.name).all()
        courses = Course.query.order_by(Course.name).all()
        materials = StudyMaterial.query.order_by(StudyMaterial.created_at.desc()).all()
        reports = Report.query.filter_by(status="open").order_by(Report.created_at.desc()).all()
        stats = {"users": User.query.count(), "courses": Course.query.count(),
                 "materials": StudyMaterial.query.count(), "discussions": Discussion.query.count()}
        pending_teacher_profiles = TeacherProfile.query.filter_by(verified=False).all()
        subjects = Subject.query.order_by(Subject.name).all()
        students = User.query.filter_by(role="student", active=True).order_by(User.name).all()
        screen_limits = ScreenTimeLimit.query.order_by(
            ScreenTimeLimit.updated_at.desc(),
        ).all()
        return render_template("admin.html", users=users, teachers=teachers, courses=courses,
                       materials=materials, reports=reports, stats=stats,
                       pending_teacher_profiles=pending_teacher_profiles,
                       subjects=subjects, students=students, screen_limits=screen_limits)


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")