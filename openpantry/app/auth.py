"""Local accounts and Authentik (OIDC) sign-in. The session cookie holds only the user id."""
import base64
import hashlib
import hmac
import os
import secrets

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import db, settings

router = APIRouter()


# ---- passwords ----
def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def check_password(pw: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt, h = stored.split("$")
    calc = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(calc, base64.b64decode(h))


# ---- config (set in the admin page, env as fallback) ----
def cfg(name: str, default: str = "") -> str:
    return settings.get(name) or os.environ.get(name.upper()) or default


def oidc_config() -> dict:
    return {
        "issuer": cfg("oidc_issuer"), "client_id": cfg("oidc_client_id"), "client_secret": cfg("oidc_client_secret"),
        "label": cfg("oidc_label", "Authentik"), "admin_group": cfg("oidc_admin_group", "admin"),
        "user_group": cfg("oidc_user_group", "user"), "groups_claim": cfg("oidc_groups_claim", "groups"),
    }


def oidc_ready() -> bool:
    c = oidc_config()
    return bool(c["issuer"] and c["client_id"] and c["client_secret"])


def password_login_enabled() -> bool:
    return settings.get("password_login", "1") != "0"


def session_secret() -> str:
    s = settings.get("session_secret")
    if not s:
        s = secrets.token_urlsafe(48)
        settings.put("session_secret", s, secret=True)
    return s


# ---- users ----
def user_by_id(uid: str):
    r = db.connect().execute("select * from users where id=? and disabled=0", (uid,)).fetchone()
    return dict(r) if r else None


def any_users() -> bool:
    return db.connect().execute("select 1 from users limit 1").fetchone() is not None


def current_user_row(request: Request) -> dict:
    uid = request.session.get("uid")
    u = user_by_id(uid) if uid else None
    if not u:
        raise HTTPException(401, "setup" if not any_users() else "Sign in first.")
    return u


def current_user(u: dict = Depends(current_user_row)) -> str:
    return u["id"]


def require_admin(u: dict = Depends(current_user_row)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Admins only.")
    return u


def create_user(username, email=None, display=None, role="user", password=None, sub=None) -> dict:
    uid = db.new_id()
    c = db.connect()
    with c:
        c.execute("insert into users values (?,?,?,?,?,?,?,0,?)",
                  (uid, username, email, display or username, role, hash_password(password) if password else None, sub, db.now()))
    return user_by_id(uid)


def resolve_oidc(claims: dict, conf: dict):
    """Map identity claims to (allowed, role). Pure, so it is easy to test."""
    groups = claims.get(conf["groups_claim"] or "groups") or []
    if isinstance(groups, str):
        groups = [groups]
    is_admin = bool(conf["admin_group"]) and conf["admin_group"] in groups
    allowed = is_admin or not conf["user_group"] or conf["user_group"] in groups
    return allowed, "admin" if is_admin else "user"


def sign_in_oidc(claims: dict, conf: dict) -> dict:
    allowed, role = resolve_oidc(claims, conf)
    if not allowed:
        raise HTTPException(403, "Your account is not in a group that may use openPantry.")
    sub, email = claims.get("sub"), (claims.get("email") or "").lower() or None
    name = claims.get("preferred_username") or (email or sub or "user").split("@")[0]
    c = db.connect()
    r = c.execute("select * from users where oidc_sub=?", (sub,)).fetchone()
    if not r and email:
        r = c.execute("select * from users where lower(email)=?", (email,)).fetchone()  # link an existing local account
    if r:
        with c:
            c.execute("update users set oidc_sub=?, email=coalesce(?, email), display_name=coalesce(?, display_name), role=? where id=?",
                      (sub, email, claims.get("name"), role, r["id"]))
        u = user_by_id(r["id"])
    else:
        base, n = name, 1
        while c.execute("select 1 from users where username=?", (name,)).fetchone():
            n += 1; name = f"{base}{n}"
        u = create_user(name, email, claims.get("name"), role, None, sub)
    if not u:
        raise HTTPException(403, "This account is disabled.")
    return u


# ---- routes ----
class Creds(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=200)


@router.get("/api/auth/state")
def state(request: Request):
    uid = request.session.get("uid")
    u = user_by_id(uid) if uid else None
    return {"setup_needed": not any_users(), "signed_in": bool(u), "user": u and {"id": u["id"], "username": u["username"], "role": u["role"]},
            "oidc": oidc_ready(), "oidc_label": oidc_config()["label"], "password_login": password_login_enabled()}


@router.post("/api/auth/setup")
def setup(c: Creds, request: Request):
    if any_users():
        raise HTTPException(409, "Already set up.")
    u = create_user(c.username.strip(), role="admin", password=c.password)
    request.session["uid"] = u["id"]
    return {"ok": True}


@router.post("/api/auth/login")
def login(c: Creds, request: Request):
    if not password_login_enabled():
        raise HTTPException(403, "Password sign-in is turned off. Use Authentik.")
    r = db.connect().execute("select * from users where username=? and disabled=0", (c.username.strip(),)).fetchone()
    if not r or not check_password(c.password, r["password_hash"]):
        raise HTTPException(401, "Wrong username or password.")
    request.session["uid"] = r["id"]
    return {"ok": True}


@router.post("/api/auth/logout", status_code=204)
def logout(request: Request):
    request.session.clear()


def _oauth():
    from authlib.integrations.starlette_client import OAuth
    conf = oidc_config()
    o = OAuth()
    issuer = conf["issuer"].rstrip("/") + "/"
    o.register("idp", client_id=conf["client_id"], client_secret=conf["client_secret"],
               server_metadata_url=issuer + ".well-known/openid-configuration",
               client_kwargs={"scope": "openid email profile groups", "code_challenge_method": "S256"})
    return o.idp


def redirect_uri(request: Request) -> str:
    base = os.environ.get("PANTRY_PUBLIC_URL") or str(request.base_url).rstrip("/")
    return base + "/auth/oidc/callback"


@router.get("/auth/oidc/login")
async def oidc_login(request: Request):
    if not oidc_ready():
        raise HTTPException(400, "Authentik sign-in is not set up.")
    return await _oauth().authorize_redirect(request, redirect_uri(request))


@router.get("/auth/oidc/callback")
async def oidc_callback(request: Request):
    if not oidc_ready():
        raise HTTPException(400, "Authentik sign-in is not set up.")
    try:
        token = await _oauth().authorize_access_token(request)
    except Exception as e:  # authlib raises several types for bad state, expired codes and so on
        raise HTTPException(400, f"Sign-in failed ({e.__class__.__name__}). Try again.")
    claims = dict(token.get("userinfo") or {})
    u = sign_in_oidc(claims, oidc_config())
    request.session["uid"] = u["id"]
    return RedirectResponse("/")


async def test_discovery(issuer: str) -> str:
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(url)
    except httpx.HTTPError as e:
        return f"Could not reach {url} ({e.__class__.__name__})."
    if r.status_code != 200:
        return f"The issuer answered HTTP {r.status_code} at {url}. Check the slug and the trailing slash."
    try:
        r.json()["authorization_endpoint"]
    except Exception:
        return "That URL answered, but it is not an OpenID configuration."
    return ""
