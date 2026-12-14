"""Encrypts OAuth tokens and developer secrets before they go into the database.

The key lives in data/secret.key (readable only by you, never committed: data/ is in .gitignore). Values are stored as
"enc:v1:<token>". Anything without that prefix is a value saved by an older ClipForge; it is still read as-is and is
encrypted in place the next time ClipForge starts (see migrate()). If the `cryptography` package is missing (an update
that couldn't install it), values are kept as they are rather than breaking your connections, and a warning is logged.
"""
import logging
import os
from pathlib import Path

log = logging.getLogger("clipforge.vault")
PREFIX = "enc:v1:"
_fernet = None
_key_path = None


def init(data_dir):
    global _fernet, _key_path
    _key_path = Path(data_dir) / "secret.key"
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        log.warning("cryptography is not installed; secrets stay unencrypted until it is.")
        _fernet = None
        return False
    if not _key_path.exists():
        _key_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(_key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    _fernet = Fernet(_key_path.read_bytes().strip())
    return True


def available():
    return _fernet is not None


def seal(value):
    """Encrypt a string for storage. None and '' pass through."""
    if value is None or value == "" or _fernet is None:
        return value
    value = str(value)
    if value.startswith(PREFIX):
        return value
    return PREFIX + _fernet.encrypt(value.encode()).decode()


def is_sealed(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def open_(value):
    """Decrypt a stored value. Plain (older) values are returned unchanged. A value that can't be decrypted (the key
    file was deleted or replaced) comes back as None, so the app asks you to reconnect instead of crashing."""
    if not is_sealed(value):
        return value
    if _fernet is None:
        log.error("A secret is encrypted but cryptography is not installed.")
        return None
    try:
        return _fernet.decrypt(value[len(PREFIX):].encode()).decode()
    except Exception:
        log.error("Could not decrypt a stored secret (was data/secret.key replaced?). Reconnect that account.")
        return None
