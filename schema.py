"""Numbered schema migrations. Each runs once, in order, and is recorded in schema_version. A migration must be safe to re-run if it was interrupted.
Add new ones to the end of MIGRATIONS; never edit or reorder one that has shipped."""
import time

import db


def _m1_permissions():
    db.x("""CREATE TABLE IF NOT EXISTS permissions(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, creator_id INTEGER NOT NULL,
      basis TEXT NOT NULL CHECK(basis IN ('campaign','direct')),
      source TEXT NOT NULL, evidence TEXT, granted TEXT, expires TEXT,
      platforms TEXT, editing TEXT, campaign_ids TEXT, status TEXT DEFAULT 'active',
      expiry_notified INTEGER DEFAULT 0, revoked_at REAL, created REAL)""")
    db.x("CREATE INDEX IF NOT EXISTS idx_perm_creator ON permissions(creator_id)")
    # Creators ticked "I have permission" before permission records existed: keep that, as a direct-permission record
    # that says where it came from, so nothing that works today stops working.
    for c in db.q("SELECT * FROM creators WHERE permission=1"):
        if db.q("SELECT id FROM permissions WHERE creator_id=?", (c["id"],), one=True):
            continue
        db.x("INSERT INTO permissions(user_id, creator_id, basis, source, evidence, granted, platforms, campaign_ids, "
             "status, created) VALUES(?,?,?,?,?,?,?,?,?,?)",
             (c["user_id"], c["id"], "campaign" if c["campaign_id"] else "direct",
              "Confirmed in ClipForge before permission records existed",
              c["permission_note"] or "", time.strftime("%Y-%m-%d", time.localtime(c["created"] or time.time())),
              "[]", f"[{c['campaign_id']}]" if c["campaign_id"] else "[]", "active", time.time()))


def _m2_link_import():
    try:
        db.x("ALTER TABLE creators ADD COLUMN link_import INTEGER DEFAULT 0")
    except Exception:
        pass        # already there (an interrupted run)


def _add_cols(table, cols):
    have = {r["name"] for r in db.q(f"PRAGMA table_info({table})")}
    for name, typ in cols:
        if name not in have:
            db.x(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")


def _m3_judge_qc():
    """Viral Judge verdict, the quality check after render, and the caption style and size per clip."""
    _add_cols("clips", (("judge", "TEXT"), ("qc", "TEXT"), ("cap_style", "TEXT"), ("cap_size", "INTEGER")))


MIGRATIONS = [(1, "permission records", _m1_permissions), (2, "per-creator link import switch", _m2_link_import),
              (3, "viral judge, quality check, caption styles", _m3_judge_qc)]


def migrate():
    db.x("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY, name TEXT, applied REAL)")
    done = {r["version"] for r in db.q("SELECT version FROM schema_version")}
    for version, name, fn in MIGRATIONS:
        if version in done:
            continue
        with db._lock:
            fn()
            db.x("INSERT INTO schema_version(version, name, applied) VALUES(?,?,?)", (version, name, time.time()))


def current():
    r = db.q("SELECT MAX(version) AS v FROM schema_version", one=True)
    return (r or {}).get("v") or 0
