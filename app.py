"""SafeRoute – Women and Student Safety Route Analyzer Flask Application."""

import os
import re
import secrets
import sys
from functools import wraps
from urllib.parse import urlparse

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    db_readonly,
    db_session,
    fetch_reports,
    get_categories,
    has_admin_account,
    init_db,
)
from services import (
    ExternalServiceError,
    fetch_emergency_facilities,
    fetch_routes,
    geocode_location,
    reverse_geocode,
)

load_dotenv()

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME_REGEX = re.compile(r"^[a-zA-Z0-9_]{3,30}$")


def _load_or_create_secret_key(base_dir):
    """Load FLASK_SECRET_KEY from environment or persist a generated local key outside source code."""
    env_key = os.environ.get("FLASK_SECRET_KEY", "").strip()
    if env_key:
        return env_key

    key_file = os.path.join(base_dir, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as fh:
            saved = fh.read().strip()
            if saved:
                return saved

    generated = secrets.token_hex(32)
    with open(key_file, "w", encoding="utf-8") as fh:
        fh.write(generated)
    return generated


def create_app():
    """Application factory for SafeRoute."""
    app = Flask(__name__)
    base_dir = os.path.dirname(os.path.abspath(__file__))

    app.config["SECRET_KEY"] = _load_or_create_secret_key(base_dir)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["WTF_CSRF_TIME_LIMIT"] = 7200

    csrf = CSRFProtect(app)
    init_db()

    @app.before_request
    def load_current_user():
        g.user = None
        user_id = session.get("user_id")
        if user_id is not None:
            with db_readonly() as conn:
                row = conn.execute(
                    """
                    SELECT id, full_name, username, email, role, last_login_at, created_at
                    FROM users
                    WHERE id = ?
                    """,
                    (user_id,),
                ).fetchone()
            if row:
                g.user = dict(row)
            else:
                session.clear()

    @app.context_processor
    def inject_globals():
        return {
            "current_user": g.user,
            "categories": get_categories(),
            "needs_admin_setup": not has_admin_account(),
        }

    def is_safe_redirect(target):
        if not target:
            return False
        parsed = urlparse(target)
        return not parsed.scheme and not parsed.netloc and target.startswith("/") and not target.startswith("//")

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required. Please log in first."}), 401
                flash("Please log in to access this page.", "warning")
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)

        return wrapped

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Administrator authentication required."}), 401
                flash("Please log in with an administrator account.", "warning")
                return redirect(url_for("login", next=request.path))
            if g.user.get("role") != "admin":
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Administrator access is required for this action."}), 403
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    def _parse_float(value, field_name, min_val, max_val, required=True):
        if value is None or str(value).strip() == "":
            if required:
                raise ValueError(f"{field_name} is required.")
            return None
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} must be a valid number.") from exc
        if not (min_val <= num <= max_val):
            raise ValueError(f"{field_name} must be between {min_val} and {max_val}.")
        return num

    def _validate_report_payload(data):
        location_name = (data.get("location_name") or "").strip()
        category = (data.get("category") or "").strip()
        description = (data.get("description") or "").strip()

        if len(location_name) < 3 or len(location_name) > 200:
            raise ValueError("Location must be between 3 and 200 characters.")

        valid_slugs = {c["slug"] for c in get_categories()}
        if category not in valid_slugs:
            raise ValueError("Please select a valid report category.")

        if len(description) < 10 or len(description) > 1000:
            raise ValueError("Description must be between 10 and 1000 characters.")

        lat = _parse_float(data.get("latitude"), "Latitude", -90.0, 90.0, required=False)
        lon = _parse_float(data.get("longitude"), "Longitude", -180.0, 180.0, required=False)

        if (lat is None) != (lon is None):
            raise ValueError("Please provide both latitude and longitude, or leave both blank.")

        # If coordinates were not supplied, attempt to geocode the location text
        if lat is None and lon is None:
            try:
                matches = geocode_location(location_name, limit=1)
                if matches:
                    lat = matches[0]["lat"]
                    lon = matches[0]["lon"]
            except ExternalServiceError:
                pass

        return {
            "location_name": location_name,
            "category": category,
            "description": description,
            "latitude": lat,
            "longitude": lon,
        }

    # ------------------------------------------------------------------
    # Page Routes
    # ------------------------------------------------------------------

    @app.route("/")
    def home():
        reports = fetch_reports()
        return render_template("index.html", initial_reports=reports)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if g.user is not None:
            return redirect(url_for("home"))

        form_data = {}
        if request.method == "POST":
            full_name = (request.form.get("full_name") or "").strip()
            username = (request.form.get("username") or "").strip().lower()
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            form_data = {"full_name": full_name, "username": username, "email": email}
            errors = []

            if len(full_name) < 2 or len(full_name) > 80:
                errors.append("Full name must be between 2 and 80 characters.")
            if not USERNAME_REGEX.match(username):
                errors.append("Username must be 3-30 characters using only letters, numbers, or underscores.")
            if not EMAIL_REGEX.match(email):
                errors.append("Please enter a valid email address.")
            if len(password) < 8:
                errors.append("Password must be at least 8 characters long.")
            if password != confirm_password:
                errors.append("Passwords do not match.")

            if not errors:
                with db_readonly() as conn:
                    existing = conn.execute(
                        "SELECT username, email FROM users WHERE username = ? OR email = ?",
                        (username, email),
                    ).fetchone()
                if existing:
                    if existing["username"] == username:
                        errors.append("This username is already taken.")
                    if existing["email"] == email:
                        errors.append("An account with this email already exists.")

            if errors:
                for err in errors:
                    flash(err, "error")
                return render_template("register.html", form_data=form_data), 400

            with db_session() as conn:
                conn.execute(
                    """
                    INSERT INTO users (full_name, username, email, password_hash, role)
                    VALUES (?, ?, ?, ?, 'user')
                    """,
                    (full_name, username, email, generate_password_hash(password)),
                )

            flash("Registration successful! You can now log in to SafeRoute.", "success")
            return redirect(url_for("login"))

        return render_template("register.html", form_data=form_data)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user is not None:
            return redirect(url_for("home"))

        identifier = ""
        if request.method == "POST":
            identifier = (request.form.get("identifier") or "").strip().lower()
            password = request.form.get("password") or ""
            next_url = request.form.get("next") or request.args.get("next") or ""

            if not identifier or not password:
                flash("Please enter both your email/username and password.", "error")
                return render_template("login.html", identifier=identifier), 400

            with db_readonly() as conn:
                user = conn.execute(
                    """
                    SELECT id, full_name, username, email, password_hash, role
                    FROM users
                    WHERE lower(email) = ? OR lower(username) = ?
                    """,
                    (identifier, identifier),
                ).fetchone()

            client_ip = request.remote_addr or ""
            if user is None or not check_password_hash(user["password_hash"], password):
                with db_session() as conn:
                    conn.execute(
                        """
                        INSERT INTO login_history (user_id, identifier, success, ip_address)
                        VALUES (?, ?, 0, ?)
                        """,
                        (user["id"] if user else None, identifier[:120], client_ip),
                    )
                flash("Invalid email/username or password.", "error")
                return render_template("login.html", identifier=identifier), 401

            with db_session() as conn:
                conn.execute(
                    "UPDATE users SET last_login_at = datetime('now') WHERE id = ?",
                    (user["id"],),
                )
                conn.execute(
                    """
                    INSERT INTO login_history (user_id, identifier, success, ip_address)
                    VALUES (?, ?, 1, ?)
                    """,
                    (user["id"], identifier[:120], client_ip),
                )

            session.clear()
            session["user_id"] = user["id"]
            session["role"] = user["role"]
            session.permanent = False

            flash(f"Welcome back, {user['full_name']}!", "success")
            if is_safe_redirect(next_url):
                return redirect(next_url)
            if user["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            return redirect(url_for("home"))

        return render_template("login.html", identifier=identifier)

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("You have been logged out securely.", "info")
        return redirect(url_for("home"))

    @app.route("/admin-setup", methods=["GET", "POST"])
    def admin_setup():
        """One-time setup page to create the first administrator when none exists."""
        if has_admin_account():
            flash("An administrator account already exists. Please log in.", "info")
            return redirect(url_for("login"))

        form_data = {}
        if request.method == "POST":
            full_name = (request.form.get("full_name") or "").strip()
            username = (request.form.get("username") or "").strip().lower()
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            form_data = {"full_name": full_name, "username": username, "email": email}
            errors = []

            if len(full_name) < 2 or len(full_name) > 80:
                errors.append("Full name must be between 2 and 80 characters.")
            if not USERNAME_REGEX.match(username):
                errors.append("Username must be 3-30 alphanumeric/underscore characters.")
            if not EMAIL_REGEX.match(email):
                errors.append("Please enter a valid email address.")
            if len(password) < 8:
                errors.append("Password must be at least 8 characters long.")
            if password != confirm_password:
                errors.append("Passwords do not match.")

            if not errors:
                with db_readonly() as conn:
                    existing = conn.execute(
                        "SELECT id FROM users WHERE username = ? OR email = ?",
                        (username, email),
                    ).fetchone()
                if existing:
                    errors.append("Username or email is already registered.")

            if errors:
                for err in errors:
                    flash(err, "error")
                return render_template("admin_setup.html", form_data=form_data), 400

            with db_session() as conn:
                conn.execute(
                    """
                    INSERT INTO users (full_name, username, email, password_hash, role)
                    VALUES (?, ?, ?, ?, 'admin')
                    """,
                    (full_name, username, email, generate_password_hash(password)),
                )

            flash("Initial administrator account created. Please log in.", "success")
            return redirect(url_for("login"))

        return render_template("admin_setup.html", form_data=form_data)

    @app.route("/my-reports")
    @login_required
    def my_reports():
        user_reports = fetch_reports(user_id=g.user["id"])
        with db_readonly() as conn:
            recent_logins = conn.execute(
                """
                SELECT success, ip_address, created_at
                FROM login_history
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT 5
                """,
                (g.user["id"],),
            ).fetchall()
        return render_template(
            "my_reports.html",
            reports=user_reports,
            recent_logins=[dict(r) for r in recent_logins],
        )

    @app.route("/report", methods=["GET", "POST"])
    @login_required
    def submit_report_page():
        if request.method == "POST":
            try:
                cleaned = _validate_report_payload(request.form)
            except ValueError as exc:
                flash(str(exc), "error")
                return render_template("report_form.html", form_data=request.form), 400

            with db_session() as conn:
                conn.execute(
                    """
                    INSERT INTO safety_reports
                        (user_id, location_name, category_slug, description, latitude, longitude)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        g.user["id"],
                        cleaned["location_name"],
                        cleaned["category"],
                        cleaned["description"],
                        cleaned["latitude"],
                        cleaned["longitude"],
                    ),
                )
            flash("Thank you! Your community safety report has been recorded.", "success")
            return redirect(url_for("my_reports"))

        return render_template("report_form.html", form_data={})

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        category_filter = (request.args.get("category") or "all").strip()
        status_filter = (request.args.get("status") or "all").strip()
        search_query = (request.args.get("q") or "").strip()

        all_reports = fetch_reports()
        filtered_reports = fetch_reports(
            category=category_filter,
            status=status_filter,
            search=search_query,
        )

        with db_readonly() as conn:
            total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            category_counts_rows = conn.execute(
                """
                SELECT c.slug, c.label, c.marker_color, COUNT(r.id) AS count
                FROM report_categories c
                LEFT JOIN safety_reports r ON r.category_slug = c.slug
                GROUP BY c.slug
                ORDER BY c.rowid
                """
            ).fetchall()

        return render_template(
            "admin.html",
            reports=filtered_reports,
            total_reports=len(all_reports),
            filtered_count=len(filtered_reports),
            total_users=total_users,
            category_counts=[dict(row) for row in category_counts_rows],
            selected_category=category_filter,
            selected_status=status_filter,
            search_query=search_query,
        )

    @app.route("/admin/reports/<int:report_id>/delete", methods=["POST"])
    @admin_required
    def admin_delete_report_form(report_id):
        with db_session() as conn:
            cursor = conn.execute("DELETE FROM safety_reports WHERE id = ?", (report_id,))
        if cursor.rowcount == 0:
            flash("Report not found or already deleted.", "warning")
        else:
            flash(f"Report #{report_id} deleted successfully.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/reports/<int:report_id>/status", methods=["POST"])
    @admin_required
    def admin_update_report_status_form(report_id):
        new_status = (request.form.get("status") or "").strip()
        if new_status not in ("active", "reviewed", "resolved"):
            flash("Invalid report status.", "error")
            return redirect(url_for("admin_dashboard"))

        with db_session() as conn:
            cursor = conn.execute(
                "UPDATE safety_reports SET status = ? WHERE id = ?",
                (new_status, report_id),
            )
        if cursor.rowcount == 0:
            flash("Report not found.", "warning")
        else:
            flash(f"Report #{report_id} marked as {new_status}.", "success")
        return redirect(url_for("admin_dashboard"))

    # ------------------------------------------------------------------
    # JSON API Routes
    # ------------------------------------------------------------------

    @app.route("/api/geocode")
    def api_geocode():
        query = request.args.get("q", "")
        try:
            limit = int(request.args.get("limit", 5))
        except ValueError:
            limit = 5
        limit = max(1, min(limit, 8))

        try:
            results = geocode_location(query, limit=limit)
            return jsonify({"results": results})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalServiceError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/reverse-geocode")
    def api_reverse_geocode():
        try:
            lat = _parse_float(request.args.get("lat"), "Latitude", -90.0, 90.0)
            lon = _parse_float(request.args.get("lon"), "Longitude", -180.0, 180.0)
            result = reverse_geocode(lat, lon)
            return jsonify(result)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalServiceError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/routes")
    def api_routes():
        try:
            start_lat = _parse_float(request.args.get("start_lat"), "Start latitude", -90.0, 90.0)
            start_lon = _parse_float(request.args.get("start_lon"), "Start longitude", -180.0, 180.0)
            end_lat = _parse_float(request.args.get("end_lat"), "Destination latitude", -90.0, 90.0)
            end_lon = _parse_float(request.args.get("end_lon"), "Destination longitude", -180.0, 180.0)
            mode = (request.args.get("mode") or "driving").strip().lower()
            if mode not in ("driving", "walking", "cycling"):
                return jsonify({"error": "Invalid travel mode. Choose driving, walking, or cycling."}), 400

            active_reports = fetch_reports(status="active")
            routes = fetch_routes(
                start_lat,
                start_lon,
                end_lat,
                end_lon,
                mode=mode,
                reports=active_reports,
            )
            return jsonify({"routes": routes})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalServiceError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/facilities")
    def api_facilities():
        try:
            lat = _parse_float(request.args.get("lat"), "Latitude", -90.0, 90.0)
            lon = _parse_float(request.args.get("lon"), "Longitude", -180.0, 180.0)
            radius = int(request.args.get("radius", 3000))
            facilities = fetch_emergency_facilities(lat, lon, radius_meters=radius)
            return jsonify(
                {
                    "facilities": facilities,
                    "source": "OpenStreetMap Overpass API",
                    "radius_meters": max(500, min(radius, 10000)),
                }
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ExternalServiceError as exc:
            return jsonify({"error": str(exc)}), exc.status_code

    @app.route("/api/reports", methods=["GET", "POST"])
    def api_reports():
        if request.method == "GET":
            category = (request.args.get("category") or "all").strip()
            status = (request.args.get("status") or "all").strip()
            search = (request.args.get("search") or "").strip()
            reports = fetch_reports(category=category, status=status, search=search)
            return jsonify({"reports": reports, "total": len(reports)})

        if g.user is None:
            return jsonify({"error": "Please log in before submitting a community safety report."}), 401

        payload = request.get_json(silent=True) or {}
        try:
            cleaned = _validate_report_payload(payload)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        with db_session() as conn:
            cursor = conn.execute(
                """
                INSERT INTO safety_reports
                    (user_id, location_name, category_slug, description, latitude, longitude)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    g.user["id"],
                    cleaned["location_name"],
                    cleaned["category"],
                    cleaned["description"],
                    cleaned["latitude"],
                    cleaned["longitude"],
                ),
            )
            new_id = cursor.lastrowid

        created = next((r for r in fetch_reports() if r["id"] == new_id), None)
        return jsonify({"message": "Safety report submitted.", "report": created}), 201

    @app.route("/api/reports/<int:report_id>", methods=["DELETE"])
    @login_required
    def api_delete_report(report_id):
        with db_readonly() as conn:
            existing = conn.execute(
                "SELECT id, user_id FROM safety_reports WHERE id = ?",
                (report_id,),
            ).fetchone()
        if existing is None:
            return jsonify({"error": "Report not found."}), 404

        if g.user["role"] != "admin" and existing["user_id"] != g.user["id"]:
            return jsonify({"error": "You can only delete your own reports."}), 403

        with db_session() as conn:
            conn.execute("DELETE FROM safety_reports WHERE id = ?", (report_id,))

        return jsonify({"message": f"Report #{report_id} deleted."})

    @app.route("/api/admin/reports", methods=["GET"])
    @admin_required
    def api_admin_reports():
        category = (request.args.get("category") or "all").strip()
        status = (request.args.get("status") or "all").strip()
        search = (request.args.get("search") or "").strip()
        reports = fetch_reports(category=category, status=status, search=search)
        return jsonify({"reports": reports, "total": len(reports)})

    @app.route("/api/admin/reports/<int:report_id>", methods=["PATCH", "DELETE"])
    @admin_required
    def api_admin_report_detail(report_id):
        if request.method == "DELETE":
            with db_session() as conn:
                cursor = conn.execute("DELETE FROM safety_reports WHERE id = ?", (report_id,))
            if cursor.rowcount == 0:
                return jsonify({"error": "Report not found."}), 404
            return jsonify({"message": f"Report #{report_id} deleted."})

        payload = request.get_json(silent=True) or {}
        new_status = (payload.get("status") or "").strip()
        if new_status not in ("active", "reviewed", "resolved"):
            return jsonify({"error": "Status must be active, reviewed, or resolved."}), 400

        with db_session() as conn:
            cursor = conn.execute(
                "UPDATE safety_reports SET status = ? WHERE id = ?",
                (new_status, report_id),
            )
        if cursor.rowcount == 0:
            return jsonify({"error": "Report not found."}), 404
        return jsonify({"message": f"Report #{report_id} updated to {new_status}."})

    # ------------------------------------------------------------------
    # Error Handlers
    # ------------------------------------------------------------------

    @app.errorhandler(CSRFError)
    def handle_csrf_error(err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Session security token expired or invalid. Please refresh the page."}), 400
        flash("Security token expired. Please submit the form again.", "error")
        return redirect(request.referrer or url_for("home"))

    @app.errorhandler(403)
    def handle_forbidden(_err):
        return render_template("error.html", code=403, title="Access Denied", message="Administrator privileges are required to view this page."), 403

    @app.errorhandler(404)
    def handle_not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "API endpoint not found."}), 404
        return render_template("error.html", code=404, title="Page Not Found", message="The page you requested could not be found."), 404

    return app


app = create_app()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "init-admin":
        import getpass

        init_db()
        print("Create SafeRoute Administrator Account")
        full_name = input("Full name: ").strip() or "SafeRoute Admin"
        username = input("Username: ").strip().lower()
        email = input("Email: ").strip().lower()
        password = getpass.getpass("Password (min 8 chars): ")

        if not USERNAME_REGEX.match(username) or not EMAIL_REGEX.match(email) or len(password) < 8:
            print("Invalid username, email, or password (min 8 chars).")
            sys.exit(1)

        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO users (full_name, username, email, password_hash, role)
                VALUES (?, ?, ?, ?, 'admin')
                """,
                (full_name, username, email, generate_password_hash(password)),
            )
        print(f"Administrator '{username}' created successfully.")
    else:
        port = int(os.environ.get("PORT", "5000"))
        debug_mode = os.environ.get("FLASK_DEBUG", "true").lower() == "true"
        app.run(host="0.0.0.0", port=port, debug=False)