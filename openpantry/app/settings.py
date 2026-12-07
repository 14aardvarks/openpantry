"""Small key/value settings store. Secrets are encrypted with Fernet. The master key comes from PANTRY_SECRET
or, if unset, from a key file created next to the database."""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

from . import db


def _fernet() -> Fernet:
    secret = os.environ.get("PANTRY_SECRET")
    if secret:
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
    else:
        path = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "secret.key")
        if not os.path.exists(path):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(Fernet.generate_key())
        key = open(path, "rb").read().strip()
    return Fernet(key)


def _table(c):
    c.execute("create table if not exists settings (key text primary key, value text not null, secret integer not null default 0)")


def put(key: str, value: str, secret: bool = False):
    c = db.connect()
    with c:
        _table(c)
        stored = _fernet().encrypt(value.encode()).decode() if secret else value
        c.execute("insert into settings values (?,?,?) on conflict(key) do update set value=excluded.value, secret=excluded.secret",
                  (key, stored, int(secret)))


def get(key: str, default: str | None = None) -> str | None:
    c = db.connect()
    _table(c)
    r = c.execute("select value, secret from settings where key=?", (key,)).fetchone()
    if not r:
        return default
    if not r["secret"]:
        return r["value"]
    try:
        return _fernet().decrypt(r["value"].encode()).decode()
    except InvalidToken:
        return default


def delete(key: str):
    c = db.connect()
    with c:
        _table(c)
        c.execute("delete from settings where key=?", (key,))
