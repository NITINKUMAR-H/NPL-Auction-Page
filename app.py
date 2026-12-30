"""
Nagarjuna Premier League — NCET Auction Website
============================
Frontend : HTML / CSS / JavaScript (vanilla, no build step)
Backend  : Python + Flask
Database : PostgreSQL (Neon) when DATABASE_URL is set, else SQLite
           (single file, created automatically) for local dev/tests

Run:  python app.py   then open http://127.0.0.1:5000
See README.md for default logins and how to change fee / rules / purse.
"""
import base64
import hashlib
import hmac
import html as html_lib
import json
import os
import re
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
import secrets
import sqlite3
import time
from functools import wraps

from flask import (
    Flask, abort, flash, g, jsonify, redirect, render_template, request,
    send_from_directory, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import segno

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# DATA_DIR / INSTANCE_DIR point at the writable data folder. On Render with a
# persistent disk, set DATA_DIR to the disk mount path (e.g. /var/data) so the
# SQLite database survives restarts. On Render's free plan there is no
# persistent disk, so this folder is ephemeral: production uses Neon
# PostgreSQL (DATABASE_URL) + Cloudinary photos (CLOUDINARY_URL), see README.
INSTANCE_DIR = (os.environ.get("INSTANCE_DIR") or os.environ.get("DATA_DIR")
                or os.path.join(BASE_DIR, "instance"))
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", os.path.join(INSTANCE_DIR, "uploads"))
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(INSTANCE_DIR, "college_auction.db"))

DEPARTMENTS = [
    ("cse", "CSE", "Computer Science and Engineering"),
    ("cse-aiml", "CSE (AI/ML)", "CSE (Artificial Intelligence and Machine Learning)"),
    ("ece", "ECE", "Electronics and Communication Engineering"),
    ("ise", "ISE", "Information Science and Engineering"),
    ("cse-ds", "CSE (Data Science)", "CSE (Data Science)"),
    ("civil", "Civil", "Civil Engineering"),
    ("cse-iot", "CSE (IoT & Cyber Security)",
     "CSE (IoT and Cyber Security including Blockchain Technology)"),
    ("bca", "BCA", "Bachelor of Computer Applications"),
    ("mba", "MBA", "Master of Business Administration"),
    ("mca", "MCA", "Master of Computer Applications"),
    ("mtech-structural", "M.Tech Structural", "M.Tech - Structural Engineering"),
]

TEAM_MIN, TEAM_MAX = 11, 15
BIDDING_TIMER_SECONDS = 10  # countdown per player; every bid resets it
ALLOWED_PHOTO_EXT = {"png", "jpg", "jpeg", "webp", "gif"}
DEFAULT_RULES = "Rules to be added by admin."
DEFAULT_BASE_PRICE = 100  # points; admin can change it for EVERY player
ROLES = ["Batsman", "Bowler", "All-rounder", "Wicket Keeper", "Other"]

app = Flask(__name__)
# SECRET_KEY must be set in production. Dev fallback is for local testing only.
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-me-in-production")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # photo + payment copy, each max 2 MB
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


# ---------------------------------------------------------------- database
# Production (Render) uses PostgreSQL on Neon via DATABASE_URL, so players,
# rooms, bids and results survive restarts/redeploys. Without DATABASE_URL
# the app uses the local SQLite file exactly as before (local dev + tests).
# All SQL in this file is written once in SQLite style (? placeholders);
# the wrapper below translates it for PostgreSQL.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

try:
    import psycopg
    from psycopg.rows import dict_row as _pg_dict_row
except ImportError:  # local SQLite-only runs do not need psycopg installed
    psycopg = None
    _pg_dict_row = None

DB_ERRORS = (sqlite3.Error,) + ((psycopg.Error,) if psycopg else ())

_PG_NOW = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"
_ID_TABLES = ("users", "players", "rooms", "bids")


def normalize_database_url(url):
    """postgres:// -> postgresql://; Neon hosts get sslmode=require."""
    url = (url or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if "neon.tech" in url and "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def translate_sql(sql):
    """Translate this app's SQLite-style SQL to PostgreSQL SQL."""
    out = sql
    out = re.sub(r"INSERT OR IGNORE INTO", "INSERT INTO", out, flags=re.I)
    if re.search(r"INSERT OR IGNORE", sql, flags=re.I):
        out = out.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    out = out.replace("datetime('now')", f"({_PG_NOW})")
    out = re.sub(r"([\w.]+)\s+COLLATE\s+NOCASE", r"LOWER(\1)", out, flags=re.I)
    out = out.replace("BEGIN IMMEDIATE", "BEGIN")
    out = out.replace("?", "%s")
    return out


def pg_schema(schema):
    """PostgreSQL version of the SQLite SCHEMA (same tables/columns)."""
    out = schema.replace("INTEGER PRIMARY KEY AUTOINCREMENT",
                         "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    out = out.replace("fee_amount_snapshot REAL",
                      "fee_amount_snapshot DOUBLE PRECISION")
    out = out.replace("bidding_deadline REAL",
                      "bidding_deadline DOUBLE PRECISION")
    out = out.replace("bidding_paused_remaining REAL",
                      "bidding_paused_remaining DOUBLE PRECISION")
    out = out.replace("DEFAULT (datetime('now'))", f"DEFAULT ({_PG_NOW})")
    return out


class _Cursor:
    """Cursor wrapper exposing fetchone/fetchall/rowcount/lastrowid."""

    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self._cur)

    @property
    def rowcount(self):
        return self._cur.rowcount


class DB:
    """One connection, same interface for SQLite and PostgreSQL.

    Rows support row["column"] and dict(row) on both backends.
    PostgreSQL connections run in autocommit mode (per-request, safe with
    gunicorn threads); explicit transactions use begin_immediate()/`with`.
    """

    def __init__(self):
        self.is_postgres = USE_POSTGRES
        if USE_POSTGRES:
            if psycopg is None:
                raise RuntimeError(
                    "DATABASE_URL is set but psycopg is not installed; "
                    "run: pip install -r requirements.txt")
            self._conn = self._connect_postgres()
        else:
            os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
            self._conn = sqlite3.connect(DB_PATH, timeout=10)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")

    @staticmethod
    def _connect_postgres():
        url = normalize_database_url(DATABASE_URL)
        last_exc = None
        for attempt in range(2):  # Neon compute may need a moment to wake
            try:
                return psycopg.connect(
                    url, autocommit=True, connect_timeout=15,
                    row_factory=_pg_dict_row,
                    # Neon pooled connections use PgBouncer transaction
                    # pooling, which cannot keep prepared statements.
                    prepare_threshold=None)
            except psycopg.OperationalError as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(2)
        raise last_exc

    def execute(self, sql, params=()):
        if not self.is_postgres:
            cur = self._conn.execute(sql, params)
            return _Cursor(cur, cur.lastrowid)
        translated = translate_sql(sql)
        wants_id = bool(re.match(
            r"\s*INSERT INTO (" + "|".join(_ID_TABLES) + r")\b",
            translated, flags=re.I)) and "RETURNING" not in translated.upper()
        if wants_id:
            translated = translated.rstrip().rstrip(";") + " RETURNING id"
        cur = self._conn.execute(translated, tuple(params))
        lastrowid = None
        if wants_id:
            row = cur.fetchone()
            lastrowid = row["id"] if row else None
        return _Cursor(cur, lastrowid)


    def executescript(self, script):
        if not self.is_postgres:
            self._conn.executescript(script)
            return
        for statement in pg_schema(script).split(";"):
            if statement.strip():
                self._conn.execute(statement)

    def begin_immediate(self, lock_key=None):
        """Write transaction: SQLite BEGIN IMMEDIATE; PostgreSQL BEGIN +
        advisory lock so simultaneous bids cannot both win."""
        if not self.is_postgres:
            self._conn.execute("BEGIN IMMEDIATE")
            return
        self._conn.execute("BEGIN")
        if lock_key is not None:
            self._conn.execute("SELECT pg_advisory_xact_lock(%s)",
                               (int(lock_key),))

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        if self.is_postgres:
            self._conn.execute("BEGIN")
        return self

    def __exit__(self, exc_type, _exc, _tb):
        if exc_type is None:
            self._conn.commit()
        else:
            self._conn.rollback()
        return False


def get_db():
    if "db" not in g:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        g.db = DB()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','branch')),
    branch_name TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    usn TEXT UNIQUE NOT NULL,
    gmail TEXT NOT NULL,
    photo TEXT NOT NULL DEFAULT '',
    photo_public_id TEXT NOT NULL DEFAULT '',
    payment_copy TEXT NOT NULL DEFAULT '',
    payment_copy_public_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'Other',
    base_price INTEGER NOT NULL DEFAULT 100,
    fee_paid INTEGER NOT NULL DEFAULT 0,
    fee_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (fee_status IN ('pending','paid_pending_verification','verified','rejected')),
    fee_amount_snapshot REAL,
    fee_txn_ref TEXT NOT NULL DEFAULT '',
    fee_paid_at TEXT,
    fee_verified_at TEXT,
    fee_verification_method TEXT NOT NULL DEFAULT '',
    razorpay_order_id TEXT NOT NULL DEFAULT '',
    razorpay_payment_id TEXT NOT NULL DEFAULT '',
    confirmation_mail_sent INTEGER NOT NULL DEFAULT 0,
    confirmation_mail_sent_at TEXT,
    confirmation_mail_attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS rooms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    purse INTEGER NOT NULL DEFAULT 10000,
    status TEXT NOT NULL DEFAULT 'lobby'
        CHECK (status IN ('lobby','rules','live','stopped','finished')),
    phase TEXT NOT NULL DEFAULT 'main' CHECK (phase IN ('main','reauction')),
    rules_text TEXT NOT NULL DEFAULT 'Rules to be added by admin.',
    current_player_id INTEGER REFERENCES players(id),
    current_bid INTEGER NOT NULL DEFAULT 0,
    leading_branch_id INTEGER REFERENCES users(id),
    bidding_deadline REAL,
    bidding_paused_remaining REAL,
    reauction_approved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS room_branches (
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    branch_id INTEGER NOT NULL REFERENCES users(id),
    purse_remaining INTEGER NOT NULL,
    rules_ack INTEGER NOT NULL DEFAULT 0,
    joined_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (room_id, branch_id)
);
CREATE TABLE IF NOT EXISTS room_players (
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    player_id INTEGER NOT NULL REFERENCES players(id),
    order_no INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'upcoming'
        CHECK (status IN ('upcoming','current','sold','unsold')),
    sold_to_branch_id INTEGER REFERENCES users(id),
    sold_amount INTEGER,
    PRIMARY KEY (room_id, player_id)
);
CREATE TABLE IF NOT EXISTS bids (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    player_id INTEGER NOT NULL REFERENCES players(id),
    branch_id INTEGER NOT NULL REFERENCES users(id),
    amount INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _password_hash_usable(value):
    """True when a stored hash looks like a Werkzeug password hash."""
    return bool(value) and ":" in str(value) and "$" in str(value)


def seed_logins(db):
    """Seed admin + branch logins into the database, permanently.

    The database is authoritative after the first seed: existing login
    rows are NEVER deleted, overwritten or password-reset here, so a
    restart, redeploy or ADMIN_PASSWORD/BRANCH_PASSWORD env change can
    never make a working login invalid. Only a MISSING login is inserted
    (hashed from the env password, local default when env is unset), a
    login whose stored hash is empty/corrupt is re-hashed from env as a
    recovery, and display metadata (role/branch/display name) is repaired
    without touching the password. is_active is preserved as stored.
    """
    admin_pw = os.environ.get("ADMIN_PASSWORD", "admin123")
    branch_pw = os.environ.get("BRANCH_PASSWORD", "branch123")
    expected = [("admin", "admin", "", "Admin", admin_pw)]
    expected += [(username, "branch", short, full, branch_pw)
                 for username, short, full in DEPARTMENTS]
    for username, role, branch_name, display_name, password in expected:
        row = db.execute(
            "SELECT * FROM users WHERE LOWER(username)=?",
            (username,)).fetchone()
        if row is None:
            db.execute(
                "INSERT OR IGNORE INTO users"
                "(username,password_hash,role,branch_name,display_name,"
                "is_active,created_at,updated_at)"
                " VALUES(?,?,?,?,?,1,datetime('now'),datetime('now'))",
                (username, generate_password_hash(password), role,
                 branch_name, display_name))
            continue
        # Existing login: keep its password hash exactly as stored.
        updates, params = [], []
        if row["username"] != username:
            updates.append("username=?")
            params.append(username)
        if row["role"] != role:
            updates.append("role=?")
            params.append(role)
        if (row["branch_name"] or "") != branch_name:
            updates.append("branch_name=?")
            params.append(branch_name)
        if (row["display_name"] or "") != display_name:
            updates.append("display_name=?")
            params.append(display_name)
        if not _password_hash_usable(row["password_hash"]):
            # Empty/corrupt hash can never log in; recover from env.
            updates.append("password_hash=?")
            params.append(generate_password_hash(password))
        if row["is_active"] is None:
            updates.append("is_active=1")
        if not (row["created_at"] or ""):
            updates.append("created_at=datetime('now')")
        if updates:
            updates.append("updated_at=datetime('now')")
            db.execute(
                f"UPDATE users SET {', '.join(updates)} WHERE id=?",
                (*params, row["id"]))


def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    db = DB()
    db.executescript(SCHEMA)
    # Safe migration for databases created before applicant fee payment:
    # add the new player columns only when they are missing.
    if db.is_postgres:
        player_columns = {row["column_name"] for row in db.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name='players'")}
    else:
        player_columns = {row[1] for row in db.execute("PRAGMA table_info(players)")}
    migrations = {
        "fee_status": "ALTER TABLE players ADD COLUMN fee_status TEXT NOT NULL DEFAULT 'pending'",
        "fee_amount_snapshot": "ALTER TABLE players ADD COLUMN fee_amount_snapshot "
        + ("DOUBLE PRECISION" if db.is_postgres else "REAL"),
        "fee_txn_ref": "ALTER TABLE players ADD COLUMN fee_txn_ref TEXT NOT NULL DEFAULT ''",
        "fee_paid_at": "ALTER TABLE players ADD COLUMN fee_paid_at TEXT",
        "fee_verified_at": "ALTER TABLE players ADD COLUMN fee_verified_at TEXT",
        "fee_verification_method": "ALTER TABLE players ADD COLUMN"
        " fee_verification_method TEXT NOT NULL DEFAULT ''",
        "photo_public_id": "ALTER TABLE players ADD COLUMN photo_public_id"
        " TEXT NOT NULL DEFAULT ''",
        "payment_copy": "ALTER TABLE players ADD COLUMN payment_copy"
        " TEXT NOT NULL DEFAULT ''",
        "payment_copy_public_id": "ALTER TABLE players ADD COLUMN"
        " payment_copy_public_id TEXT NOT NULL DEFAULT ''",
        "razorpay_order_id": "ALTER TABLE players ADD COLUMN razorpay_order_id"
        " TEXT NOT NULL DEFAULT ''",
        "razorpay_payment_id": "ALTER TABLE players ADD COLUMN razorpay_payment_id"
        " TEXT NOT NULL DEFAULT ''",
        "confirmation_mail_sent": "ALTER TABLE players ADD COLUMN"
        " confirmation_mail_sent INTEGER NOT NULL DEFAULT 0",
        "confirmation_mail_sent_at": "ALTER TABLE players ADD COLUMN"
        " confirmation_mail_sent_at TEXT",
        "confirmation_mail_attempts": "ALTER TABLE players ADD COLUMN"
        " confirmation_mail_attempts INTEGER NOT NULL DEFAULT 0",
    }
    for column, statement in migrations.items():
        if column not in player_columns:
            db.execute(statement)
    # Login columns for databases created before permanent DB logins:
    # added in place, existing login rows/hashes are preserved as-is.
    if db.is_postgres:
        user_columns = {row["column_name"] for row in db.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name='users'")}
    else:
        user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
    user_migrations = {
        "is_active": "ALTER TABLE users ADD COLUMN is_active"
                     " INTEGER NOT NULL DEFAULT 1",
        "created_at": "ALTER TABLE users ADD COLUMN created_at"
                      " TEXT NOT NULL DEFAULT ''",
        "updated_at": "ALTER TABLE users ADD COLUMN updated_at"
                      " TEXT NOT NULL DEFAULT ''",
    }
    for column, statement in user_migrations.items():
        if column not in user_columns:
            db.execute(statement)
    # Bidding-timer columns for databases created before the 10-second
    # timer: server-authoritative deadline (epoch seconds) + the seconds
    # left when the admin stops/pauses. Existing rooms keep working; a
    # live room without a deadline gets a fresh 10 seconds on first view.
    if db.is_postgres:
        room_columns = {row["column_name"] for row in db.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name='rooms'")}
    else:
        room_columns = {row[1] for row in db.execute("PRAGMA table_info(rooms)")}
    _real = "DOUBLE PRECISION" if db.is_postgres else "REAL"
    for column in ("bidding_deadline", "bidding_paused_remaining"):
        if column not in room_columns:
            db.execute(f"ALTER TABLE rooms ADD COLUMN {column} {_real}")
    db.execute("UPDATE users SET created_at=datetime('now')"
               " WHERE created_at=''")
    db.execute("UPDATE users SET updated_at=datetime('now')"
               " WHERE updated_at=''")
    if "fee_paid" in player_columns:
        # Players the admin had already marked paid under the old manual
        # toggle stay eligible; everyone else starts as pending.
        db.execute("UPDATE players SET fee_status='verified', fee_paid=1"
                   " WHERE fee_paid=1 AND fee_status='pending'")
    for key in ("fee_amount", "fee_upi_id", "fee_instructions"):
        db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?, '')", (key,))
    # Global player base price (migration-safe: existing databases get the
    # current default; existing players keep their price until the admin
    # updates the global base price, which then changes EVERY player).
    db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('player_base_price', ?)",
               (str(DEFAULT_BASE_PRICE),))
    # Seed admin + one login per branch/department into the database.
    # Existing rows are never reset (see seed_logins), so logins survive
    # restarts, redeploys and env-password changes.
    seed_logins(db)
    db.commit()
    db.close()



# ------------------------------------------------- player email (Brevo)
def _email_html(heading, intro, rows, closing, badge="", badge_color="#16a34a",
                amount="", status_label=""):
    """Attractive premium HTML email, email-safe inline CSS, mobile responsive.

    Navy header with orange-gold accent, big status badge (verified tick),
    player details card, payment-copy box with big amount, next-step box
    and college footer. Plain-text fallback is built by each builder.
    """
    e = html_lib.escape
    detail_rows = [(l, v) for l, v in rows if v not in (None, "")]
    table = "".join(
        "<tr>"
        "<td style='padding:9px 12px;color:#64748b;font-size:12px;"
        "letter-spacing:.06em;text-transform:uppercase;vertical-align:top;"
        "border-bottom:1px solid #eef2f7;width:42%'>" + e(str(label)) + "</td>"
        "<td style='padding:9px 12px;color:#0E2455;font-size:15px;"
        "font-weight:bold;vertical-align:top;word-break:break-word;"
        "border-bottom:1px solid #eef2f7'>" + e(str(value)) + "</td></tr>"
        for label, value in detail_rows)
    badge_html = ""
    if badge:
        badge_html = (
            "<div style='text-align:center;margin:4px 0 18px'>"
            "<span style='display:inline-block;background:" + badge_color +
            ";color:#ffffff;font-size:15px;font-weight:bold;"
            "letter-spacing:.08em;padding:10px 22px;border-radius:999px'>"
            + e(badge) + "</span></div>")
    payment_box = ""
    if amount:
        status_html = ""
        if status_label:
            status_html = (
                "<div style='margin-top:8px'><span style='display:inline-block;"
                "background:#dcfce7;color:#166534;font-size:13px;"
                "font-weight:bold;padding:5px 14px;border-radius:999px'>"
                + e(status_label) + "</span></div>")
        payment_box = (
            "<div style='background:#fff7ed;border:2px dashed #F6872A;"
            "border-radius:14px;padding:18px;text-align:center;margin:18px 0'>"
            "<div style='color:#9a3412;font-size:12px;font-weight:bold;"
            "letter-spacing:.14em'>PAYMENT COPY &middot; AMOUNT PAID</div>"
            "<div style='color:#0E2455;font-size:38px;line-height:1.15;"
            "font-weight:bold;margin-top:6px'>" + e(amount) + "</div>"
            + status_html + "</div>")
    return (
        "<style>@media only screen and (max-width:620px){"
        ".npl-mail{width:100%!important;border-radius:0!important}"
        ".npl-pad{padding:20px 16px!important}"
        ".npl-amount{font-size:32px!important}}</style>"
        "<div style='background:#eef2f7;padding:24px 10px;"
        "font-family:Arial,Helvetica,sans-serif'>"
        "<div class='npl-mail' style='max-width:600px;width:100%;margin:auto;"
        "background:#ffffff;border:1px solid #e2e8f0;border-radius:18px;"
        "overflow:hidden;box-shadow:0 10px 30px rgba(14,36,85,.14)'>"
        "<div style='background:#0E2455;color:#ffffff;padding:28px 24px 22px;"
        "text-align:center'>"
        "<div style='font-size:13px;letter-spacing:.28em;color:#F5B544;"
        "font-weight:bold'>NCET &middot; PLAYER AUCTION</div>"
        "<div style='font-size:28px;line-height:1.2;font-weight:bold;"
        "margin-top:8px'>Nagarjuna "
        "<span style='color:#F6872A'>Premier League</span></div>"
        "<div style='font-size:13px;color:#cbd5e1;margin-top:8px'>"
        "Nagarjuna College of Engineering &amp; Technology</div>"
        "<div style='height:4px;background:#F6872A;border-radius:999px;"
        "margin:18px auto 0;max-width:180px'></div></div>"
        "<div class='npl-pad' style='padding:26px 28px;color:#1e293b'>"
        + badge_html
        + f"<h2 style='margin:0 0 12px;color:#0E2455;font-size:24px;"
          f"line-height:1.3;text-align:center'>{e(heading)}</h2>"
        + f"<p style='font-size:16px;line-height:1.6;margin:0 0 18px'>"
          f"{e(intro)}</p>"
        + payment_box
        + "<div style='border:1px solid #e2e8f0;border-radius:14px;"
          "overflow:hidden;margin:18px 0'>"
          "<div style='background:#0E2455;color:#ffffff;padding:11px 14px;"
          "font-size:13px;font-weight:bold;letter-spacing:.12em'>"
          "PLAYER DETAILS</div>"
        + f"<table role='presentation' cellpadding='0' cellspacing='0' "
          f"style='border-collapse:collapse;width:100%'>{table}</table></div>"
        + "<div style='background:#f0f7ff;border-left:5px solid #F6872A;"
          "border-radius:10px;padding:15px 17px;margin:18px 0'>"
          "<div style='color:#0E2455;font-size:13px;font-weight:bold;"
          "letter-spacing:.1em;margin-bottom:6px'>WHAT NEXT</div>"
        + f"<div style='font-size:15px;line-height:1.6'>{e(closing)}</div></div>"
        + "</div>"
        "<div style='background:#0E2455;color:#cbd5e1;text-align:center;"
        "padding:18px 20px;font-size:13px;line-height:1.6'>"
        "<b style='color:#ffffff'>Nagarjuna Premier League</b><br>"
        "Nagarjuna College of Engineering &amp; Technology, "
        "Devanahalli, Bengaluru<br>"
        "<span style='color:#F5B544'>Keep this email as your "
        "confirmation copy.</span></div>"
        "</div></div>")


def _player_rows(player, extra=()):
    rows = [("Name", player.get("name", "")), ("USN", player.get("usn", "")),
            ("Role", player.get("role", ""))]
    return rows + list(extra)


def build_registration_email(player):
    """Registration + payment-copy email. Never claims verified early."""
    status = player.get("fee_status", "pending")
    amount = format_fee(player.get("fee_amount_snapshot"))
    txn_ref = (player.get("fee_txn_ref") or "").strip()
    razorpay_payment_id = (player.get("razorpay_payment_id") or "").strip()
    txn_label = ("Razorpay payment ID" if razorpay_payment_id
                 else "Transaction / UTR ID")
    registered_at = player.get("created_at") or player.get("fee_paid_at") or ""
    if status == "paid_pending_verification":
        subject = ("NPL Registration Submitted - Payment Copy Waiting "
                   "Admin Approval")
        heading = "Registration submitted - waiting admin approval"
        fee_label = "Paid - waiting admin approval"
        intro = (f"Hello {player['name']}, your Nagarjuna Premier League "
                 "registration and entry fee payment copy with UTR were "
                 "submitted successfully. This email is your payment copy.")
        closing = ("Next step: the admin will check your payment copy and "
                   "UTR and approve your player registration. You are not "
                   "verified yet and are not in the Players Pool yet. After "
                   "admin approval, you will enter the Players Pool and "
                   "departments can bid for you. Keep this email and your "
                   "UTR safe.")
        rows = _player_rows(player, [
            ("Registered on", registered_at),
            ("Entry fee amount paid", amount or "To be confirmed by admin"),
            (txn_label, txn_ref),
            ("Payment status", fee_label)])
        badge, badge_color = "WAITING ADMIN APPROVAL", "#d97706"
        status_label = "Waiting admin approval"
    elif status == "verified":
        subject = "NPL Registration Successful - Payment Verified"
        heading = "Registration successful - payment verified"
        intro = (f"Hello {player['name']}, your registration for the "
                 "Nagarjuna Premier League player auction is successful "
                 "and your entry fee payment is verified.")
        method = (player.get("fee_verification_method") or "").strip()
        if razorpay_payment_id or method == "razorpay":
            verified_how = "Payment verified automatically at payment time. "
        elif method == "utr_auto":
            verified_how = ("Payment auto-verified instantly when you "
                            "submitted your UTR. ")
        elif method == "admin":
            verified_how = ("Admin approved your payment after checking "
                            "your payment copy and UTR. ")
        else:
            verified_how = ""
        closing = (verified_how
                   + "You are in the Players Pool. Departments can bid for "
                     "you in the live auction. Keep this email as your "
                     "payment copy.")
        rows = _player_rows(player, [
            ("Registered on", registered_at),
            ("Entry fee amount paid", amount),
            (txn_label, txn_ref),
            ("Verified at", player.get("fee_verified_at") or ""),
            ("Payment status", "Verified")])
        badge, badge_color = "\u2713 PAYMENT VERIFIED", "#16a34a"
        status_label = "\u2713 Verified"
    else:
        subject = "NPL Player Registration Successful - Fee Pending"
        heading = "Registration successful"
        intro = (f"Hello {player['name']}, your registration for the "
                 "Nagarjuna Premier League player auction is successful.")
        closing = ("Next step: the entry fee amount is to be confirmed by "
                   "the admin, so no payment is confirmed in this email. "
                   "You will enter the Players Pool after fee payment and "
                   "admin verification.")
        rows = _player_rows(player, [
            ("Registered on", registered_at),
            ("Entry fee amount", "To be confirmed by admin"),
            ("Payment status", "Pending - amount to be confirmed by admin")])
        badge, badge_color = "REGISTRATION SAVED", "#0E2455"
        status_label = ""
    text_rows = "\n".join(f"{label}: {value}" for label, value in rows if value)
    text = f"{intro}\n\n{text_rows}\n\n{closing}\n\nNagarjuna Premier League - NCET\n"
    return subject, text, _email_html(
        heading, intro, rows, closing, badge=badge,
        badge_color=badge_color, amount=amount, status_label=status_label)


def build_fee_decision_email(player, action):
    """Email after admin verifies or rejects the entry-fee payment."""
    amount = format_fee(player.get("fee_amount_snapshot"))
    txn_ref = (player.get("fee_txn_ref") or "").strip()
    if action == "verify":
        subject = "NPL Payment Verified - You Are in the Players Pool"
        heading = "Payment verified"
        intro = (f"Hello {player['name']}, the admin has approved your "
                 "Nagarjuna Premier League entry fee payment after "
                 "checking your payment copy and UTR.")
        closing = ("You are now in the Players Pool. Departments can bid "
                   "for you in the live auction. Keep this email as your "
                   "payment confirmation copy.")
        status = "Verified"
        badge, badge_color = "\u2713 PAYMENT VERIFIED", "#16a34a"
        status_label = "\u2713 Verified"
    else:
        subject = "NPL Payment Not Verified - Action Needed"
        heading = "Payment not verified"
        intro = (f"Hello {player['name']}, the admin could not verify your "
                 "Nagarjuna Premier League entry fee payment, so it has "
                 "been marked rejected.")
        closing = ("Next step: please contact the admin / college with your "
                   "UTR and payment screenshot so the amount and transaction "
                   "ID can be checked. Do not pay again until the admin "
                   "confirms what to do. You can also register again with "
                   "the same USN and upload the correct payment copy + UTR "
                   "for admin approval. You will enter the Players Pool "
                   "only after admin approval.")
        status = "Rejected - payment could not be verified"
        badge, badge_color = "\u2715 PAYMENT NOT VERIFIED", "#dc2626"
        status_label = "Rejected"
    rows = _player_rows(player, [
        ("Entry fee amount", amount or "To be confirmed by admin"),
        ("Transaction / UTR ID", txn_ref),
        ("Verified at", player.get("fee_verified_at") or ""
         if action == "verify" else ""),
        ("Payment status", status)])
    text_rows = "\n".join(f"{label}: {value}" for label, value in rows if value)
    text = f"{intro}\n\n{text_rows}\n\n{closing}\n\nNagarjuna Premier League - NCET\n"
    return subject, text, _email_html(
        heading, intro, rows, closing, badge=badge,
        badge_color=badge_color, amount=amount, status_label=status_label)


def build_removal_email(player):
    """Email telling a player the admin removed/deleted their registration."""
    subject = "Removed from Nagarjuna Premier League"
    heading = "You have been removed"
    intro = (f"Hello {player['name']}, you have been removed from the "
             "Nagarjuna Premier League player list by the admin.")
    closing = ("Your registration has been deleted from the database. If "
               "this was a mistake, please contact the admin / college "
               "immediately with your name and USN.")
    rows = _player_rows(player, [
        ("Status", "Removed by admin"),
        ("Registration", "Deleted from the database")])
    text_rows = "\n".join(f"{label}: {value}" for label, value in rows if value)
    text = f"{intro}\n\n{text_rows}\n\n{closing}\n\nNagarjuna Premier League - NCET\n"
    return subject, text, _email_html(
        heading, intro, rows, closing, badge="REMOVED BY ADMIN",
        badge_color="#dc2626")


_LAST_EMAIL_ERROR = {"reason": ""}


def last_email_error():
    """Safe, secret-free reason category for the last email failure."""
    return _LAST_EMAIL_ERROR.get("reason", "")


def _parse_sender(raw):
    """Parse MAIL_FROM in any common format -> (email, name-or-'').

    Accepts 'name@example.com', 'Display Name <name@example.com>',
    '"Display Name" <name@example.com>' and quoted values. Brevo's API
    rejects the whole 'Name <email>' string in sender.email, which is
    a common cause of live send failures when the env var is pasted in
    display format.
    """
    value = (raw or "").strip().strip('"').strip("'").strip()
    match = re.search(r"<\s*([^<>\s]+@[^<>\s]+)\s*>", value)
    if match:
        name = value[:match.start()].strip().strip('"').strip("'").strip()
        return match.group(1).strip(), name
    return value, ""


def _brevo_error_reason(status, body):
    """Map a Brevo API error to a safe admin-facing reason category."""
    code = message = ""
    try:
        parsed = json.loads(body or "{}")
        code = str(parsed.get("code", ""))
        message = str(parsed.get("message", ""))
    except Exception:
        message = (body or "")[:200]
    low = f"{code} {message}".lower()
    if status in (401, 403) or "unauthorized" in low or "api key" in low:
        reason = "Brevo API key invalid or not authorised"
    elif "sender" in low and ("not valid" in low or "invalid" in low
                              or "not verified" in low or "unknown" in low):
        reason = "Brevo sender email invalid or not verified"
    elif "ip" in low and ("authoris" in low or "authoriz" in low
                          or "whitelist" in low or "restrict" in low):
        reason = "Brevo blocked this server IP (check authorised IPs)"
    elif "credit" in low or "quota" in low or "limit" in low:
        reason = "Brevo sending limit reached"
    elif status == 400:
        reason = "Brevo rejected the email request"
    else:
        reason = f"Brevo error (HTTP {status})"
    return reason, code, message


def email_configured():
    """True when Brevo (production) or SMTP (local) email is configured."""
    sender, _ = _parse_sender(os.environ.get("MAIL_FROM")
                              or os.environ.get("BREVO_SENDER_EMAIL", ""))
    return bool(sender and (os.environ.get("BREVO_API_KEY", "").strip()
                            or os.environ.get("SMTP_HOST", "").strip()))


def send_player_email(player, subject, text, html):
    """Send one player email via Brevo HTTPS API (SMTP local fallback).

    Render blocks outbound SMTP, so production uses Brevo
    (BREVO_API_KEY + MAIL_FROM, a verified sender). Never raises.
    Returns True only when the email was actually sent; False when email
    is not configured or sending fails (logged).
    """
    _LAST_EMAIL_ERROR["reason"] = ""
    try:
        sender, parsed_name = _parse_sender(
            os.environ.get("MAIL_FROM")
            or os.environ.get("BREVO_SENDER_EMAIL", ""))
        sender_name = (os.environ.get("MAIL_FROM_NAME")
                       or os.environ.get("BREVO_SENDER_NAME")
                       or parsed_name or "Nagarjuna Premier League")
        api_key = os.environ.get("BREVO_API_KEY", "").strip().strip('"').strip("'")
        if api_key and sender:
            payload = json.dumps({
                "sender": {"email": sender, "name": sender_name},
                "to": [{"email": player["gmail"], "name": player["name"]}],
                "subject": subject, "textContent": text, "htmlContent": html,
            }).encode()
            req = urllib.request.Request(
                "https://api.brevo.com/v3/smtp/email", data=payload,
                headers={"api-key": api_key, "Content-Type": "application/json",
                         "Accept": "application/json",
                         "User-Agent": "NagarjunaPremierLeague/1.0"},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    if 200 <= resp.status < 300:
                        return True
                    body = resp.read().decode("utf-8", "replace")
                    reason, code, message = _brevo_error_reason(
                        resp.status, body)
                    _LAST_EMAIL_ERROR["reason"] = reason
                    app.logger.error(
                        "Brevo email failed for %s: HTTP %s code=%s "
                        "message=%s", player.get("gmail", "?"),
                        resp.status, code, message[:300])
                    return False
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                reason, code, message = _brevo_error_reason(exc.code, body)
                _LAST_EMAIL_ERROR["reason"] = reason
                app.logger.error(
                    "Brevo email failed for %s: HTTP %s code=%s message=%s",
                    player.get("gmail", "?"), exc.code, code, message[:300])
                return False
        smtp_host = os.environ.get("SMTP_HOST", "").strip()
        if smtp_host and sender:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = f"{sender_name} <{sender}>"
            msg["To"] = player["gmail"]
            msg.set_content(text)
            msg.add_alternative(html, subtype="html")
            port = int(os.environ.get("SMTP_PORT", "587"))
            with smtplib.SMTP(smtp_host, port, timeout=15) as server:
                if os.environ.get("SMTP_STARTTLS", "1") != "0":
                    server.starttls()
                if os.environ.get("SMTP_USER"):
                    server.login(os.environ["SMTP_USER"],
                                 os.environ.get("SMTP_PASSWORD", ""))
                server.send_message(msg)
            return True
        app.logger.info("Player email skipped (email not configured: no "
                        "BREVO_API_KEY/MAIL_FROM or SMTP config) for %s",
                        player.get("gmail", "?"))
        return False
    except Exception:  # email must never break registration/deletion
        if not _LAST_EMAIL_ERROR["reason"]:
            _LAST_EMAIL_ERROR["reason"] = "email service unreachable"
        app.logger.exception("Player email failed for %s",
                             player.get("gmail", "?"))
        return False


def _send_built_email(player, builder, *args):
    try:
        return bool(send_player_email(player, *builder(player, *args)))
    except Exception:
        app.logger.exception("Player email error for %s",
                             player.get("gmail", "?"))
        return False


def send_registration_confirmation(player):
    """Registration + payment-copy email, ONLY after payment submission.

    Sent only when the player has paid in Step 2 (UTR + "I have paid",
    status paid_pending_verification, or already verified). A registration
    saved without payment / fee not configured / pending with no UTR gets
    NO registered confirmation mail. Never raises; True only if sent.
    """
    if (player.get("fee_status") not in ("paid_pending_verification",
                                         "verified")
            or (player.get("fee_status") != "verified"
                and not (player.get("fee_txn_ref") or "").strip())):
        app.logger.info("Registration confirmation email not sent for %s: "
                        "payment not submitted yet",
                        player.get("gmail", "?"))
        return False
    return _send_built_email(player, build_registration_email)


def send_verified_confirmation_mail(db, player, force=False):
    """Guarantee a verified player gets the confirmation mail, once.

    Called on EVERY transition to verified (admin approval, Razorpay
    callback/webhook; legacy UTR auto-verified rows stay verified) and on retries/resend.
    The confirmation_mail_sent flag is recorded in the database:
    success marks it sent (no duplicate mails on re-verify or webhook
    retry); failure leaves it unsent (player stays verified) so a
    later retry or the admin Resend button can deliver it. An explicit
    admin resend (force=True) always sends again. Never raises.
    Returns True only when a mail was sent by this call.
    """
    try:
        player = dict(player)
        if player.get("fee_status") != "verified":
            return False
        if player.get("confirmation_mail_sent") and not force:
            return False
        db.execute(
            "UPDATE players SET confirmation_mail_attempts="
            "COALESCE(confirmation_mail_attempts,0)+1 WHERE id=?",
            (player["id"],))
        db.commit()
        sent = bool(send_registration_confirmation(player))
        if sent:
            db.execute(
                "UPDATE players SET confirmation_mail_sent=1,"
                " confirmation_mail_sent_at=datetime('now') WHERE id=?",
                (player["id"],))
        else:
            db.execute(
                "UPDATE players SET confirmation_mail_sent=0,"
                " confirmation_mail_sent_at=NULL WHERE id=?",
                (player["id"],))
            app.logger.warning(
                "Verified confirmation mail NOT sent for player %s (%s);"
                " admin can resend from Registered Players",
                player.get("id"), player.get("gmail", "?"))
        db.commit()
        return sent
    except Exception:
        app.logger.exception("Verified confirmation mail error for %s",
                             player.get("gmail", "?") if isinstance(player, dict) else "?")
        return False


def send_fee_decision_email(player, action):
    """Payment verified/rejected email. Never raises; True only if sent."""
    return _send_built_email(player, build_fee_decision_email, action)


def send_removal_email(player):
    """Admin-removal email. Never raises; True only if sent."""
    return _send_built_email(player, build_removal_email)


def _email_flash_suffix(sent, gmail, what="email"):
    """Honest wording: claim sent only when it really was."""
    if sent:
        return f" A {what} has been sent to {gmail}."
    if email_configured():
        reason = last_email_error()
        suffix = f" Reason: {reason}." if reason else ""
        return f" The {what} could not be sent to {gmail}.{suffix}"
    return f" Email is not configured yet, so no {what} was sent to {gmail}."


# ---------------------------------------------------------------- helpers
def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    # Inactive/deleted logins lose their session immediately.
    return get_db().execute(
        "SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()


def parse_fee_amount(value):
    """Return the configured fee as a float; 0 means not set / to be confirmed.

    Accepts the old free-text setting too (for example a rupee-prefixed amount) so an
    existing database keeps working after this update.
    """
    if value is None:
        return 0.0
    text = str(value).strip().replace(",", "")
    if not text:
        return 0.0
    try:
        amount = float(text)
    except ValueError:
        match = re.search(r"\d+(?:\.\d{1,2})?", text)
        amount = float(match.group(0)) if match else 0.0
    return amount if amount > 0 else 0.0


def format_fee(amount):
    amount = parse_fee_amount(amount)
    if not amount:
        return ""
    return f"\u20b9{amount:,.0f}" if amount.is_integer() else f"\u20b9{amount:,.2f}"


def upi_payment_uri(amount, upi_id):
    """UPI deep link with the admin-set amount fixed in the payload.

    Scanning the QR (or opening the link) opens a UPI app with the payee
    and the exact entry-fee amount pre-filled, so the player does not
    type an amount and cannot pay more or less by mistake. Returns ""
    when the admin has not set both the fee amount and the college UPI ID.
    A static UPI QR cannot confirm that money was received — admin
    verification against the college UPI account is the confirmation step.
    """
    amount = parse_fee_amount(amount)
    upi_id = (upi_id or "").strip()
    if not amount or not upi_id:
        return ""
    query = urllib.parse.urlencode({
        "pa": upi_id,
        "pn": "Nagarjuna Premier League",
        "am": f"{amount:.2f}",
        "cu": "INR",
        "tn": "NPL Entry Fee",
    }, quote_via=urllib.parse.quote)
    return f"upi://pay?{query}"


def upi_qr_data_uri(amount, upi_id):
    """SVG data URI of the exact-amount UPI QR code ("" if not configured)."""
    uri = upi_payment_uri(amount, upi_id)
    if not uri:
        return ""
    return segno.make(uri, error="m").svg_data_uri(scale=6, border=2)


def normalize_utr(value):
    """Fixed UTR format: exactly 12 digits (standard UPI UTR).

    Whitespace is removed; anything else (letters, wrong length) is
    rejected by the caller. Returns the cleaned value.
    """
    return re.sub(r"\s+", "", str(value or ""))


def valid_utr(value):
    return bool(re.fullmatch(r"\d{12}", normalize_utr(value)))


def fee_settings(db=None):
    db = db or get_db()
    values = {row["key"]: row["value"] for row in db.execute(
        "SELECT key, value FROM settings"
        " WHERE key IN ('fee_amount','fee_upi_id','fee_instructions')")}
    amount = parse_fee_amount(values.get("fee_amount", ""))
    upi_id = values.get("fee_upi_id", "").strip()
    return {
        "fee_amount": format_fee(amount),
        "fee_amount_value": amount,
        "fee_amount_input": (f"{amount:.0f}" if amount.is_integer() else f"{amount:.2f}")
        if amount else "",
        "fee_upi_id": upi_id,
        "fee_instructions": values.get("fee_instructions", "").strip(),
        # Exact-amount UPI QR scanner (only when fee + UPI ID are set).
        "fee_upi_uri": upi_payment_uri(amount, upi_id),
        "fee_upi_qr": upi_qr_data_uri(amount, upi_id),
    }


# ------------------------------------------------- Razorpay auto-verify
def razorpay_config():
    """Razorpay keys from env only (never hard-coded).

    Test mode keys start with rzp_test_ and are clearly labelled in the
    UI; live keys start with rzp_live_. Automatic verification happens
    only at payment time: checkout signature / webhook signature must
    verify before a player is marked fee-verified.
    """
    key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip()
    return {"key_id": key_id, "key_secret": key_secret,
            "webhook_secret": webhook_secret,
            "configured": bool(key_id and key_secret),
            "test_mode": key_id.startswith("rzp_test_")}


def razorpay_amount_paise(amount):
    """Exact admin fee in paise (Razorpay amount unit)."""
    return int(round(parse_fee_amount(amount) * 100))


def razorpay_create_order(amount, receipt, notes=None):
    """Create a Razorpay order server-side (REST, basic auth).

    Amount is the exact admin-set fee in paise, locked in the order, so
    checkout cannot change it. Returns the order dict; raises on failure.
    """
    cfg = razorpay_config()
    if not cfg["configured"]:
        raise RuntimeError("Razorpay is not configured")
    payload = json.dumps({
        "amount": razorpay_amount_paise(amount),
        "currency": "INR",
        "receipt": str(receipt)[:40],
        "payment_capture": 1,
        "notes": notes or {},
    }).encode()
    auth = base64.b64encode(
        f"{cfg['key_id']}:{cfg['key_secret']}".encode()).decode()
    req = urllib.request.Request(
        "https://api.razorpay.com/v1/orders", data=payload,
        headers={"Authorization": f"Basic {auth}",
                 "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        order = json.loads(resp.read().decode())
    if not order.get("id"):
        raise RuntimeError("Razorpay order creation failed")
    return order


def razorpay_verify_checkout_signature(order_id, payment_id, signature):
    """HMAC-SHA256(order_id|payment_id, key_secret) == signature."""
    cfg = razorpay_config()
    if not cfg["configured"] or not order_id or not payment_id or not signature:
        return False
    expected = hmac.new(cfg["key_secret"].encode(),
                        f"{order_id}|{payment_id}".encode(),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(signature).strip())


def razorpay_verify_webhook_signature(raw_body, signature):
    """HMAC-SHA256(raw webhook body, webhook secret) == header."""
    secret = razorpay_config()["webhook_secret"]
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw_body or b"",
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(signature).strip())


def razorpay_mark_verified(db, player, payment_id):
    """Auto-verify a player after Razorpay payment success. Idempotent.

    Returns True only on the first transition to verified (so the
    confirmation mail is sent once, even if callback + webhook both
    arrive). A player is never verified before payment success.
    """
    if player["fee_status"] == "verified":
        return False
    db.execute(
        "UPDATE players SET fee_status='verified', fee_paid=1,"
        " fee_txn_ref=?, razorpay_payment_id=?, fee_paid_at=datetime('now'),"
        " fee_verified_at=datetime('now'),"
        " fee_verification_method='razorpay'"
        " WHERE id=?", (payment_id, payment_id, player["id"]))
    db.commit()
    return True


def global_base_price(db=None):
    """Current global base price in points (admin-set, for every player)."""
    db = db or get_db()
    row = db.execute(
        "SELECT value FROM settings WHERE key='player_base_price'").fetchone()
    try:
        price = int(str(row["value"]).strip()) if row else 0
    except (TypeError, ValueError):
        price = 0
    return price if price > 0 else DEFAULT_BASE_PRICE


@app.context_processor
def inject_globals():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    try:
        fee = fee_settings()
    except DB_ERRORS:
        fee = {"fee_amount": "", "fee_amount_value": 0.0, "fee_amount_input": "",
               "fee_upi_id": "", "fee_instructions": "",
               "fee_upi_uri": "", "fee_upi_qr": ""}
    user = current_user()
    # Department More menu: Players Pool + Reports & History appear only
    # after the department has joined an auction room (registered as a
    # bidding team). Once joined they stay visible (results/history).
    branch_joined_room = False
    if user and user["role"] == "branch":
        try:
            branch_joined_room = bool(get_db().execute(
                "SELECT 1 FROM room_branches WHERE branch_id=? LIMIT 1",
                (user["id"],)).fetchone())
        except DB_ERRORS:
            branch_joined_room = False
    return {"user": user, "csrf_token": session["csrf_token"],
            "branch_joined_room": branch_joined_room,
            "razorpay_configured": razorpay_config()["configured"],
            "razorpay_test_mode": razorpay_config()["test_mode"],
            "departments": DEPARTMENTS, **fee}


@app.before_request
def csrf_check():
    # Razorpay webhook is authenticated by its HMAC signature instead.
    if request.method == "POST" and request.path != "/razorpay/webhook":
        sent = request.form.get("csrf_token", "")
        if not sent or not secrets.compare_digest(sent, session.get("csrf_token", "")):
            abort(400, "Invalid or missing CSRF token. Go back and try again.")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            flash("Please log in first.", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            flash("Please log in first.", "error")
            return redirect(url_for("login", next=request.path))
        if user["role"] != "admin":
            abort(403, "Only the admin can do this.")
        return view(*args, **kwargs)
    return wrapped


def branch_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            flash("Please log in first.", "error")
            return redirect(url_for("login", next=request.path))
        if user["role"] != "branch":
            abort(403, "Only a branch team can do this. The admin watches only and cannot bid.")
        return view(*args, **kwargs)
    return wrapped


def get_room_or_404(room_id):
    room = get_db().execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
    if room is None:
        abort(404, "Auction room not found.")
    return room


def squad_count(db, room_id, branch_id):
    return db.execute(
        "SELECT COUNT(*) c FROM room_players WHERE room_id=? AND status='sold'"
        " AND sold_to_branch_id=?", (room_id, branch_id)).fetchone()["c"]


def _timer_payload(room, now=None):
    """Timer state for the live screen / polling API.

    The deadline lives in the database as epoch seconds (server time is
    authoritative); clients only display deadline - server_now, corrected
    on every poll, so admin and every branch see the same countdown.
    """
    now = time.time() if now is None else now
    deadline = room["bidding_deadline"]
    paused_remaining = room["bidding_paused_remaining"]
    remaining = None
    paused = False
    if room["status"] == "live" and room["current_player_id"] and deadline:
        remaining = max(0.0, deadline - now)
    elif room["status"] == "stopped" and paused_remaining is not None:
        remaining = max(0.0, paused_remaining)
        paused = True
    return {
        "seconds_total": BIDDING_TIMER_SECONDS,
        "deadline": deadline if remaining is not None and not paused else None,
        "server_now": now,
        "remaining_seconds": (round(remaining, 3)
                              if remaining is not None else None),
        "paused": paused,
        "running": remaining is not None and not paused,
    }


def _close_current_player(db, room, force=None, now=None):
    """Close the player on the block and advance to the next one.

    Sold to the leading branch at the current bid (purse deducted), or
    unsold when nobody bid. `force` is the admin hammer ('sold'/'unsold');
    without it (timer expiry) the outcome follows the bids. Caller must
    hold the room transaction lock. Returns the outcome dict.
    """
    pid = room["current_player_id"]
    outcome = force or ("sold" if room["leading_branch_id"] else "unsold")
    if outcome == "sold":
        db.execute(
            "UPDATE room_players SET status='sold', sold_to_branch_id=?,"
            " sold_amount=? WHERE room_id=? AND player_id=?",
            (room["leading_branch_id"], room["current_bid"], room["id"], pid))
        db.execute(
            "UPDATE room_branches SET purse_remaining = purse_remaining - ?"
            " WHERE room_id=? AND branch_id=?",
            (room["current_bid"], room["id"], room["leading_branch_id"]))
    else:
        db.execute("UPDATE room_players SET status='unsold'"
                   " WHERE room_id=? AND player_id=?", (room["id"], pid))
    result = {"player_id": pid, "outcome": outcome,
              "branch_id": room["leading_branch_id"],
              "amount": room["current_bid"]}
    advance_to_next_player(db, room["id"], now=now)
    return result


def _expire_bidding_locked(db, room, now):
    """If the 10-second deadline has passed, close the player now.

    Caller must hold the transaction lock (begin_immediate with the room
    lock key), so a bid racing the expiry either lands before the
    deadline (and resets it) or sees the player already closed — never
    both. Returns the outcome dict, or None when time remains.
    """
    if (room["status"] == "live" and room["current_player_id"]
            and room["bidding_deadline"]
            and now >= room["bidding_deadline"]):
        return _close_current_player(db, room, now=now)
    return None


def expire_bidding_if_needed(room_id, now=None):
    """Process timer expiry for a room (called on every live view/poll).

    Also gives a legacy live room (created before the timer, no deadline
    stored) a fresh 10 seconds instead of closing its player instantly.
    Returns the expiry outcome dict, or None.
    """
    now = time.time() if now is None else now
    db = get_db()
    room = db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
    if room is None or room["status"] != "live" or not room["current_player_id"]:
        return None
    legacy = not room["bidding_deadline"] \
        and room["bidding_paused_remaining"] is None
    if not legacy and now < room["bidding_deadline"]:
        return None
    db.begin_immediate(lock_key=room_id)
    try:
        room = db.execute("SELECT * FROM rooms WHERE id=?",
                          (room_id,)).fetchone()
        outcome = None
        if room["status"] == "live" and room["current_player_id"]:
            if not room["bidding_deadline"] \
                    and room["bidding_paused_remaining"] is None:
                db.execute(
                    "UPDATE rooms SET bidding_deadline=? WHERE id=?",
                    (now + BIDDING_TIMER_SECONDS, room_id))
            else:
                outcome = _expire_bidding_locked(db, room, now)
        db.commit()
        return outcome
    except Exception:
        db.rollback()
        raise


def room_state(room_id):
    # Timer expiry is processed server-side before reading state, so the
    # page, the polling API and results all agree the moment time is up.
    expire_bidding_if_needed(room_id)
    db = get_db()
    room = get_room_or_404(room_id)
    current = None
    if room["current_player_id"]:
        current = db.execute("SELECT * FROM players WHERE id=?",
                             (room["current_player_id"],)).fetchone()
    leading = None
    if room["leading_branch_id"]:
        leading = db.execute("SELECT branch_name FROM users WHERE id=?",
                             (room["leading_branch_id"],)).fetchone()
    def rows(status, order="rp.order_no"):
        return db.execute(
            f"SELECT p.*, rp.status AS rp_status, rp.sold_amount, u.branch_name AS sold_branch"
            f" FROM room_players rp JOIN players p ON p.id=rp.player_id"
            f" LEFT JOIN users u ON u.id=rp.sold_to_branch_id"
            f" WHERE rp.room_id=? AND rp.status=? ORDER BY {order}",
            (room_id, status)).fetchall()
    branches = db.execute(
        "SELECT u.id, u.branch_name, rb.purse_remaining, rb.rules_ack FROM room_branches rb"
        " JOIN users u ON u.id=rb.branch_id WHERE rb.room_id=? ORDER BY u.branch_name",
        (room_id,)).fetchall()
    branch_rows = []
    for b in branches:
        branch_rows.append({**dict(b), "squad": squad_count(db, room_id, b["id"])})
    recent_bids = db.execute(
        "SELECT b.amount, b.created_at, p.name AS player_name,"
        " u.branch_name FROM bids b JOIN players p ON p.id=b.player_id"
        " JOIN users u ON u.id=b.branch_id WHERE b.room_id=?"
        " ORDER BY b.id DESC LIMIT 15", (room_id,)).fetchall()
    return {
        "room": room, "current": current, "timer": _timer_payload(room),
        "leading_branch": leading["branch_name"] if leading else None,
        "leading_branch_id": room["leading_branch_id"],
        "upcoming": rows("upcoming"), "sold": rows("sold"), "unsold": rows("unsold"),
        "branches": branch_rows, "recent_bids": recent_bids,
    }


def team_size_status(db, room_id):
    """(needs_reauction, unsold_count, branch squads) after the main auction."""
    branches = db.execute(
        "SELECT u.id, u.branch_name FROM room_branches rb JOIN users u ON u.id=rb.branch_id"
        " WHERE rb.room_id=?", (room_id,)).fetchall()
    squads = [{"branch": b["branch_name"], "squad": squad_count(db, room_id, b["id"])}
              for b in branches]
    unsold = db.execute(
        "SELECT COUNT(*) c FROM room_players WHERE room_id=? AND status='unsold'",
        (room_id,)).fetchone()["c"]
    needs = any(s["squad"] < TEAM_MIN for s in squads)
    return needs, unsold, squads


def reauction_status(db, room):
    """Admin re-auction option state: always visible to admin, enabled
    only when eligible, otherwise a clear reason it is disabled.

    Eligibility itself is unchanged: main auction finished, a team below
    TEAM_MIN, and unsold players remain. Only the admin decides.
    """
    needs, unsold_count, squads = team_size_status(db, room["id"])
    eligible = False
    if room["phase"] == "reauction" and room["status"] != "finished":
        reason = ("Re-auction is already running — unsold players are "
                  "coming up again now.")
    elif room["phase"] == "reauction" or room["reauction_approved"]:
        reason = "Re-auction already done for this room. Results are final."
    elif room["status"] != "finished":
        reason = ("Auction not finished yet — this button enables after the "
                  "main auction finishes, if a team is below "
                  f"{TEAM_MIN} players and unsold players remain.")
    elif not squads:
        reason = "No branch joined this room, so no re-auction is required."
    elif not needs:
        reason = (f"All teams have {TEAM_MIN}+ players — "
                  "no re-auction required. Results are final.")
    elif unsold_count == 0:
        reason = "No unsold players left for a re-auction."
    else:
        eligible = True
        reason = (f"A team is below {TEAM_MIN} players and {unsold_count} "
                  "unsold player(s) remain. Only you (admin) decide — "
                  "approve and the unsold players come up again one by "
                  "one with the 10-second timer.")
    return {"eligible": eligible, "reason": reason,
            "needs_reauction": needs, "unsold_count": unsold_count,
            "squads": squads}


def room_delete_status(room):
    """Admin Delete Room option state: always visible to admin, enabled
    for lobby / stopped / finished (older) rooms, disabled with a reason
    while the auction is running (rules step or live bidding), so a room
    can never be deleted from under a running auction."""
    if room["status"] in ("rules", "live"):
        return {"eligible": False,
                "reason": "Auction is running — stop or finish it before "
                          "deleting this room."}
    return {"eligible": True, "reason": ""}


def advance_to_next_player(db, room_id, now=None):
    """Move next upcoming player to current, or finish the auction.

    While bidding is live the next player immediately gets a fresh
    10-second timer; in the rules step no timer runs until the admin
    opens bidding.
    """
    now = time.time() if now is None else now
    nxt = db.execute(
        "SELECT player_id FROM room_players WHERE room_id=? AND status='upcoming'"
        " ORDER BY order_no LIMIT 1", (room_id,)).fetchone()
    if nxt:
        status = db.execute("SELECT status FROM rooms WHERE id=?",
                            (room_id,)).fetchone()["status"]
        deadline = now + BIDDING_TIMER_SECONDS if status == "live" else None
        db.execute("UPDATE room_players SET status='current' WHERE room_id=? AND player_id=?",
                   (room_id, nxt["player_id"]))
        db.execute("UPDATE rooms SET current_player_id=?, current_bid=0,"
                   " leading_branch_id=NULL, bidding_deadline=?,"
                   " bidding_paused_remaining=NULL WHERE id=?",
                   (nxt["player_id"], deadline, room_id))
    else:
        db.execute("UPDATE rooms SET status='finished', current_player_id=NULL,"
                   " current_bid=0, leading_branch_id=NULL,"
                   " bidding_deadline=NULL, bidding_paused_remaining=NULL"
                   " WHERE id=?", (room_id,))


# ---------------------------------------------------------------- public pages
@app.route("/")
def home():
    db = get_db()
    # Home page shows counts only — no room listing (rooms live on the
    # Auctions page / admin Auction Rooms page).
    stats = db.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM users WHERE role='branch') AS departments,"
        " (SELECT COUNT(*) FROM players WHERE fee_status='verified')"
        " AS registered_players,"
        " (SELECT COUNT(*) FROM rooms) AS auction_rooms,"
        " (SELECT COUNT(*) FROM room_players WHERE status='sold') AS players_sold"
    ).fetchone()
    return render_template("home.html", stats=stats)


@app.route("/auctions")
def auctions():
    rooms = []
    for row in get_db().execute(
            "SELECT r.*, (SELECT COUNT(*) FROM room_branches rb WHERE rb.room_id=r.id) AS joined"
            " FROM rooms r ORDER BY r.created_at DESC, r.id DESC").fetchall():
        room = dict(row)
        # Delete Room button state (rendered for admin only).
        room["delete"] = room_delete_status(row)
        rooms.append(room)
    return render_template("auctions.html", rooms=rooms)


@app.route("/players")
@login_required
def players_pool():
    # Only fee-verified applicants enter the public/auction pool.
    players = get_db().execute(
        "SELECT * FROM players WHERE fee_status='verified'"
        " ORDER BY created_at, id").fetchall()
    return render_template("players.html", players=players)


FEE_STATUS_LABELS = {
    "verified": "Verified",
    "paid_pending_verification": "Paid - waiting admin approval",
    "pending": "Pending",
    "rejected": "Rejected",
}


def _player_initials(name):
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


@app.route("/all-players")
@login_required
def all_players():
    """Players page: card gallery of everyone who has registered.

    Clicking a card shows that player's details. Gmail / payment details
    are admin-only — branch visitors never receive them; guests must log in first.
    The Players Pool (/players) stays fee-verified only, as before.
    """
    user = current_user()
    is_admin = bool(user and user["role"] == "admin")
    rows = get_db().execute(
        "SELECT p.*, "
        " (SELECT u.branch_name FROM room_players rp"
        "   JOIN users u ON u.id = rp.sold_to_branch_id"
        "   WHERE rp.player_id = p.id AND rp.status = 'sold'"
        "   ORDER BY rp.room_id DESC LIMIT 1) AS sold_branch,"
        " (SELECT rp.sold_amount FROM room_players rp"
        "   WHERE rp.player_id = p.id AND rp.status = 'sold'"
        "   ORDER BY rp.room_id DESC LIMIT 1) AS sold_amount,"
        " (SELECT r.name FROM room_players rp"
        "   JOIN rooms r ON r.id = rp.room_id"
        "   WHERE rp.player_id = p.id AND rp.status = 'sold'"
        "   ORDER BY rp.room_id DESC LIMIT 1) AS sold_room"
        " FROM players p"
        " ORDER BY CASE p.fee_status"
        "   WHEN 'verified' THEN 0"
        "   WHEN 'paid_pending_verification' THEN 1"
        "   WHEN 'pending' THEN 2"
        "   ELSE 3 END,"
        " p.name COLLATE NOCASE, p.id").fetchall()
    players = []
    for row in rows:
        player = dict(row)
        player["fee_label"] = FEE_STATUS_LABELS.get(
            player["fee_status"], player["fee_status"])
        player["initials"] = _player_initials(player["name"])
        player["registered_on"] = (player["created_at"] or "")[:10]
        if not is_admin:
            # Privacy: contact + payment details never leave the server
            # for branch visitors.
            player["gmail"] = ""
            player["fee_txn_ref"] = ""
            player["fee_amount_snapshot"] = None
            player["fee_paid_at"] = None
            player["payment_copy"] = ""
            player["payment_copy_public_id"] = ""
        players.append(player)
    roles = [role for role in ROLES
             if any(p["role"] == role for p in players)]
    return render_template("registered_players.html", players=players,
                           roles=roles, is_admin=is_admin)


@app.route("/reports")
@login_required
def reports():
    rooms = get_db().execute(
        "SELECT r.*, (SELECT COUNT(*) FROM room_players rp WHERE rp.room_id=r.id"
        " AND rp.status='sold') AS sold_count FROM rooms r"
        " ORDER BY r.created_at DESC, r.id DESC").fetchall()
    return render_template("reports.html", rooms=rooms)


@app.route("/rooms/<int:room_id>/results")
def results(room_id):
    state = room_state(room_id)
    reauction = reauction_status(get_db(), state["room"])
    return render_template("results.html", state=state,
                           needs_reauction=reauction["needs_reauction"],
                           unsold_count=reauction["unsold_count"],
                           squads=reauction["squads"], reauction=reauction,
                           team_min=TEAM_MIN, team_max=TEAM_MAX)


@app.route("/uploads/<filename>")
def uploaded_photo(filename):
    if filename != secure_filename(filename):
        abort(404)
    return send_from_directory(UPLOAD_DIR, filename)



# ------------------------------------------------------- player photo storage
# Production (Render free) stores player photos on Cloudinary so they survive
# restarts/redeploys: set CLOUDINARY_URL (cloudinary://key:secret@cloud_name)
# OR CLOUDINARY_CLOUD_NAME + CLOUDINARY_API_KEY + CLOUDINARY_API_SECRET in
# Render -> Environment. Without them photos save to the local uploads folder
# exactly as before (local dev + tests). Signed REST upload via stdlib only,
# so no extra dependency. The DB photo field holds the Cloudinary secure_url
# (or the old local filename); photo_public_id holds the Cloudinary public_id
# so the asset can be deleted with the player.
CLOUDINARY_FOLDER = "npl-players"
CLOUDINARY_PAYMENT_FOLDER = "npl-payment-copies"


def cloudinary_config(env=None):
    """{'cloud_name','api_key','api_secret'} when Cloudinary is configured."""
    env = os.environ if env is None else env
    url = (env.get("CLOUDINARY_URL") or "").strip()
    if url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme == "cloudinary" and parsed.hostname \
                and parsed.username and parsed.password:
            return {"cloud_name": parsed.hostname,
                    "api_key": urllib.parse.unquote(parsed.username),
                    "api_secret": urllib.parse.unquote(parsed.password)}
        return None
    cloud = (env.get("CLOUDINARY_CLOUD_NAME") or "").strip()
    key = (env.get("CLOUDINARY_API_KEY") or "").strip()
    secret = (env.get("CLOUDINARY_API_SECRET") or "").strip()
    if cloud and key and secret:
        return {"cloud_name": cloud, "api_key": key, "api_secret": secret}
    return None


def _cloudinary_signature(params, api_secret):
    to_sign = "&".join(f"{k}={params[k]}" for k in sorted(params))
    return hashlib.sha1((to_sign + api_secret).encode()).hexdigest()


def _cloudinary_post(config, action, fields, file_part=None, opener=None):
    """Signed multipart POST to the Cloudinary Upload API; returns JSON."""
    boundary = "----npl" + secrets.token_hex(16)
    body = b""
    for name, value in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="{name}"\r\n\r\n{value}\r\n').encode()
    if file_part is not None:
        filename, data, content_type = file_part
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="file"; filename="{filename}"\r\n'
                 f"Content-Type: {content_type}\r\n\r\n").encode()
        body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    url = (f"https://api.cloudinary.com/v1_1/{config['cloud_name']}"
           f"/image/{action}")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    open_url = opener or urllib.request.urlopen
    with open_url(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def cloudinary_upload(data, filename, content_type="image/jpeg",
                      config=None, opener=None, folder=CLOUDINARY_FOLDER):
    """Upload image bytes; returns (secure_url, public_id). Raises on failure."""
    config = config or cloudinary_config()
    if not config:
        raise ValueError("Cloudinary is not configured")
    public_id = f"{folder}/{secrets.token_hex(12)}"
    params = {"public_id": public_id, "timestamp": str(int(time.time()))}
    fields = {**params, "api_key": config["api_key"],
              "signature": _cloudinary_signature(params, config["api_secret"])}
    result = _cloudinary_post(config, "upload", fields,
                              (filename, data, content_type), opener)
    secure_url = result.get("secure_url") or result.get("url") or ""
    if not secure_url:
        raise ValueError("Cloudinary upload returned no URL")
    return secure_url, result.get("public_id") or public_id


def cloudinary_destroy(public_id, config=None, opener=None):
    """Best-effort delete of a Cloudinary asset; never raises."""
    config = config or cloudinary_config()
    if not config or not public_id:
        return False
    try:
        params = {"public_id": public_id, "timestamp": str(int(time.time()))}
        fields = {**params, "api_key": config["api_key"],
                  "signature": _cloudinary_signature(params,
                                                     config["api_secret"])}
        result = _cloudinary_post(config, "destroy", fields, None, opener)
        return result.get("result") in ("ok", "not found")
    except Exception:
        app.logger.exception("Cloudinary delete failed for %s", public_id)
        return False


def cloudinary_public_id_from_url(url):
    """Derive public_id from a Cloudinary delivery URL, else ''."""
    match = re.search(r"/image/upload/(?:v\d+/)?(.+?)\.[A-Za-z0-9]+$",
                      url or "")
    return match.group(1) if match else ""


def photo_url(photo):
    """Display URL for a stored photo: Cloudinary URL as-is, else local file."""
    photo = (photo or "").strip()
    if not photo:
        return ""
    if photo.startswith(("http://", "https://")):
        return photo
    return url_for("uploaded_photo", filename=photo)


app.jinja_env.globals["photo_url"] = photo_url


def _store_upload(upload, generated_name, folder):
    """Store an uploaded image permanently; returns (stored, public_id).

    Cloudinary when configured (secure_url + public_id), else the local
    uploads folder. Raises on Cloudinary failure so the caller can ask
    the player to retry instead of saving an ephemeral file.
    """
    if cloudinary_config():
        upload.seek(0)
        return cloudinary_upload(upload.read(), generated_name,
                                 upload.mimetype or "image/jpeg",
                                 folder=folder)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    upload.seek(0)
    upload.save(os.path.join(UPLOAD_DIR, generated_name))
    return generated_name, ""


def _remove_stored_upload(stored, public_id=""):
    """Best-effort removal of a stored photo/payment copy; never raises."""
    if not stored:
        return
    public_id = public_id or cloudinary_public_id_from_url(stored)
    if public_id:
        cloudinary_destroy(public_id)
        return
    name = os.path.basename(stored)
    if name and name == stored:
        try:
            os.remove(os.path.join(UPLOAD_DIR, name))
        except OSError:
            pass


def _upload_error(upload, label, required=False):
    """Validate an image upload (PNG/JPG/WEBP/GIF, max 2 MB)."""
    if not upload or not upload.filename:
        return f"Upload your {label}." if required else ""
    ext = upload.filename.rsplit(".", 1)[-1].lower() \
        if "." in upload.filename else ""
    if ext not in ALLOWED_PHOTO_EXT:
        return f"{label.capitalize()} must be a PNG, JPG, JPEG, WEBP or GIF image."
    try:
        upload.seek(0, os.SEEK_END)
        size = upload.tell()
        upload.seek(0)
    except Exception:
        size = 0
    if size > 2 * 1024 * 1024:
        return f"{label.capitalize()} is too large - max 2 MB."
    return ""


# ------------------------------------------------- separate Register webpage
@app.route("/register-player/check-usn")
def register_check_usn():
    """Step-1 duplicate-USN check for the two-step registration page."""
    if current_user():
        return jsonify({"error": "logged-in accounts cannot register"}), 403
    usn = request.args.get("usn", "").strip().upper()
    if not re.fullmatch(r"[A-Za-z0-9]{5,20}", usn):
        return jsonify({"valid": False, "exists": False})
    # A rejected player may register again with the same USN and upload
    # the correct payment copy + UTR for admin approval.
    exists = bool(get_db().execute(
        "SELECT 1 FROM players WHERE usn=? AND fee_status<>'rejected'",
        (usn,)).fetchone())
    return jsonify({"valid": True, "exists": exists})


@app.route("/register-player", methods=["GET", "POST"])
def register_player():
    """Standalone player registration page (separate webpage).

    The applicant pays the registration fee while registering. When the
    admin has set a fee, the applicant pays by UPI to the college UPI ID
    shown on the page and must upload the payment copy (screenshot),
    enter the 12-digit UTR and confirm payment. The registration is
    then Paid - waiting admin approval: NOT verified and NOT in the
    pool until the admin checks the payment copy + UTR and approves.
    Only admin-approved (verified) players enter the pool. A rejected
    player may register again with the same USN and re-upload.
    If no fee is set yet, registration is saved as fee-pending.
    Backend-linked to Admin -> Registered Players.

    Only students/guests (logged out) register as players. Department
    accounts can never register as players — they only bid. The admin
    watches only and cannot register as a player either.
    """
    user = current_user()
    if user:
        if user["role"] == "branch":
            flash("Department accounts cannot register as players. "
                  "Departments can only bid. Logout to register as a player.",
                  "error")
        else:
            flash("Admin accounts cannot register as players. "
                  "Admin watches only. Logout to register as a player.",
                  "error")
        return redirect(url_for("auctions"))
    db = get_db()
    fee = fee_settings(db)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        usn = request.form.get("usn", "").strip().upper()
        gmail = request.form.get("gmail", "").strip().lower()
        role = request.form.get("role", "Other").strip()
        txn_ref = normalize_utr(request.form.get("fee_txn_ref", ""))
        fee_confirmed = request.form.get("fee_confirmed") == "yes"
        payment_method = request.form.get("payment_method", "utr").strip()
        use_razorpay = payment_method == "razorpay"
        errors = []
        if len(name) < 2:
            errors.append("Enter your full name.")
        if not re.fullmatch(r"[A-Za-z0-9]{5,20}", usn):
            errors.append("Enter a valid USN (letters and numbers, 5-20 characters).")
        if not re.fullmatch(r"[^@\s]+@gmail\.com", gmail):
            errors.append("Enter a valid Gmail address (ending in @gmail.com).")
        if role not in ROLES:
            role = "Other"
        if use_razorpay:
            if fee["fee_amount_value"] <= 0:
                errors.append("Entry fee amount is to be confirmed by admin "
                              "before Razorpay payment.")
            elif not razorpay_config()["configured"]:
                errors.append("Razorpay payment is not configured yet. "
                              "Pay by the UPI QR scanner and enter the "
                              "12-digit UTR instead.")
        elif fee["fee_amount_value"] > 0:
            if not fee_confirmed:
                errors.append(
                    f"Pay the registration fee ({fee['fee_amount']}) and tick "
                    f"\"I have paid {fee['fee_amount']}\" to complete registration.")
            if not valid_utr(txn_ref):
                errors.append(
                    "Enter the 12-digit UTR (transaction / reference ID) from "
                    "your UPI payment — exactly 12 numbers, no letters. "
                    "Registration is not complete without payment.")
            _pc_error = _upload_error(request.files.get("payment_copy"),
                                      "payment copy", required=True)
            if _pc_error:
                errors.append(
                    _pc_error + " Upload the payment copy (screenshot) "
                    "with the UTR - admin approves only after checking it.")
        photo_name = ""
        photo = request.files.get("photo")
        _photo_error = _upload_error(photo, "photo")
        if _photo_error:
            errors.append(_photo_error)
        elif photo and photo.filename:
            ext = photo.filename.rsplit(".", 1)[-1].lower()
            photo_name = f"{secrets.token_hex(12)}.{ext}"
        payment_copy_name = ""
        payment_copy = request.files.get("payment_copy")
        if (not use_razorpay and fee["fee_amount_value"] > 0
                and payment_copy and payment_copy.filename
                and not _upload_error(payment_copy, "payment copy")):
            ext = payment_copy.filename.rsplit(".", 1)[-1].lower()
            payment_copy_name = f"{secrets.token_hex(12)}.{ext}"
        existing = None
        if not errors:
            existing = db.execute(
                "SELECT * FROM players WHERE usn=?", (usn,)).fetchone()
            if existing:
                # Retry: unpaid Razorpay (pending/rejected) may create a
                # fresh order; a REJECTED UTR player may register again
                # with the same USN and re-upload payment copy + UTR.
                # Verified / waiting-approval players are registered.
                retryable = (
                    (use_razorpay and existing["fee_status"] in
                     ("pending", "rejected"))
                    or (not use_razorpay
                        and existing["fee_status"] == "rejected"))
                if not retryable:
                    errors.append("This USN is already registered.")
                    existing = None
        if not errors and not use_razorpay and txn_ref and db.execute(
                "SELECT 1 FROM players WHERE fee_txn_ref=? AND fee_txn_ref<>''"
                " AND id<>?",
                (txn_ref, existing["id"] if existing else -1)).fetchone():
            errors.append("This UTR is already used for another registration. "
                          "Each payment UTR can be used only once.")
        if errors:
            for e in errors:
                flash(e, "error")
            detail_error = any(
                key in e for e in errors
                for key in ("full name", "valid USN", "valid Gmail", "Photo",
                            "already registered"))
            return render_template(
                "register_player.html", roles=ROLES,
                start_step=1 if detail_error else 2,
                form={"name": name, "usn": usn, "gmail": gmail, "role": role,
                      "fee_txn_ref": txn_ref, "fee_confirmed": fee_confirmed})
        photo_public_id = ""
        payment_copy_public_id = ""
        _stored = []
        try:
            if photo_name:
                photo_name, photo_public_id = _store_upload(
                    photo, photo_name, CLOUDINARY_FOLDER)
                _stored.append((photo_name, photo_public_id))
            if payment_copy_name:
                payment_copy_name, payment_copy_public_id = _store_upload(
                    payment_copy, payment_copy_name,
                    CLOUDINARY_PAYMENT_FOLDER)
                _stored.append((payment_copy_name,
                                payment_copy_public_id))
        except Exception:
            app.logger.exception("Upload failed (photo/payment copy)")
            for _stored_name, _stored_pid in _stored:
                _remove_stored_upload(_stored_name, _stored_pid)
            flash("Upload failed. Please try registering again with "
                  "your photo and payment copy.", "error")
            return render_template(
                "register_player.html", roles=ROLES, start_step=2,
                form={"name": name, "usn": usn, "gmail": gmail,
                      "role": role, "fee_txn_ref": txn_ref,
                      "fee_confirmed": fee_confirmed})
        base_price = global_base_price(db)
        if use_razorpay:
            # Pending registration first — never verified before payment
            # success. Exact admin amount is locked in the Razorpay order.
            if existing:
                db.execute(
                    "UPDATE players SET name=?, gmail=?, role=?,"
                    " photo=?, photo_public_id=?, base_price=?,"
                    " fee_status='pending', fee_paid=0,"
                    " fee_amount_snapshot=?, fee_txn_ref='',"
                    " payment_copy='', payment_copy_public_id='',"
                    " razorpay_payment_id='', fee_paid_at=NULL,"
                    " fee_verified_at=NULL, fee_verification_method='',"
                    " confirmation_mail_sent=0,"
                    " confirmation_mail_sent_at=NULL"
                    " WHERE id=?",
                    (name, gmail, role,
                     photo_name or existing["photo"],
                     photo_public_id or existing["photo_public_id"],
                     base_price, fee["fee_amount_value"], existing["id"]))
                player_id = existing["id"]
            else:
                db.execute(
                    "INSERT INTO players(name,usn,gmail,photo,photo_public_id,"
                    "role,base_price,fee_status,fee_amount_snapshot)"
                    " VALUES(?,?,?,?,?,?,?,'pending',?)",
                    (name, usn, gmail, photo_name, photo_public_id, role,
                     base_price, fee["fee_amount_value"]))
                player_id = db.execute(
                    "SELECT id FROM players WHERE usn=?",
                    (usn,)).fetchone()["id"]
            db.commit()
            try:
                order = razorpay_create_order(
                    fee["fee_amount_value"],
                    receipt=f"npl-{player_id}-{int(time.time())}",
                    notes={"usn": usn, "player_id": str(player_id)})
            except Exception:
                app.logger.exception("Razorpay order creation failed")
                flash("Razorpay payment could not be started. Your "
                      "registration is saved as pending — register again "
                      "with the same USN to retry payment, or pay by the "
                      "UPI QR scanner.", "error")
                return redirect(url_for("register_player"))
            db.execute("UPDATE players SET razorpay_order_id=? WHERE id=?",
                       (order["id"], player_id))
            db.commit()
            player = db.execute("SELECT * FROM players WHERE id=?",
                                (player_id,)).fetchone()
            cfg = razorpay_config()
            return render_template(
                "razorpay_checkout.html", player=player,
                razorpay_key_id=cfg["key_id"],
                razorpay_order_id=order["id"],
                razorpay_amount_paise=razorpay_amount_paise(
                    fee["fee_amount_value"]),
                razorpay_test_mode=cfg["test_mode"])
        if fee["fee_amount_value"] > 0:
            if existing:
                # Rejected player re-registering: same row, fresh payment
                # copy + UTR, back to waiting admin approval.
                _old_assets = [
                    (existing["payment_copy"],
                     existing["payment_copy_public_id"])]
                if photo_name:
                    _old_assets.append((existing["photo"],
                                        existing["photo_public_id"]))
                db.execute(
                    "UPDATE players SET name=?, gmail=?, role=?,"
                    " photo=?, photo_public_id=?,"
                    " payment_copy=?, payment_copy_public_id=?,"
                    " base_price=?, fee_status='paid_pending_verification',"
                    " fee_paid=1, fee_amount_snapshot=?, fee_txn_ref=?,"
                    " fee_paid_at=datetime('now'), fee_verified_at=NULL,"
                    " fee_verification_method='', razorpay_order_id='',"
                    " razorpay_payment_id='', confirmation_mail_sent=0,"
                    " confirmation_mail_sent_at=NULL WHERE id=?",
                    (name, gmail, role,
                     photo_name or existing["photo"],
                     photo_public_id or existing["photo_public_id"],
                     payment_copy_name, payment_copy_public_id,
                     base_price, fee["fee_amount_value"], txn_ref,
                     existing["id"]))
                db.commit()
                for _old_name, _old_pid in _old_assets:
                    if _old_name and _old_name not in (
                            photo_name, payment_copy_name):
                        _remove_stored_upload(_old_name, _old_pid)
            else:
                db.execute(
                    "INSERT INTO players(name,usn,gmail,photo,photo_public_id,"
                    "payment_copy,payment_copy_public_id,role,base_price,"
                    "fee_status,fee_paid,fee_amount_snapshot,fee_txn_ref,"
                    "fee_paid_at) VALUES(?,?,?,?,?,?,?,?,?,"
                    "'paid_pending_verification',1,?,?,datetime('now'))",
                    (name, usn, gmail, photo_name, photo_public_id,
                     payment_copy_name, payment_copy_public_id, role,
                     base_price, fee["fee_amount_value"], txn_ref))
            message = ("Registration submitted. Payment copy and UTR "
                       "received - waiting admin approval. You will enter "
                       "the Players Pool only after the admin approves.")
        else:
            db.execute(
                "INSERT INTO players(name,usn,gmail,photo,photo_public_id,role,"
                "base_price,fee_status) VALUES(?,?,?,?,?,?,?,'pending')",
                (name, usn, gmail, photo_name, photo_public_id, role, base_price))
            message = ("Registration saved. The registration fee amount is to "
                       "be confirmed by the admin, so your fee status is pending. "
                       "You will enter the auction pool after fee verification.")
        db.commit()
        # Registration + payment-copy email to the Gmail the player gave
        # (name, USN, role, amount paid, UTR, payment status). Failure or
        # missing email config never breaks the saved registration, and
        # the message claims "email sent" only when it really was sent.
        saved = db.execute("SELECT * FROM players WHERE usn=?",
                           (usn,)).fetchone()
        player_email = dict(saved) if saved else {
            "name": name, "usn": usn, "gmail": gmail, "role": role,
            "fee_status": ("paid_pending_verification"
                           if fee["fee_amount_value"] > 0 else "pending"),
            "fee_verification_method": "",
            "fee_amount_snapshot": fee["fee_amount_value"] or None,
            "fee_txn_ref": txn_ref}
        if fee["fee_amount_value"] > 0 and txn_ref and fee_confirmed:
            # Submission mail: payment copy + UTR received, waiting
            # admin approval (not verified yet).
            try:
                email_sent = send_registration_confirmation(player_email)
            except Exception:
                app.logger.exception("Submission email failed for %s", gmail)
                email_sent = False
            message += _email_flash_suffix(
                email_sent, gmail, "registration and payment-copy email")
        else:
            message += (" Your confirmation email will be sent after you "
                        "complete the entry fee payment.")
        flash(message, "success")
        return redirect(url_for("register_player"))
    return render_template("register_player.html", roles=ROLES, form={},
                           start_step=1)


def _razorpay_auto_verify(db, player, payment_id):
    """Mark verified (once) + send registration/payment-verified mail."""
    first = razorpay_mark_verified(db, player, payment_id)
    saved = db.execute("SELECT * FROM players WHERE id=?",
                       (player["id"],)).fetchone()
    if saved is not None:
        # Sends on first transition; on callback/webhook retry it sends
        # only if the first mail failed (flag), never a duplicate.
        send_verified_confirmation_mail(db, dict(saved))
    return first


@app.route("/razorpay/verify", methods=["POST"])
def razorpay_verify():
    """Checkout callback: verify signature, then auto-verify the player.

    Automatic verification happens at payment time only — a bad/missing
    signature never verifies anyone; the pending registration can retry.
    """
    order_id = request.form.get("razorpay_order_id", "").strip()
    payment_id = request.form.get("razorpay_payment_id", "").strip()
    signature = request.form.get("razorpay_signature", "").strip()
    db = get_db()
    player = db.execute(
        "SELECT * FROM players WHERE razorpay_order_id=? AND razorpay_order_id<>''",
        (order_id,)).fetchone() if order_id else None
    if player is None or not razorpay_verify_checkout_signature(
            order_id, payment_id, signature):
        flash("Razorpay payment could not be verified. If money was "
              "debited, wait a few minutes — the webhook may still confirm "
              "it — or register again with the same USN to retry payment.",
              "error")
        return redirect(url_for("register_player"))
    _razorpay_auto_verify(db, player, payment_id)
    flash("Payment successful and verified automatically. You are "
          "registered for the Nagarjuna Premier League and are now in "
          "the Players Pool.", "success")
    return redirect(url_for("register_player"))


@app.route("/razorpay/webhook", methods=["POST"])
def razorpay_webhook():
    """Backup auto-verification from Razorpay webhooks (idempotent).

    Configure in Razorpay Dashboard → Webhooks:
    https://nagarjuna-premier-league.onrender.com/razorpay/webhook
    with events payment.captured and order.paid, and set
    RAZORPAY_WEBHOOK_SECRET in Render to the webhook secret.
    """
    raw = request.get_data(cache=True) or b""
    if not razorpay_verify_webhook_signature(
            raw, request.headers.get("X-Razorpay-Signature", "")):
        return jsonify({"ok": False, "error": "invalid signature"}), 400
    try:
        payload = json.loads(raw.decode() or "{}")
    except ValueError:
        return jsonify({"ok": False, "error": "invalid json"}), 400
    event = payload.get("event", "")
    if event not in ("payment.captured", "order.paid"):
        return jsonify({"ok": True, "ignored": event})
    entity = ((payload.get("payload") or {}).get("payment") or {}).get(
        "entity") or {}
    if not entity and event == "order.paid":
        entity = ((payload.get("payload") or {}).get("order") or {}).get(
            "entity") or {}
        payment_id = entity.get("id", "") if str(
            entity.get("id", "")).startswith("pay_") else ""
        order_id = entity.get("id", "")
    else:
        payment_id = entity.get("id", "")
        order_id = entity.get("order_id", "")
    amount_paise = entity.get("amount")
    db = get_db()
    player = db.execute(
        "SELECT * FROM players WHERE razorpay_order_id=? AND razorpay_order_id<>''",
        (order_id,)).fetchone() if order_id else None
    if player is None:
        return jsonify({"ok": True, "ignored": "unknown order"})
    if amount_paise is not None and int(amount_paise) != razorpay_amount_paise(
            player["fee_amount_snapshot"]):
        app.logger.warning("Razorpay webhook amount mismatch for order %s",
                           order_id)
        return jsonify({"ok": False, "error": "amount mismatch"}), 400
    if payment_id:
        _razorpay_auto_verify(db, player, payment_id)
    return jsonify({"ok": True})


# ---------------------------------------------------------------- auth
# Dummy hash so unknown usernames take the same verify path as real ones.
_DUMMY_PASSWORD_HASH = generate_password_hash(
    "not-a-real-password", method="pbkdf2:sha256:1000")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        # Authentication is against the database login row only (hashed
        # password, active flag) — never a hardcoded/env comparison.
        user = get_db().execute(
            "SELECT * FROM users WHERE LOWER(username)=?",
            (username,)).fetchone()
        stored_hash = user["password_hash"] if user else _DUMMY_PASSWORD_HASH
        try:
            password_ok = check_password_hash(stored_hash, password)
        except (TypeError, ValueError):
            password_ok = False
        if user and user["is_active"] == 1 and password_ok:
            session.clear()
            session["user_id"] = user["id"]
            session["csrf_token"] = secrets.token_hex(16)
            nxt = request.form.get("next") or ""
            if nxt.startswith("/") and not nxt.startswith("//"):
                return redirect(nxt)
            return redirect(url_for("admin_dashboard" if user["role"] == "admin" else "auctions"))
        flash("Wrong username or password.", "error")
    return render_template("login.html", next=request.args.get("next", ""))


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    return redirect(url_for("home"))


# ---------------------------------------------------------------- lobby / rules
@app.route("/rooms/<int:room_id>/lobby")
@login_required
def lobby(room_id):
    state = room_state(room_id)
    user = current_user()
    joined = any(b["id"] == user["id"] for b in state["branches"])
    reauction = (reauction_status(get_db(), state["room"])
                 if user["role"] == "admin" else None)
    return render_template("lobby.html", state=state, joined=joined,
                           reauction=reauction)


@app.route("/rooms/<int:room_id>/join", methods=["POST"])
@branch_required
def join_room(room_id):
    db = get_db()
    room = get_room_or_404(room_id)
    user = current_user()
    db.execute(
        "INSERT OR IGNORE INTO room_branches(room_id,branch_id,purse_remaining)"
        " VALUES(?,?,?)", (room_id, user["id"], room["purse"]))
    db.commit()
    flash(f"{user['branch_name']} joined {room['name']}.", "success")
    if room["status"] in ("rules", "live", "stopped"):
        return redirect(url_for("rules", room_id=room_id))
    return redirect(url_for("lobby", room_id=room_id))


@app.route("/rooms/<int:room_id>/rules", methods=["GET", "POST"])
@branch_required
def rules(room_id):
    """Rules are shown FIRST when the auction starts, before bidding."""
    db = get_db()
    room = get_room_or_404(room_id)
    user = current_user()
    member = db.execute(
        "SELECT * FROM room_branches WHERE room_id=? AND branch_id=?",
        (room_id, user["id"])).fetchone()
    if member is None:
        flash("Join the room first.", "error")
        return redirect(url_for("lobby", room_id=room_id))
    if request.method == "POST":
        db.execute("UPDATE room_branches SET rules_ack=1 WHERE room_id=? AND branch_id=?",
                   (room_id, user["id"]))
        db.commit()
        return redirect(url_for("live_auction", room_id=room_id))
    return render_template("rules.html", room=room, already_ack=bool(member["rules_ack"]))


# ---------------------------------------------------------------- live auction
@app.route("/rooms/<int:room_id>/live")
@login_required
def live_auction(room_id):
    user = current_user()
    state = room_state(room_id)
    room = state["room"]
    my = None
    if user["role"] == "branch":
        my = next((b for b in state["branches"] if b["id"] == user["id"]), None)
        if my is None:
            flash("Join the room first.", "error")
            return redirect(url_for("lobby", room_id=room_id))
        if room["status"] in ("rules", "live", "stopped") and not my["rules_ack"]:
            return redirect(url_for("rules", room_id=room_id))
    reauction = reauction_status(get_db(), room)
    return render_template("live.html", state=state, my=my,
                           needs_reauction=reauction["needs_reauction"],
                           unsold_count=reauction["unsold_count"],
                           squads=reauction["squads"], reauction=reauction,
                           team_min=TEAM_MIN, team_max=TEAM_MAX)


@app.route("/api/rooms/<int:room_id>/state")
@login_required
def api_state(room_id):
    state = room_state(room_id)
    room, cur = state["room"], state["current"]
    def slim(rows, sold=False):
        out = []
        for r in rows:
            item = {"name": r["name"], "usn": r["usn"], "role": r["role"],
                    "base_price": r["base_price"],
                    "photo": photo_url(r["photo"])}
            if sold:
                item.update({"branch": r["sold_branch"], "amount": r["sold_amount"]})
            out.append(item)
        return out
    return jsonify({
        "status": room["status"], "phase": room["phase"],
        "current": ({"id": cur["id"], "name": cur["name"], "usn": cur["usn"],
                     "role": cur["role"], "base_price": cur["base_price"],
                     "photo": photo_url(cur["photo"])}
                    if cur else None),
        "current_bid": room["current_bid"], "leading_branch": state["leading_branch"],
        "timer": state["timer"],
        "upcoming": slim(state["upcoming"]), "sold": slim(state["sold"], sold=True),
        "unsold": slim(state["unsold"]),
        "branches": [{"branch": b["branch_name"], "purse_remaining": b["purse_remaining"],
                      "squad": b["squad"],
                      "leading": b["id"] == state["leading_branch_id"]}
                     for b in state["branches"]],
        "recent_bids": [{"player": b["player_name"], "branch": b["branch_name"],
                         "amount": b["amount"], "time": b["created_at"]}
                        for b in state["recent_bids"]],
    })


@app.route("/rooms/<int:room_id>/bid", methods=["POST"])
@branch_required
def place_bid(room_id):
    user = current_user()
    # The live page submits with fetch for instant feedback; a plain form
    # post (no JavaScript) keeps the flash + redirect behaviour.
    wants_json = (request.headers.get("X-Requested-With") == "fetch"
                  or "application/json" in request.headers.get("Accept", ""))

    def bid_reply(ok, message, room=None, status=200):
        if wants_json:
            payload = {"ok": ok, "message": message}
            if room is not None:
                payload.update({
                    "current_bid": room["current_bid"],
                    "leading_branch_id": room["leading_branch_id"],
                    "timer": _timer_payload(room),
                })
            return jsonify(payload), status
        flash(message, "success" if ok else "error")
        return redirect(url_for("live_auction", room_id=room_id))

    try:
        amount = int(request.form.get("amount", ""))
        if amount <= 0:
            raise ValueError
    except ValueError:
        return bid_reply(False, "Enter a bid amount in points.", status=400)
    db = get_db()
    # BEGIN IMMEDIATE takes the write lock first, so two simultaneous bids
    # cannot both be accepted at the same price.
    db.begin_immediate(lock_key=room_id)
    try:
        room = db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
        if room is None:
            db.rollback(); abort(404, "Auction room not found.")
        member = db.execute(
            "SELECT * FROM room_branches WHERE room_id=? AND branch_id=?",
            (room_id, user["id"])).fetchone()
        player = None
        if room["current_player_id"]:
            player = db.execute("SELECT * FROM players WHERE id=?",
                                (room["current_player_id"],)).fetchone()
        # Timer expiry inside the same locked transaction as the bid:
        # a bid at/after the deadline closes the player (sold to the
        # leader / unsold) and is rejected — it can never slip in late
        # or land on the next player.
        expired = _expire_bidding_locked(db, room, time.time())
        if expired:
            room = db.execute("SELECT * FROM rooms WHERE id=?",
                              (room_id,)).fetchone()
            db.commit()
            return bid_reply(
                False,
                "Time up! The 10-second timer ended — bidding closed "
                + ("and the player is SOLD to the leading branch."
                   if expired["outcome"] == "sold"
                   else "and the player is UNSOLD."),
                room=room, status=409)
        # The bid form carries the player it was placed for: if that
        # player already closed (timer expiry / hammer) the bid is
        # rejected instead of accidentally landing on the next player.
        bid_player_id = request.form.get("player_id", "")
        if (bid_player_id and player is not None
                and bid_player_id != str(player["id"])):
            db.rollback()
            return bid_reply(
                False,
                "That player is already closed — bidding has moved to "
                "the next player. Check the timer and bid again.",
                room=room, status=409)
        error = None
        if room["status"] != "live" or player is None:
            error = "Bidding is not open right now."
        elif member is None:
            error = "Your branch has not joined this room."
        elif not member["rules_ack"]:
            error = "Read and accept the rules first."
        elif room["leading_branch_id"] == user["id"]:
            error = "Your branch is already leading this bid."
        elif squad_count(db, room_id, user["id"]) >= TEAM_MAX:
            error = f"Squad is full (max {TEAM_MAX} players)."
        elif room["current_bid"] == 0 and amount < player["base_price"]:
            error = f"First bid must be at least the base price ({player['base_price']} points)."
        elif room["current_bid"] > 0 and amount <= room["current_bid"]:
            error = f"Bid must be more than the current bid ({room['current_bid']} points)."
        elif amount > member["purse_remaining"]:
            error = f"Bid is more than your remaining purse ({member['purse_remaining']} points)."
        if error:
            db.rollback()
            return bid_reply(False, error, room=room, status=400)
        db.execute("INSERT INTO bids(room_id,player_id,branch_id,amount) VALUES(?,?,?,?)",
                   (room_id, player["id"], user["id"], amount))
        # Every successful bid resets the countdown to a full 10 seconds.
        db.execute("UPDATE rooms SET current_bid=?, leading_branch_id=?,"
                   " bidding_deadline=?, bidding_paused_remaining=NULL"
                   " WHERE id=?",
                   (amount, user["id"],
                    time.time() + BIDDING_TIMER_SECONDS, room_id))
        room = db.execute("SELECT * FROM rooms WHERE id=?",
                          (room_id,)).fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return bid_reply(
        True,
        f"Bid placed: {amount} points for {player['name']}. "
        "Timer reset to 10 seconds.",
        room=room)


@app.route("/my-squad")
@branch_required
def my_squad():
    user = current_user()
    db = get_db()
    squads = []
    for room in db.execute(
            "SELECT r.*, rb.purse_remaining FROM rooms r JOIN room_branches rb"
            " ON rb.room_id=r.id WHERE rb.branch_id=? ORDER BY r.id DESC",
            (user["id"],)).fetchall():
        players = db.execute(
            "SELECT p.*, rp.sold_amount FROM room_players rp JOIN players p"
            " ON p.id=rp.player_id WHERE rp.room_id=? AND rp.status='sold'"
            " AND rp.sold_to_branch_id=? ORDER BY rp.order_no",
            (room["id"], user["id"])).fetchall()
        my_bids = db.execute(
            "SELECT b.amount, b.created_at, p.name FROM bids b JOIN players p"
            " ON p.id=b.player_id WHERE b.room_id=? AND b.branch_id=?"
            " ORDER BY b.id DESC LIMIT 20", (room["id"], user["id"])).fetchall()
        squads.append({"room": room, "players": players, "bids": my_bids})
    return render_template("my_squad.html", squads=squads, team_min=TEAM_MIN, team_max=TEAM_MAX)


# ---------------------------------------------------------------- admin area
@app.route("/admin")
@admin_required
def admin_dashboard():
    """Counts, Registered Players link, base price and fee settings only.

    Creating rooms and the rooms list live on the separate Auction Rooms
    page (/admin/manage-rooms), reached from the admin More menu.
    """
    db = get_db()
    counts = {
        "players": db.execute("SELECT COUNT(*) c FROM players").fetchone()["c"],
        "verified_players": db.execute(
            "SELECT COUNT(*) c FROM players WHERE fee_status='verified'").fetchone()["c"],
        "pending_players": db.execute(
            "SELECT COUNT(*) c FROM players WHERE fee_status IN"
            " ('pending','paid_pending_verification')").fetchone()["c"],
        "rooms": db.execute("SELECT COUNT(*) c FROM rooms").fetchone()["c"],
        "branches": db.execute("SELECT COUNT(*) c FROM users WHERE role='branch'").fetchone()["c"],
    }
    return render_template("admin_dashboard.html", counts=counts,
                           global_base_price=global_base_price(db))


@app.route("/admin/manage-rooms")
@admin_required
def admin_rooms_page():
    """Auction Rooms page: create a room + rooms list. Admin only."""
    db = get_db()
    rooms = []
    for row in db.execute("SELECT * FROM rooms ORDER BY id DESC").fetchall():
        room = dict(row)
        room["reauction"] = reauction_status(db, row)
        room["delete"] = room_delete_status(row)
        rooms.append(room)
    return render_template("admin_rooms.html", rooms=rooms,
                           default_rules=DEFAULT_RULES)


@app.route("/admin/registered-players")
@admin_required
def admin_registered_players():
    """Admin view of registrations and who has paid the entry fee."""
    all_players = get_db().execute(
        "SELECT * FROM players ORDER BY created_at, id").fetchall()
    counts = {
        "total": len(all_players),
        "paid_waiting": sum(1 for p in all_players
                            if p["fee_status"] == "paid_pending_verification"),
        "verified": sum(1 for p in all_players if p["fee_status"] == "verified"),
        "pending": sum(1 for p in all_players if p["fee_status"] == "pending"),
        "rejected": sum(1 for p in all_players if p["fee_status"] == "rejected"),
    }
    fee_filter = request.args.get("fee", "all")
    status_by_filter = {
        "paid": "paid_pending_verification",
        "verified": "verified",
        "pending": "pending",
        "rejected": "rejected",
    }
    if fee_filter in status_by_filter:
        players = [p for p in all_players
                   if p["fee_status"] == status_by_filter[fee_filter]]
    else:
        fee_filter = "all"
        players = all_players
    # Search by USN (or name): partial, case-insensitive, combined with
    # the fee-status filter above. ?q= keeps the search on refresh; the
    # page also filters live in JS as the admin types.
    search_query = (request.args.get("q") or "").strip()
    if search_query:
        needle = search_query.lower()
        players = [p for p in players
                   if needle in (p["usn"] or "").lower()
                   or needle in (p["name"] or "").lower()]
    return render_template("admin_players.html", players=players,
                           total=len(all_players), counts=counts,
                           fee_filter=fee_filter,
                           search_query=search_query)


@app.route("/admin/players/<int:player_id>/fee/<action>", methods=["POST"])
@admin_required
def admin_fee_decision(player_id, action):
    """Admin approves (verify) or rejects a fee payment.

    UTR players upload payment copy + UTR and wait; ONLY this admin
    approval verifies them and puts them in the Players Pool, then the
    attractive confirmation mail is sent. Reject marks not verified,
    sends the action-needed mail, and the player may register again
    with the same USN and re-upload. Legacy verified rows stay verified;
    rejecting one removes it from the pool.
    """
    if action not in ("verify", "reject"):
        abort(404, "Unknown fee action.")
    db = get_db()
    player = db.execute("SELECT * FROM players WHERE id=?", (player_id,)).fetchone()
    if player is None:
        abort(404, "Player not found.")
    status = "verified" if action == "verify" else "rejected"
    already_verified = player["fee_status"] == "verified"
    if status == "verified" and not already_verified:
        db.execute(
            "UPDATE players SET fee_status='verified', fee_paid=1,"
            " fee_verified_at=datetime('now'),"
            " fee_verification_method='admin' WHERE id=?", (player_id,))
        db.commit()
    elif status == "rejected":
        db.execute(
            "UPDATE players SET fee_status='rejected', fee_paid=0,"
            " fee_verified_at=NULL, fee_verification_method='',"
            " confirmation_mail_sent=0, confirmation_mail_sent_at=NULL"
            " WHERE id=?", (player_id,))
        db.commit()
    saved = db.execute("SELECT * FROM players WHERE id=?",
                       (player_id,)).fetchone()
    player_email = dict(saved)
    if status == "verified":
        # Mail on transition to verified; re-verify of an already
        # verified player sends only if the confirmation mail had
        # failed earlier (flag), never a duplicate.
        email_sent = send_verified_confirmation_mail(db, player_email)
        if already_verified and not email_sent and \
                player_email.get("confirmation_mail_sent"):
            flash(f"{player['name']} is already verified and the "
                  "confirmation email was already sent — no duplicate "
                  "mail sent.", "success")
        else:
            flash(f"Payment approved and verified for {player['name']} - "
                  "now in the Players Pool."
                  + _email_flash_suffix(email_sent, player["gmail"],
                                        "confirmation email"), "success")
    else:
        email_sent = send_fee_decision_email(player_email, action)
        flash(f"Payment rejected for {player['name']} - not verified, "
              "not in the Players Pool."
              + _email_flash_suffix(email_sent, player["gmail"],
                                    "payment-status email"), "success")
    return redirect(url_for("admin_registered_players"))


@app.route("/admin/players/<int:player_id>/resend-confirmation-mail",
           methods=["POST"])
@admin_required
def admin_resend_confirmation_mail(player_id):
    """Resend confirmation mail to a verified player (admin only).

    Guarantees a verified player can always get the mail even if Brevo
    failed at verification time. Explicit admin action, so it sends
    even if a mail was already sent.
    """
    db = get_db()
    player = db.execute("SELECT * FROM players WHERE id=?",
                        (player_id,)).fetchone()
    if player is None:
        abort(404, "Player not found.")
    if player["fee_status"] != "verified":
        flash(f"{player['name']} is not verified yet, so no confirmation "
              "email was sent. Verify the payment first.", "error")
        return redirect(url_for("admin_registered_players"))
    email_sent = send_verified_confirmation_mail(db, dict(player), force=True)
    flash(f"Confirmation email resend for {player['name']}."
          + _email_flash_suffix(email_sent, player["gmail"],
                                "confirmation email"),
          "success" if email_sent else "error")
    return redirect(url_for("admin_registered_players"))


def _delete_players(db, player_ids):
    """Permanently DELETE players from the database, FK-safe, one transaction.

    This is a real database delete (Neon PostgreSQL in production, SQLite
    locally) — never a soft-delete/hide: the players rows are removed, so
    the same USN can register again fresh. Their bids and room entries
    (results/history) are deleted too, sold amounts are refunded to the
    buying branch's purse in that room, any room pointing at a deleted
    current player is cleared (a stopped room whose current player was
    deleted is marked finished, so it cannot be resumed into a broken
    state), and photos are removed after the commit. Rooms, branch/admin
    logins and fee/UPI settings are kept.

    Everything runs in a single transaction: PostgreSQL connections are
    autocommit, so BEGIN is issued explicitly there (SQLite opens its
    transaction on the first write); any failure rolls the whole delete
    back instead of leaving a half-deleted player. The deleted-row count
    is verified before committing.
    """
    if not player_ids:
        return 0
    marks = ",".join("?" * len(player_ids))
    photos = []
    for row in db.execute(
            f"SELECT photo, photo_public_id, payment_copy,"
            f" payment_copy_public_id FROM players WHERE id IN ({marks})",
            player_ids):
        if row["photo"]:
            photos.append((row["photo"], row["photo_public_id"]))
        if row["payment_copy"]:
            photos.append((row["payment_copy"],
                           row["payment_copy_public_id"]))
    if db.is_postgres:
        db.execute("BEGIN")
    try:
        for row in db.execute(
                f"SELECT room_id, sold_to_branch_id, sold_amount"
                f" FROM room_players WHERE player_id IN ({marks})"
                f" AND status='sold' AND sold_to_branch_id IS NOT NULL"
                f" AND sold_amount IS NOT NULL",
                player_ids):
            db.execute(
                "UPDATE room_branches SET purse_remaining = purse_remaining + ?"
                " WHERE room_id=? AND branch_id=?",
                (row["sold_amount"], row["room_id"], row["sold_to_branch_id"]))
        db.execute(
            "UPDATE rooms SET status='finished', current_bid=0,"
            " leading_branch_id=NULL, bidding_deadline=NULL,"
            " bidding_paused_remaining=NULL"
            f" WHERE status='stopped' AND current_player_id IN ({marks})",
            player_ids)
        db.execute(
            "UPDATE rooms SET current_player_id=NULL, current_bid=0,"
            " leading_branch_id=NULL, bidding_deadline=NULL,"
            f" bidding_paused_remaining=NULL"
            f" WHERE current_player_id IN ({marks})",
            player_ids)
        db.execute(f"DELETE FROM bids WHERE player_id IN ({marks})", player_ids)
        db.execute(f"DELETE FROM room_players WHERE player_id IN ({marks})",
                   player_ids)
        cur = db.execute(f"DELETE FROM players WHERE id IN ({marks})",
                         player_ids)
        deleted = cur.rowcount
        if deleted != len(player_ids):
            raise RuntimeError(
                f"Player delete removed {deleted} of {len(player_ids)} rows; "
                "rolled back, nothing was deleted.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    for photo, public_id in photos:
        # Photo + payment copy: Cloudinary asset or local file, removed
        # best-effort after the database delete has committed.
        _remove_stored_upload(photo, public_id)
    return deleted


def _live_room_blocking(db, player_ids=None):
    """Name of a room in the rules/live phase, or None.

    Deleting players mid-auction would corrupt the live screen, so the
    admin must stop or finish the auction first. With player_ids, only
    rooms actually containing one of those players block the delete.
    """
    if player_ids:
        marks = ",".join("?" * len(player_ids))
        row = db.execute(
            "SELECT r.name FROM rooms r"
            " JOIN room_players rp ON rp.room_id = r.id"
            f" WHERE r.status IN ('rules','live') AND rp.player_id IN ({marks})"
            " LIMIT 1", player_ids).fetchone()
    else:
        row = db.execute(
            "SELECT name FROM rooms WHERE status IN ('rules','live') LIMIT 1"
        ).fetchone()
    return row["name"] if row else None


@app.route("/admin/players/<int:player_id>/delete", methods=["POST"])
@admin_required
def admin_delete_player(player_id):
    """Admin deletes one registered player completely."""
    db = get_db()
    player = db.execute("SELECT * FROM players WHERE id=?",
                        (player_id,)).fetchone()
    if player is None:
        abort(404, "Player not found.")
    if request.form.get("confirm_delete") != "1":
        flash("Player was not deleted — confirmation is required.", "error")
        return redirect(url_for("admin_registered_players"))
    blocking = _live_room_blocking(db, [player_id])
    if blocking:
        flash(f"Cannot delete {player['name']} while auction '{blocking}' is "
              "live. Stop or finish that auction first, then delete.", "error")
        return redirect(url_for("admin_registered_players"))
    player_email = dict(player)  # capture before deletion
    _delete_players(db, [player_id])
    # After successful DB deletion, mail the player that they were removed.
    email_sent = send_removal_email(player_email)
    flash(f"Player {player['name']} deleted completely from the database."
          + _email_flash_suffix(email_sent, player["gmail"],
                                "removal email"), "success")
    return redirect(url_for("admin_registered_players"))


@app.route("/admin/players/delete-all", methods=["POST"])
@admin_required
def admin_delete_all_players():
    """Admin deletes ALL registered players (clean start).

    Keeps rooms, admin/branch logins and fee/UPI settings. Blocked while
    any auction is in the rules/live phase — stop or finish it first.
    """
    db = get_db()
    if request.form.get("confirm_delete") != "1":
        flash("No players were deleted — confirmation is required.", "error")
        return redirect(url_for("admin_registered_players"))
    blocking = _live_room_blocking(db)
    if blocking:
        flash(f"Cannot delete all players while auction '{blocking}' is live. "
              "Stop or finish that auction first, then delete.", "error")
        return redirect(url_for("admin_registered_players"))
    players = [dict(row) for row in
               db.execute("SELECT * FROM players ORDER BY id")]
    player_ids = [p["id"] for p in players]
    if not player_ids:
        flash("There are no registered players to delete.", "success")
        return redirect(url_for("admin_registered_players"))
    deleted = _delete_players(db, player_ids)
    # Mail every deleted player that they were removed. Failures are
    # logged/counted and never fail the deletion itself.
    sent = 0
    for player_email in players:
        if send_removal_email(player_email):
            sent += 1
        else:
            app.logger.info("Removal email not sent to %s",
                            player_email.get("gmail", "?"))
    if sent == deleted:
        mail_note = f" Removal emails sent to all {sent} players."
    elif email_configured():
        mail_note = (f" Removal emails sent to {sent} of {deleted} players; "
                     "the rest could not be sent.")
    else:
        mail_note = (" Email is not configured yet, so no removal emails "
                     "were sent.")
    flash(f"All {deleted} registered players deleted completely from the "
          "database. Rooms, logins and fee settings are kept." + mail_note,
          "success")
    return redirect(url_for("admin_registered_players"))


@app.route("/admin/players/<int:player_id>/base-price", methods=["POST"])
@admin_required
def admin_base_price(player_id):
    try:
        price = int(request.form.get("base_price", ""))
        if price < 0:
            raise ValueError
    except ValueError:
        flash("Base price must be a number (0 or more).", "error")
        return redirect(url_for("players_pool"))
    db = get_db()
    db.execute("UPDATE players SET base_price=? WHERE id=?", (price, player_id))
    db.commit()
    flash("Base price updated.", "success")
    return redirect(url_for("players_pool"))


@app.route("/admin/settings/base-price", methods=["POST"])
@admin_required
def admin_global_base_price():
    """Admin updates the base price for EVERY player at once.

    Saves the global setting (new registrations get this price) and
    overwrites base_price on all existing players in one transaction,
    including individual prices set earlier in the Players Pool. Sold
    amounts/results and bids already placed do not change; if an auction
    is live, the new base price applies to the player on the block and
    upcoming players (first bid must still meet the base price).
    """
    raw = request.form.get("base_price", "").strip()
    try:
        price = int(raw)
        if price <= 0 or price > 10000000:
            raise ValueError
    except ValueError:
        flash("Base price must be a positive whole number of points "
              "(for example 100, 200 or 500).", "error")
        return redirect(url_for("admin_dashboard"))
    db = get_db()
    with db:
        db.execute("INSERT INTO settings(key,value) VALUES('player_base_price',?)"
                   " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (str(price),))
        cur = db.execute("UPDATE players SET base_price=?", (price,))
        updated = cur.rowcount
    flash(f"Base price updated to {price} points for every player "
          f"({updated} player{'s' if updated != 1 else ''} updated). "
          f"New registrations will also get {price} points.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/settings/fee", methods=["POST"])
@admin_required
def admin_fee_setting():
    raw_amount = request.form.get("fee_amount", "").strip()
    upi_id = request.form.get("fee_upi_id", "").strip()
    instructions = request.form.get("fee_instructions", "").strip()
    amount = parse_fee_amount(raw_amount)
    if raw_amount and amount <= 0:
        flash("Registration fee must be a number greater than 0, or blank for "
              "'amount to be confirmed'.", "error")
        return redirect(url_for("admin_dashboard"))
    if upi_id and not re.fullmatch(r"[A-Za-z0-9._\-]{2,}@[A-Za-z]{2,}[A-Za-z0-9._\-]*", upi_id):
        flash("Enter a valid college UPI ID (for example name@okbank), or leave it blank.",
              "error")
        return redirect(url_for("admin_dashboard"))
    if len(instructions) > 1000:
        flash("Payment instructions are too long (max 1000 characters).", "error")
        return redirect(url_for("admin_dashboard"))
    db = get_db()
    for key, value in (("fee_amount", f"{amount:.2f}" if amount else ""),
                       ("fee_upi_id", upi_id),
                       ("fee_instructions", instructions)):
        db.execute("INSERT INTO settings(key,value) VALUES(?,?)"
                   " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    db.commit()
    flash("Registration fee and UPI payment settings saved." if amount else
          "Fee cleared — the register page will show 'amount to be confirmed'.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/rooms", methods=["POST"])
@admin_required
def admin_create_room():
    """ONLY the admin can create a room. There is no create button elsewhere."""
    name = request.form.get("name", "").strip()
    rules_text = request.form.get("rules_text", "").strip() or DEFAULT_RULES
    try:
        purse = int(request.form.get("purse", "10000"))
        if purse <= 0:
            raise ValueError
    except ValueError:
        flash("Purse must be a positive number of points.", "error")
        return redirect(url_for("admin_rooms_page"))
    if len(name) < 2:
        flash("Give the room a name.", "error")
        return redirect(url_for("admin_rooms_page"))
    db = get_db()
    cur = db.execute("INSERT INTO rooms(name,purse,rules_text) VALUES(?,?,?)",
                     (name, purse, rules_text))
    room_id = cur.lastrowid
    # Only fee-verified applicants enter the bidding pool.
    players = db.execute(
        "SELECT id FROM players WHERE fee_status='verified'"
        " ORDER BY created_at, id").fetchall()
    for i, p in enumerate(players, start=1):
        db.execute("INSERT INTO room_players(room_id,player_id,order_no) VALUES(?,?,?)",
                   (room_id, p["id"], i))
    db.commit()
    flash(f"Room '{name}' created with {len(players)} fee-verified players. "
          "Branches can now see and join it on the Auctions page.", "success")
    return redirect(url_for("lobby", room_id=room_id))


@app.route("/admin/rooms/<int:room_id>/delete", methods=["POST"])
@admin_required
def admin_delete_room(room_id):
    """Admin deletes an older auction room completely.

    Removes the room, its bids, room_players (results) and room_branches
    in one transaction under the same room lock as bids/timer, and
    verifies the room row is gone before committing. Players themselves
    stay registered and fee-verified: sold state lives only in
    room_players, so deleting the room frees every player in it to be
    auctioned again in a new room. Blocked while the auction is running
    (rules/live) — stop or finish it first.
    """
    return_to = request.form.get("return_to", "admin_rooms")
    back = (url_for("auctions") if return_to == "auctions"
            else url_for("admin_rooms_page"))
    room = get_room_or_404(room_id)
    if request.form.get("confirm_delete") != "1":
        flash(f"Room '{room['name']}' was not deleted — confirmation is "
              "required.", "error")
        return redirect(back)
    db = get_db()
    db.begin_immediate(lock_key=room_id)
    try:
        room = get_room_or_404(room_id)  # re-read under the lock
        if not room_delete_status(room)["eligible"]:
            db.rollback()
            flash(f"Cannot delete room '{room['name']}' while its auction "
                  "is running. Stop or finish the auction first, then "
                  "delete the room.", "error")
            return redirect(back)
        db.execute("DELETE FROM bids WHERE room_id=?", (room_id,))
        db.execute("DELETE FROM room_players WHERE room_id=?", (room_id,))
        db.execute("DELETE FROM room_branches WHERE room_id=?", (room_id,))
        cur = db.execute("DELETE FROM rooms WHERE id=?", (room_id,))
        if cur.rowcount != 1:
            raise RuntimeError(
                f"Room delete removed {cur.rowcount} rows; rolled back, "
                "nothing was deleted.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash(f"Room '{room['name']}' deleted completely from the database, "
          "with its results and bids. Players stay registered and "
          "fee-verified, ready for a new room.", "success")
    return redirect(back)


@app.route("/admin/rooms/<int:room_id>/rules", methods=["POST"])
@admin_required
def admin_update_rules(room_id):
    get_room_or_404(room_id)
    text = request.form.get("rules_text", "").strip() or DEFAULT_RULES
    db = get_db()
    db.execute("UPDATE rooms SET rules_text=? WHERE id=?", (text, room_id))
    db.commit()
    flash("Rules updated for this room.", "success")
    return redirect(url_for("live_auction", room_id=room_id))


@app.route("/admin/rooms/<int:room_id>/<action>", methods=["POST"])
@admin_required
def admin_room_action(room_id, action):
    """Admin operation controls. Admin watches only: no team, no bid button,
    and bids already placed cannot be edited by anyone, including admin."""
    db = get_db()
    # If the timer already ran out, that player is closed first — a late
    # Hammer click must never sell/unsell the NEXT player by mistake.
    expired = expire_bidding_if_needed(room_id)
    if expired and action in ("sold", "unsold"):
        flash("Time up! The 10-second timer already closed that player ("
              + ("SOLD to the leading branch" if expired["outcome"] == "sold"
                 else "UNSOLD")
              + "). The next player is on the block with a fresh timer.",
              "error")
        return redirect(url_for("live_auction", room_id=room_id))
    if action not in ("start", "open-bidding", "stop", "resume",
                      "sold", "unsold", "approve-reauction"):
        abort(404, "Unknown admin action.")
    # Same room lock as bids/expiry: hammer, stop and resume can never
    # race a bid or the timer and act on stale room data.
    db.begin_immediate(lock_key=room_id)
    try:
        room = get_room_or_404(room_id)
        # Re-check expiry under the lock (time may have run out while
        # waiting for it): a late hammer never touches the next player.
        expired = _expire_bidding_locked(db, room, time.time())
        if expired and action in ("sold", "unsold"):
            db.commit()
            flash("Time up! The 10-second timer already closed that player ("
                  + ("SOLD to the leading branch"
                     if expired["outcome"] == "sold" else "UNSOLD")
                  + "). The next player is on the block with a fresh timer.",
                  "error")
            return redirect(url_for("live_auction", room_id=room_id))
        if expired:
            room = get_room_or_404(room_id)
        if action == "start":
            if room["status"] != "lobby":
                flash("Auction can only be started from the lobby.", "error")
            else:
                # Rules first: status 'rules' — branches must read + accept before bidding.
                db.execute("UPDATE rooms SET status='rules' WHERE id=?", (room_id,))
                advance_to_next_player(db, room_id)
                # advance finishes the room if there are no players; restore rules if a player is set
                row = db.execute("SELECT current_player_id FROM rooms WHERE id=?",
                                 (room_id,)).fetchone()
                if row["current_player_id"]:
                    db.execute("UPDATE rooms SET status='rules' WHERE id=?", (room_id,))
                flash("Auction started. Rules are shown first — open bidding when ready.", "success")
        elif action == "open-bidding":
            if room["status"] == "rules":
                deadline = (time.time() + BIDDING_TIMER_SECONDS
                            if room["current_player_id"] else None)
                db.execute("UPDATE rooms SET status='live', bidding_deadline=?,"
                           " bidding_paused_remaining=NULL WHERE id=?",
                           (deadline, room_id))
                flash("Bidding is open — 10-second timer started.", "success")
            else:
                flash("Bidding can only open after the rules step.", "error")
        elif action == "stop":
            if room["status"] in ("rules", "live"):
                # Pause the timer: store the seconds left, resume continues
                # from exactly there.
                if room["status"] == "live" and room["bidding_deadline"]:
                    remaining = max(0.0, room["bidding_deadline"] - time.time())
                else:
                    remaining = float(BIDDING_TIMER_SECONDS)
                db.execute("UPDATE rooms SET status='stopped',"
                           " bidding_deadline=NULL, bidding_paused_remaining=?"
                           " WHERE id=?", (remaining, room_id))
                flash("Auction stopped by admin. Timer paused with "
                      f"{int(remaining + 0.999)} second(s) left.", "success")
            else:
                flash("Auction is not running.", "error")
        elif action == "resume":
            if room["status"] == "stopped":
                remaining = room["bidding_paused_remaining"]
                if remaining is None:
                    remaining = float(BIDDING_TIMER_SECONDS)
                deadline = (time.time() + remaining
                            if room["current_player_id"] else None)
                db.execute("UPDATE rooms SET status='live', bidding_deadline=?,"
                           " bidding_paused_remaining=NULL WHERE id=?",
                           (deadline, room_id))
                flash(f"Auction resumed — timer continues with "
                      f"{int(remaining + 0.999)} second(s) left.", "success")
            else:
                flash("Auction is not stopped.", "error")
        elif action in ("sold", "unsold"):
            if room["status"] != "live" or not room["current_player_id"]:
                flash("No live player to close right now.", "error")
            elif action == "sold" and not room["leading_branch_id"]:
                flash("No bid yet — mark the player Unsold instead.", "error")
            else:
                # Manual hammer before the timer ends; the next player gets
                # a fresh 10-second timer (advance_to_next_player).
                _close_current_player(db, room, force=action)
                flash("Player SOLD." if action == "sold" else "Player UNSOLD.",
                      "success")
        elif action == "approve-reauction":
            # Only after the main auction, only if required, only admin approval.
            needs, unsold_count, _squads = team_size_status(db, room_id)
            if room["status"] != "finished" or room["phase"] != "main":
                flash("Re-auction can only be approved after the main auction finishes.", "error")
            elif not needs:
                flash("All teams already have 11-15 players. Re-auction is not required.", "error")
            elif unsold_count == 0:
                flash("No unsold players left for a re-auction.", "error")
            else:
                max_order = db.execute(
                    "SELECT COALESCE(MAX(order_no),0) m FROM room_players WHERE room_id=?",
                    (room_id,)).fetchone()["m"]
                unsold = db.execute(
                    "SELECT player_id FROM room_players WHERE room_id=? AND status='unsold'"
                    " ORDER BY order_no", (room_id,)).fetchall()
                for i, row in enumerate(unsold, start=1):
                    db.execute(
                        "UPDATE room_players SET status='upcoming', order_no=?"
                        " WHERE room_id=? AND player_id=?",
                        (max_order + i, room_id, row["player_id"]))
                db.execute("UPDATE rooms SET status='live', phase='reauction',"
                           " reauction_approved=1 WHERE id=?", (room_id,))
                advance_to_next_player(db, room_id)
                flash("Re-auction of unsold players approved and started.", "success")
    except Exception:
        db.rollback()
        raise
    db.commit()
    return redirect(url_for("live_auction", room_id=room_id))


# ---------------------------------------------------------------- errors / main
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def handle_error(err):
    messages = {400: "Bad request.", 403: "You do not have permission for this.",
                404: "Page not found.", 413: "Upload is too large (photo and payment copy, max 2 MB each)."}
    return render_template("error.html", code=err.code,
                           message=getattr(err, "description", None) or messages.get(err.code, "Error.")), err.code


init_db()

if __name__ == "__main__":
    # Local run: http://127.0.0.1:5000. On Render (PORT is set by the
    # platform) bind 0.0.0.0:$PORT. Production uses gunicorn (see render.yaml);
    # debug stays off unless FLASK_DEBUG=1 is set explicitly for local work.
    port = int(os.environ.get("PORT", "5000"))
    host = "0.0.0.0" if "PORT" in os.environ else "127.0.0.1"
    app.run(host=host, port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
