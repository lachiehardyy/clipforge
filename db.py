"""Tiny SQLite layer: users, sessions, settings, connections, projects, clips, publishes."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, pw TEXT NOT NULL, created REAL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created REAL);
CREATE TABLE IF NOT EXISTS settings(
  user_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY(user_id, key));
CREATE TABLE IF NOT EXISTS connections(
  user_id INTEGER NOT NULL, platform TEXT NOT NULL, account TEXT, access_token TEXT,
  refresh_token TEXT, expires_at REAL, extra TEXT, PRIMARY KEY(user_id, platform));
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT, source TEXT, kind TEXT,
  src_path TEXT, status TEXT, progress REAL DEFAULT 0, message TEXT, duration REAL,
  options TEXT, error TEXT, thumb TEXT, created REAL);
CREATE TABLE IF NOT EXISTS clips(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, idx INTEGER, t0 REAL, t1 REAL,
  title TEXT, score INTEGER, subs TEXT, reasons TEXT, transcript TEXT, layout TEXT,
  captions INTEGER DEFAULT 1, status TEXT, error TEXT, file TEXT, thumb TEXT,
  version INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS publishes(
  id INTEGER PRIMARY KEY, clip_id INTEGER NOT NULL, user_id INTEGER NOT NULL, platform TEXT,
  status TEXT, url TEXT, message TEXT, created REAL);
"""

TABLES = {"users", "projects", "clips", "publishes"}


def init(path):
    global _conn
    _conn = sqlite3.connect(str(path), check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    with _lock:
        _conn.executescript(SCHEMA)
        _conn.commit()
    # columns added after the first release (safe to run every start)
    for table, col, decl in (("projects", "timings", "TEXT"), ("projects", "a0", "REAL"), ("projects", "a1", "REAL"),
                             ("clips", "w", "INTEGER"), ("clips", "h", "INTEGER"),
                             ("clips", "used", "TEXT"), ("clips", "cap", "TEXT"), ("clips", "cards", "TEXT")):
        try:
            x(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError:
            pass
    x("UPDATE clips SET layout='crop' WHERE layout='original'")


def q(sql, args=(), one=False):
    with _lock:
        rows = [dict(r) for r in _conn.execute(sql, args).fetchall()]
    if one:
        return rows[0] if rows else None
    return rows


def x(sql, args=()):
    with _lock:
        cur = _conn.execute(sql, args)
        _conn.commit()
        return cur.lastrowid


def update(table, row_id, **fields):
    assert table in TABLES
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    x(f"UPDATE {table} SET {cols} WHERE id=?", (*fields.values(), row_id))


# ---------- users / sessions ----------

def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


def user_count():
    return q("SELECT COUNT(*) AS n FROM users", one=True)["n"]


def create_user(username, password):
    salt = secrets.token_hex(16)
    return x("INSERT INTO users(username, salt, pw, created) VALUES(?,?,?,?)",
             (username, salt, _hash(password, salt), time.time()))


def verify_user(username, password):
    u = q("SELECT * FROM users WHERE username=?", (username,), one=True)
    if u and hmac.compare_digest(u["pw"], _hash(password, u["salt"])):
        return u
    return None


def create_session(user_id):
    tok = secrets.token_urlsafe(32)
    x("INSERT INTO sessions(token, user_id, created) VALUES(?,?,?)", (tok, user_id, time.time()))
    return tok


def user_for_session(tok):
    return q("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (tok,), one=True)


def delete_session(tok):
    x("DELETE FROM sessions WHERE token=?", (tok,))


# ---------- settings ----------

def get_settings(user_id):
    return {r["key"]: r["value"] for r in q("SELECT key, value FROM settings WHERE user_id=?", (user_id,))}


def set_setting(user_id, key, value):
    x("INSERT INTO settings(user_id, key, value) VALUES(?,?,?) "
      "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value", (user_id, key, value))


# ---------- connections ----------

def get_connection(user_id, platform):
    return q("SELECT * FROM connections WHERE user_id=? AND platform=?", (user_id, platform), one=True)


def list_connections(user_id):
    return q("SELECT platform, account, expires_at FROM connections WHERE user_id=?", (user_id,))


def save_connection(user_id, platform, account, access_token, refresh_token, expires_at, extra=None):
    x("INSERT INTO connections(user_id, platform, account, access_token, refresh_token, expires_at, extra) "
      "VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id, platform) DO UPDATE SET account=excluded.account, "
      "access_token=excluded.access_token, refresh_token=excluded.refresh_token, "
      "expires_at=excluded.expires_at, extra=excluded.extra",
      (user_id, platform, account, access_token, refresh_token, expires_at, json.dumps(extra or {})))


def delete_connection(user_id, platform):
    x("DELETE FROM connections WHERE user_id=? AND platform=?", (user_id, platform))


# ---------- projects / clips ----------

def get_project(pid, user_id=None):
    if user_id is None:
        return q("SELECT * FROM projects WHERE id=?", (pid,), one=True)
    return q("SELECT * FROM projects WHERE id=? AND user_id=?", (pid, user_id), one=True)


def get_clip(cid, user_id=None):
    if user_id is None:
        return q("SELECT * FROM clips WHERE id=?", (cid,), one=True)
    return q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id "
             "WHERE c.id=? AND p.user_id=?", (cid, user_id), one=True)


def clips_for(pid):
    return q("SELECT * FROM clips WHERE project_id=? ORDER BY score DESC, idx", (pid,))
