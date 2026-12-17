"""SQLite database helpers and schema initialization for SafeRoute."""

import os
import sqlite3
from contextlib import contextmanager
from werkzeug.security import generate_password_hash

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saferoute.db")

REPORT_CATEGORIES = [
    (
        "poorly_lit",
        "Poorly Lit Street",
        "Broken streetlamps, dark alleys, or inadequate nighttime visibility.",
        "#d97706",
    ),
    (
        "unsafe_location",
        "Unsafe Location",
        "Areas with recurring safety incidents, blind spots, or unsafe surroundings.",
        "#dc2626",
    ),
    (
        "harassment_concern",
        "Harassment / Suspicious Activity",
        "Unwanted attention, loitering, or suspicious behavior reported by travelers.",
        "#9333ea",
    ),
    (
        "isolated_area",
        "Isolated / Deserted Area",
        "Low foot traffic, unmonitored shortcuts, or lack of nearby help.",
        "#0284c7",
    ),
    (
        "other",
        "Other Safety Concern",
        "Broken sidewalks, obstructed pathways, or other travel safety hazards.",
        "#475569",
    ),
]


def get_db_path():
    """Return the configured SQLite database file path."""
    return os.environ.get("SAFEROUTE_DB_PATH", DEFAULT_DB_PATH)


def get_connection():
    """Create a configured SQLite connection with row dict access and foreign keys."""
    conn = sqlite3.connect(get_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session():
    """Context manager yielding a SQLite connection that commits or rolls back."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def db_readonly():
    """Context manager yielding a read-only SQLite connection that always closes."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    """Create database tables and seed reference categories automatically on startup."""
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                username TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
                last_login_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS login_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                identifier TEXT NOT NULL,
                success INTEGER NOT NULL CHECK (success IN (0, 1)),
                ip_address TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS report_categories (
                slug TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                description TEXT NOT NULL,
                marker_color TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS safety_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                location_name TEXT NOT NULL,
                category_slug TEXT NOT NULL,
                description TEXT NOT NULL,
                latitude REAL,
                longitude REAL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'reviewed', 'resolved')),
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (category_slug) REFERENCES report_categories(slug)
            );

            CREATE INDEX IF NOT EXISTS idx_reports_category
                ON safety_reports(category_slug);
            CREATE INDEX IF NOT EXISTS idx_reports_coords
                ON safety_reports(latitude, longitude);
            CREATE INDEX IF NOT EXISTS idx_reports_created
                ON safety_reports(created_at);
            """
        )

        conn.executemany(
            """
            INSERT INTO report_categories (slug, label, description, marker_color)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                label = excluded.label,
                description = excluded.description,
                marker_color = excluded.marker_color
            """,
            REPORT_CATEGORIES,
        )

        # Optional environment-based initial admin bootstrap (no hardcoded credentials)
        admin_email = os.environ.get("SAFEROUTE_ADMIN_EMAIL", "").strip().lower()
        admin_username = os.environ.get("SAFEROUTE_ADMIN_USERNAME", "admin").strip().lower()
        admin_password = os.environ.get("SAFEROUTE_ADMIN_PASSWORD", "")
        if admin_email and admin_password:
            existing_admin = conn.execute(
                "SELECT id FROM users WHERE role = 'admin' LIMIT 1"
            ).fetchone()
            if existing_admin is None:
                conn.execute(
                    """
                    INSERT INTO users (full_name, username, email, password_hash, role)
                    VALUES (?, ?, ?, ?, 'admin')
                    """,
                    (
                        "SafeRoute Administrator",
                        admin_username or "admin",
                        admin_email,
                        generate_password_hash(admin_password),
                    ),
                )


def has_admin_account():
    """Return True if at least one administrator account exists."""
    with db_readonly() as conn:
        row = conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
    return row is not None


def get_categories():
    """Fetch all report categories ordered for display."""
    with db_readonly() as conn:
        rows = conn.execute(
            "SELECT slug, label, description, marker_color FROM report_categories ORDER BY rowid"
        ).fetchall()
    return [dict(row) for row in rows]


def fetch_reports(category=None, status=None, search=None, user_id=None):
    """Fetch community safety reports joined with author username and category metadata."""
    query = """
        SELECT
            r.id,
            r.user_id,
            r.location_name,
            r.category_slug,
            c.label AS category_label,
            c.marker_color,
            r.description,
            r.latitude,
            r.longitude,
            r.status,
            r.created_at,
            u.username AS author_username
        FROM safety_reports r
        JOIN report_categories c ON r.category_slug = c.slug
        JOIN users u ON r.user_id = u.id
        WHERE 1 = 1
    """
    params = []

    if category and category != "all":
        query += " AND r.category_slug = ?"
        params.append(category)

    if status and status != "all":
        query += " AND r.status = ?"
        params.append(status)

    if user_id is not None:
        query += " AND r.user_id = ?"
        params.append(user_id)

    if search:
        like_term = f"%{search.strip()}%"
        query += " AND (r.location_name LIKE ? OR r.description LIKE ? OR u.username LIKE ?)"
        params.extend([like_term, like_term, like_term])

    query += " ORDER BY datetime(r.created_at) DESC, r.id DESC"

    with db_readonly() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]
