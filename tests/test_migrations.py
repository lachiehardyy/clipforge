"""An old database (from before permission records and encryption) upgrades in place and keeps working."""
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_old_database_upgrades(tmp_path):
    dbp = tmp_path / "clipforge.db"
    con = sqlite3.connect(dbp)
    con.executescript("""
      CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, pw TEXT NOT NULL, created REAL);
      CREATE TABLE settings(user_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY(user_id, key));
      CREATE TABLE connections(user_id INTEGER NOT NULL, platform TEXT NOT NULL, account TEXT, access_token TEXT,
        refresh_token TEXT, expires_at REAL, extra TEXT, PRIMARY KEY(user_id, platform));
      CREATE TABLE creators(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, platform TEXT, handle TEXT, url TEXT,
        channel_id TEXT, status TEXT DEFAULT 'active', permission INTEGER DEFAULT 0, permission_note TEXT,
        auto INTEGER DEFAULT 1, campaign_id INTEGER, profile_id INTEGER, watermark_id INTEGER, instructions TEXT,
        last_check REAL, last_ok REAL, last_status TEXT, last_error TEXT, fails INTEGER DEFAULT 0, next_retry REAL,
        verified INTEGER DEFAULT 0, created REAL);
      INSERT INTO users VALUES(1,'me','00','x',0);
      INSERT INTO settings VALUES(1,'yt_client_secret','PLAIN-SECRET');
      INSERT INTO connections VALUES(1,'youtube','chan','PLAIN-ACCESS','PLAIN-REFRESH',9999999999,'{}');
      INSERT INTO creators(id,user_id,name,platform,handle,permission,permission_note,created) VALUES(1,1,'a','kick','a',1,'CR campaign',0);
      INSERT INTO creators(id,user_id,name,platform,handle,permission,created) VALUES(2,1,'b','kick','b',0,0);
    """)
    con.commit(); con.close()
    code = textwrap.dedent(f"""
        import sys; sys.path.insert(0, {str(ROOT)!r})
        import db, permissions
        db.init({str(dbp)!r}); db.init({str(dbp)!r})   # twice: must be idempotent
        assert db.get_connection(1, 'youtube')['access_token'] == 'PLAIN-ACCESS'
        assert db.get_settings(1)['yt_client_secret'] == 'PLAIN-SECRET'
        assert permissions.check(1)[0] and not permissions.check(2)[0]
        recs = permissions.for_creator(1)
        assert len(recs) == 1 and recs[0]['evidence'] == 'CR campaign'
        print('ok')
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    raw = sqlite3.connect(dbp).execute("SELECT access_token FROM connections").fetchone()[0]
    assert raw.startswith("enc:v1:")
    assert (tmp_path / "secret.key").exists()
