"""Admin-only routes: sign-in, Claude and food-source settings, and users. Secrets are write-only."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import auth, db, settings

router = APIRouter(prefix="/api/admin", dependencies=[Depends(auth.require_admin)])

PLAIN = ["oidc_issuer", "oidc_client_id", "oidc_label", "oidc_admin_group", "oidc_user_group", "oidc_groups_claim",
         "claude_model", "mealie_url", "mealie_auto_sync", "mealie_sync_minutes", "mealie_autofill_foods", "mealie_only_mine", "password_login", "opennutrition_user_email"]
SECRET = ["oidc_client_secret", "claude_key", "usda_api_key", "mealie_token", "opennutrition_dsn"]


class SettingsIn(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


@router.get("/settings")
def get_settings():
    out = {k: settings.get(k, "") for k in PLAIN}
    out["password_login"] = settings.get("password_login", "1")
    out["secrets_set"] = {k: bool(settings.get(k)) for k in SECRET}
    out["redirect_hint"] = "/auth/oidc/callback"
    return out


@router.put("/settings")
def put_settings(s: SettingsIn):
    for k, v in s.values.items():
        if k not in PLAIN and k not in SECRET:
            raise HTTPException(422, f"Unknown setting {k}.")
        v = v.strip()
        if len(v) > 500:
            raise HTTPException(422, f"{k} is too long.")
        if k in SECRET:
            if v:  # empty means keep what is saved
                settings.put(k, v, secret=True)
        elif k == "password_login":
            if v not in ("0", "1"):
                raise HTTPException(422, "password_login must be 0 or 1.")
            if v == "0" and not auth.oidc_ready():
                raise HTTPException(409, "Set up Authentik first, so you cannot lock yourself out.")
            settings.put(k, v)
        else:
            settings.put(k, v)
    return get_settings()


@router.delete("/settings/{name}", status_code=204)
def clear_secret(name: str):
    if name not in SECRET:
        raise HTTPException(404, "Unknown setting.")
    settings.delete(name)


@router.post("/oidc/test")
async def oidc_test():
    c = auth.oidc_config()
    if not c["issuer"]:
        raise HTTPException(422, "Enter the issuer URL first.")
    err = await auth.test_discovery(c["issuer"])
    return {"ok": not err, "message": err or "Connected. Authentik answered with a valid configuration."}


def _public(r):
    return {"id": r["id"], "username": r["username"], "email": r["email"], "role": r["role"], "disabled": bool(r["disabled"]),
            "sso": bool(r["oidc_sub"]), "global_claude_off": settings.get(f"user:{r['id']}:global_claude_off") == "1"}


@router.get("/users")
def users():
    rows = db.connect().execute("select * from users order by lower(username)").fetchall()
    return [_public(r) for r in rows]


class NewUser(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=200)
    role: Literal["admin", "user"] = "user"


@router.post("/users", status_code=201)
def new_user(u: NewUser):
    try:
        row = auth.create_user(u.username.strip(), role=u.role, password=u.password)
    except Exception:
        raise HTTPException(409, "That username is taken.")
    return _public(row)


class UserEdit(BaseModel):
    role: Literal["admin", "user"] | None = None
    disabled: bool | None = None
    global_claude_off: bool | None = None


@router.put("/users/{uid}")
def edit_user(uid: str, e: UserEdit):
    c = db.connect()
    r = c.execute("select * from users where id=?", (uid,)).fetchone()
    if not r:
        raise HTTPException(404, "No such user.")
    new_role = e.role or r["role"]
    new_disabled = r["disabled"] if e.disabled is None else int(e.disabled)
    if r["role"] == "admin" and (new_role != "admin" or new_disabled):
        others = c.execute("select count(*) from users where role='admin' and disabled=0 and id<>?", (uid,)).fetchone()[0]
        if others == 0:
            raise HTTPException(409, "That is the last admin. Make someone else an admin first.")
    with c:
        c.execute("update users set role=?, disabled=? where id=?", (new_role, new_disabled, uid))
    if e.global_claude_off is not None:
        key = f"user:{uid}:global_claude_off"
        settings.put(key, "1") if e.global_claude_off else settings.delete(key)
    return _public(c.execute("select * from users where id=?", (uid,)).fetchone())
