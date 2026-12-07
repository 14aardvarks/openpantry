"""Routes that push verified ingredients into OpenNutrition. Admin sets the connection; any user publishes their own."""
import json
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import auth, db, opennutrition as on, settings

router = APIRouter(prefix="/api/publish")
BACKUPS = os.path.join(os.path.dirname(os.environ.get("PANTRY_DB", "/data/pantry.db")), "backups")


def _conn():
    dsn = settings.get("opennutrition_dsn")
    if not dsn:
        raise HTTPException(409, "Enter the OpenNutrition connection in Admin first.")
    try:
        return on.connect(dsn)
    except Exception as e:
        raise HTTPException(502, f"Could not reach the OpenNutrition database: {str(e)[:200]}")


def _mine(user, ids=None):
    rows = db.connect().execute("select * from ingredients where owner=? order by lower(name)", (user,)).fetchall()
    items = [db.row_to_dict(r) for r in rows]
    if ids:
        items = [i for i in items if i["id"] in ids]
    ok = [i for i in items if i["status"] == "verified"]
    return ok, len(items) - len(ok)


@router.get("/status")
def status(user: str = Depends(auth.current_user)):
    c = _conn()
    try:
        problems = on.schema_problems(c)
        owner_err = None
        if not problems:
            try:
                on.resolve_owner(c, settings.get("opennutrition_user_email"))
            except on.PublishError as e:
                owner_err = str(e)
        return {"ok": not problems and not owner_err, "problems": problems + ([owner_err] if owner_err else []),
                "backed_up": settings.get("opennutrition_backed_up") == "1"}
    finally:
        c.close()


class Run(BaseModel):
    dry_run: bool = True
    ids: list[str] | None = None


@router.post("")
def run(r: Run, user: str = Depends(auth.current_user)):
    items, skipped = _mine(user, r.ids)
    c = _conn()
    try:
        problems = on.schema_problems(c)
        if problems:
            raise HTTPException(409, "OpenNutrition changed shape, so nothing was written. " + " ".join(problems))
        try:
            owner = on.resolve_owner(c, settings.get("opennutrition_user_email"))
        except on.PublishError as e:
            raise HTTPException(409, str(e))
        p = on.plan(c, items, owner)
        out = {"dry_run": r.dry_run, "skipped_unverified": skipped, "plan": on.public_plan(p)}
        if r.dry_run:
            return out
        if settings.get("opennutrition_backed_up") != "1":
            out["backup"] = on.backup(c, BACKUPS)
            settings.put("opennutrition_backed_up", "1")
        out["result"] = on.apply(c, p)
        return out
    finally:
        c.close()


@router.post("/backup")
def backup(user: str = Depends(auth.require_admin)):
    """Take a fresh backup, for example right before updating OpenNutrition."""
    c = _conn()
    try:
        return {"backup": on.backup(c, BACKUPS)}
    finally:
        c.close()


@router.get("/pull")
def pull(user: str = Depends(auth.require_admin)):
    c = _conn()
    try:
        return {"version": 1, "foods": on.pull(c)}
    finally:
        c.close()
