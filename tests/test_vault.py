import sqlite3
import time

import db
import vault


def test_round_trip_and_plain_passthrough(app_module):
    sealed = vault.seal("hello")
    assert sealed.startswith(vault.PREFIX) and "hello" not in sealed
    assert vault.open_(sealed) == "hello"
    assert vault.seal(sealed) == sealed            # never double-encrypted
    assert vault.open_("legacy-plain") == "legacy-plain"
    assert vault.seal(None) is None and vault.seal("") == ""


def test_connections_and_secret_settings_encrypted_at_rest(app_module):
    uid = db.create_user("vaultuser", "password123")
    db.save_connection(uid, "youtube", "Chan", "ACCESS-TOKEN", "REFRESH-TOKEN", time.time() + 3600)
    db.set_setting(uid, "yt_client_secret", "CLIENT-SECRET")
    db.set_setting(uid, "whisper_model", "small")
    raw = db.q("SELECT access_token, refresh_token FROM connections WHERE user_id=?", (uid,), one=True)
    assert "ACCESS" not in raw["access_token"] and "REFRESH" not in raw["refresh_token"]
    raws = {r["key"]: r["value"] for r in db.q("SELECT key, value FROM settings WHERE user_id=?", (uid,))}
    assert "CLIENT-SECRET" not in raws["yt_client_secret"] and raws["whisper_model"] == "small"
    c = db.get_connection(uid, "youtube")
    assert c["access_token"] == "ACCESS-TOKEN" and c["refresh_token"] == "REFRESH-TOKEN"
    assert db.get_settings(uid)["yt_client_secret"] == "CLIENT-SECRET"


def test_existing_plaintext_values_are_sealed_and_still_work(app_module):
    uid = db.create_user("olduser", "password123")
    db.x("INSERT INTO connections(user_id, platform, account, access_token, refresh_token, expires_at, extra) "
         "VALUES(?,?,?,?,?,?,?)", (uid, "tiktok", "acct", "OLD-ACCESS", "OLD-REFRESH", time.time() + 99, "{}"))
    db.x("INSERT INTO settings(user_id, key, value) VALUES(?,?,?)", (uid, "tt_client_secret", "OLD-SECRET"))
    assert db.get_connection(uid, "tiktok")["access_token"] == "OLD-ACCESS"     # readable before migration
    db.seal_existing_secrets()
    raw = db.q("SELECT access_token FROM connections WHERE user_id=?", (uid,), one=True)["access_token"]
    assert vault.is_sealed(raw)
    assert db.get_connection(uid, "tiktok")["refresh_token"] == "OLD-REFRESH"
    assert db.get_settings(uid)["tt_client_secret"] == "OLD-SECRET"


def test_settings_api_never_returns_secrets(client):
    client.put("/api/settings", json={"yt_client_secret": "TOPSECRET", "yt_client_id": "abc"})
    body = client.get("/api/settings").text
    assert "TOPSECRET" not in body and '"yt_client_id":"abc"' in body.replace(" ", "")
    assert "enc:v1" not in body


def test_bad_key_means_reconnect_not_crash(app_module):
    sealed = vault.seal("x")
    broken = sealed[:-6] + "AAAAAA"
    assert vault.open_(broken) is None
