"""Tiny SQLite layer: users, sessions, settings, connections, projects, clips, publishes."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path

import vault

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
CREATE TABLE IF NOT EXISTS creators(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, platform TEXT, handle TEXT, url TEXT,
  channel_id TEXT, status TEXT DEFAULT 'active', permission INTEGER DEFAULT 0, permission_note TEXT,
  auto INTEGER DEFAULT 1, campaign_id INTEGER, profile_id INTEGER, watermark_id INTEGER, instructions TEXT,
  last_check REAL, last_ok REAL, last_status TEXT, last_error TEXT, fails INTEGER DEFAULT 0, next_retry REAL,
  verified INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS streams(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, creator_id INTEGER NOT NULL, platform TEXT, ext_id TEXT,
  url TEXT, title TEXT, started REAL, duration REAL, state TEXT, status TEXT, project_id INTEGER, error TEXT,
  attempts INTEGER DEFAULT 0, next_try REAL, found REAL, UNIQUE(user_id, platform, ext_id));
CREATE TABLE IF NOT EXISTS campaigns(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, url TEXT, start_date TEXT, end_date TEXT,
  platforms TEXT, min_len REAL, max_len REAL, watermark_id INTEGER, profile_id INTEGER, attribution TEXT,
  hashtags TEXT, editing TEXT, restrictions TEXT, instructions TEXT, active INTEGER DEFAULT 1, created REAL);
CREATE TABLE IF NOT EXISTS profiles(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, instructions TEXT, avoid TEXT,
  priorities TEXT, created REAL);
CREATE TABLE IF NOT EXISTS watermarks(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, kind TEXT, text TEXT, file TEXT,
  size REAL DEFAULT 0.25, pos TEXT DEFAULT 'tr', opacity REAL DEFAULT 0.8, start REAL DEFAULT 0,
  duration REAL DEFAULT 0, enabled INTEGER DEFAULT 1, created REAL);
CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, clip_id INTEGER, creator_id INTEGER, verdict TEXT,
  reason TEXT, transcript TEXT, subs TEXT, score INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS clip_versions(
  id INTEGER PRIMARY KEY, clip_id INTEGER NOT NULL, version INTEGER, file TEXT, thumb TEXT, settings TEXT,
  created REAL);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, text TEXT, link TEXT, seen INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS candidates(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, idx INTEGER, t0 REAL, t1 REAL, status TEXT, initial INTEGER,
  score INTEGER, subs TEXT, s1 TEXT, s2 TEXT, reason TEXT, clip_id INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, kind TEXT, key TEXT, label TEXT, status TEXT,
  attempts INTEGER DEFAULT 0, error TEXT, info TEXT, started REAL, finished REAL, UNIQUE(project_id, kind, key));
CREATE TABLE IF NOT EXISTS segments(
  id INTEGER PRIMARY KEY, source_key TEXT, t0 REAL, t1 REAL, file TEXT, bytes INTEGER, method TEXT, quality TEXT,
  created REAL, used REAL);
CREATE INDEX IF NOT EXISTS idx_cand_project ON candidates(project_id);
CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id);
CREATE INDEX IF NOT EXISTS idx_seg_source ON segments(source_key);
"""

TABLES = {"rising", "users", "permissions", "projects", "clips", "publishes", "creators", "streams", "campaigns", "profiles",
          "watermarks", "feedback", "clip_versions", "notifications", "candidates", "jobs", "segments",
          "trends", "performance", "score_versions", "submissions", "live_sessions", "scheduled_posts"}


# settings whose values are encrypted at rest (see vault.py)
SECRET_SETTINGS = {"anthropic_api_key", "yt_client_secret", "tt_client_secret", "update_token", "twitch_client_secret", "kick_client_secret", "yt_api_key", "cr_fire_token"}


def init(path):
    global _conn
    vault.init(Path(path).parent)
    # wait up to 30s for a busy database instead of failing at once with "database is locked"
    _conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    _conn.row_factory = sqlite3.Row
    with _lock:
        _conn.executescript(SCHEMA)
        _conn.commit()
    # columns added after the first release (safe to run every start)
    for table, col, decl in (("projects", "timings", "TEXT"), ("projects", "a0", "REAL"), ("projects", "a1", "REAL"),
                             ("clips", "w", "INTEGER"), ("clips", "h", "INTEGER"),
                             ("clips", "used", "TEXT"), ("clips", "cap", "TEXT"), ("clips", "cards", "TEXT"),
                             ("projects", "creator_id", "INTEGER"), ("projects", "stream_id", "INTEGER"),
                             ("projects", "campaign_id", "INTEGER"), ("projects", "creator_name", "TEXT"), ("projects", "platform", "TEXT"), ("projects", "profile_id", "INTEGER"),
                             ("clips", "decision", "TEXT"), ("clips", "wm", "TEXT"), ("clips", "qa", "TEXT"),
                             ("clips", "checks", "TEXT"), ("clips", "cap_pos", "INTEGER"),
                             ("projects", "ingest", "TEXT"), ("projects", "stage", "TEXT"), ("clips", "candidate_id", "INTEGER"),
                             ("clips", "dead_air", "INTEGER"), ("clips", "jumpcut", "TEXT"),
                             ("clips", "decided", "REAL"), ("clips", "cleared", "REAL"), ("clips", "cleared_why", "TEXT")):
        try:
            x(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError:
            pass
    x("UPDATE clips SET layout='crop' WHERE layout='original'")
    import schema
    schema.migrate()
    seal_existing_secrets()


def seal_existing_secrets():
    """Encrypt tokens and secrets that an older ClipForge saved as plain text. Safe to run every start."""
    if not vault.available():
        return 0
    n = 0
    for r in q("SELECT user_id, platform, access_token, refresh_token FROM connections"):
        f = {k: r[k] for k in ("access_token", "refresh_token") if r[k] and not vault.is_sealed(r[k])}
        if f:
            x("UPDATE connections SET " + ", ".join(f"{k}=?" for k in f) + " WHERE user_id=? AND platform=?",
              (*[vault.seal(v) for v in f.values()], r["user_id"], r["platform"]))
            n += 1
    for r in q("SELECT user_id, key, value FROM settings"):
        if r["key"] in SECRET_SETTINGS and r["value"] and not vault.is_sealed(r["value"]):
            x("UPDATE settings SET value=? WHERE user_id=? AND key=?", (vault.seal(r["value"]), r["user_id"], r["key"]))
            n += 1
    return n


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
    return {r["key"]: (vault.open_(r["value"]) if r["key"] in SECRET_SETTINGS else r["value"])
            for r in q("SELECT key, value FROM settings WHERE user_id=?", (user_id,))}


def set_setting(user_id, key, value):
    x("INSERT INTO settings(user_id, key, value) VALUES(?,?,?) "
      "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value",
      (user_id, key, vault.seal(value) if key in SECRET_SETTINGS else value))


# ---------- connections ----------

def get_connection(user_id, platform):
    """The connection with its tokens decrypted. Server-side only: never return this to the browser."""
    c = q("SELECT * FROM connections WHERE user_id=? AND platform=?", (user_id, platform), one=True)
    if c:
        c["access_token"] = vault.open_(c["access_token"])
        c["refresh_token"] = vault.open_(c["refresh_token"])
    return c


def list_connections(user_id):
    return q("SELECT platform, account, expires_at FROM connections WHERE user_id=?", (user_id,))


def save_connection(user_id, platform, account, access_token, refresh_token, expires_at, extra=None):
    x("INSERT INTO connections(user_id, platform, account, access_token, refresh_token, expires_at, extra) "
      "VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id, platform) DO UPDATE SET account=excluded.account, "
      "access_token=excluded.access_token, refresh_token=excluded.refresh_token, "
      "expires_at=excluded.expires_at, extra=excluded.extra",
      (user_id, platform, account, vault.seal(access_token), vault.seal(refresh_token), expires_at,
       json.dumps(extra or {})))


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
