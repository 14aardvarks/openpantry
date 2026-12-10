import json
import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from starlette.middleware.sessions import SessionMiddleware

from . import admin, ai, auth, db, lookup, nutrition, publish, recipe_routes, backup_routes, settings, sync_routes

async def _auto_sync():
    """Optional background recheck so edits in Mealie are picked up without pressing anything."""
    import asyncio
    while True:
        try:
            mins = max(5, int(settings.get("mealie_sync_minutes") or 15))
        except ValueError:
            mins = 15
        await asyncio.sleep(mins * 60)
        if settings.get("mealie_auto_sync") != "1":
            continue
        try:
            admin_row = db.connect().execute("select id from users where role='admin' and disabled=0 order by created_at limit 1").fetchone()
            if admin_row:
                await asyncio.to_thread(sync_routes.locked_sync, admin_row["id"], False, True)
        except Exception:
            pass  # next round tries again; the manual button shows the real error


@asynccontextmanager
async def lifespan(_):
    import asyncio
    task = asyncio.create_task(_auto_sync())
    yield
    task.cancel()


app = FastAPI(title="openPantry", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=auth.session_secret(), same_site="lax", max_age=60 * 60 * 24 * 30,
                   https_only=os.environ.get("PANTRY_COOKIE_SECURE", "0") == "1")
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(publish.router)
app.include_router(recipe_routes.router)
app.include_router(sync_routes.router)
app.include_router(backup_routes.router)
STATIC = os.path.join(os.path.dirname(__file__), "static")


current_user = auth.current_user


class Entry(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    brand: str | None = Field(default=None, max_length=200)
    barcode: str | None = None
    serving_label: str | None = Field(default=None, max_length=200)
    serving_size: float | None = Field(default=None, gt=0)
    basis_unit: Literal["g", "ml"] = "g"
    entered_per: Literal["serving", "100"] = "serving"
    values: dict[str, float | None] = {}
    source: str = "manual"
    verified: bool = False


class Preview(BaseModel):
    serving_size: float | None = None
    entered_per: Literal["serving", "100"] = "serving"
    values: dict[str, float | None] = {}


def compute(entered_per, serving_size, values):
    clean = {k: v for k, v in values.items() if k in nutrition.KEYS and v is not None}
    if entered_per == "serving":
        if not serving_size:
            raise HTTPException(422, "Serving size is needed to convert label values to per 100.")
        per100 = nutrition.to_per_100(clean, serving_size)
    else:
        per100 = {k: round(float(v), 4) for k, v in clean.items()}
    return per100, nutrition.check(per100, serving_size)


@app.post("/api/preview")
def preview(p: Preview):
    per100, warnings = compute(p.entered_per, p.serving_size, p.values)
    return {"per100": per100, "warnings": warnings}


def save(e: Entry, owner: str, ing_id: str | None = None):
    per100, warnings = compute(e.entered_per, e.serving_size, e.values)
    barcodes = nutrition.barcode_variants(e.barcode or "")
    c = db.connect()
    with c:
        if ing_id is None:
            ing_id = db.new_id()
            c.execute(
                "insert into ingredients values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ing_id, owner, e.name.strip(), e.brand, json.dumps(barcodes), e.serving_label, e.serving_size,
                 e.basis_unit, json.dumps(per100), e.source, "verified" if e.verified else "draft", db.now(), db.now()),
            )
        else:
            cur = c.execute(
                "update ingredients set name=?, brand=?, barcodes=?, serving_label=?, serving_size=?, basis_unit=?,"
                " nutrients=?, source=?, status=?, updated_at=? where id=? and owner=?",
                (e.name.strip(), e.brand, json.dumps(barcodes), e.serving_label, e.serving_size, e.basis_unit,
                 json.dumps(per100), e.source, "verified" if e.verified else "draft", db.now(), ing_id, owner),
            )
            if cur.rowcount == 0:
                raise HTTPException(404, "Not found")
    row = c.execute("select * from ingredients where id=?", (ing_id,)).fetchone()
    return {**db.row_to_dict(row), "warnings": warnings}


@app.post("/api/ingredients", status_code=201)
def create(e: Entry, user: str = Depends(current_user)):
    return save(e, user)


@app.put("/api/ingredients/{ing_id}")
def update(ing_id: str, e: Entry, user: str = Depends(current_user)):
    return save(e, user, ing_id)


@app.get("/api/ingredients")
def list_ingredients(q: str = "", user: str = Depends(current_user)):
    c = db.connect()
    like = f"%{q.strip().lower()}%"
    rows = c.execute(
        "select * from ingredients where owner=? and (lower(name) like ? or lower(coalesce(brand,'')) like ? or barcodes like ?)"
        " order by lower(name)", (user, like, like, like)).fetchall()
    return [db.row_to_dict(r) for r in rows]


@app.get("/api/ingredients/{ing_id}")
def get_one(ing_id: str, user: str = Depends(current_user)):
    r = db.connect().execute("select * from ingredients where id=? and owner=?", (ing_id, user)).fetchone()
    if not r:
        raise HTTPException(404, "Not found")
    d = db.row_to_dict(r)
    d["warnings"] = nutrition.check(d["nutrients"], d["serving_size"])
    return d


@app.delete("/api/ingredients/{ing_id}", status_code=204)
def delete(ing_id: str, user: str = Depends(current_user)):
    c = db.connect()
    with c:
        if c.execute("delete from ingredients where id=? and owner=?", (ing_id, user)).rowcount == 0:
            raise HTTPException(404, "Not found")


@app.get("/api/barcode/{code}")
def by_barcode(code: str, user: str = Depends(current_user)):
    for v in nutrition.barcode_variants(code):
        r = db.connect().execute(
            "select * from ingredients where owner=? and barcodes like ?", (user, f'%"{v}"%')).fetchone()
        if r:
            return db.row_to_dict(r)
    raise HTTPException(404, "Not in your pantry")


@app.get("/api/lookup/{code}")
def lookup_code(code: str, user: str = Depends(current_user)):
    variants = nutrition.barcode_variants(code)
    if not variants:
        raise HTTPException(422, "That is not a barcode.")
    if not any(lookup.valid_gtin(v) for v in variants):
        raise HTTPException(422, "The check digit is wrong. Try the scan again or type it in.")
    try:
        return {"mine": by_barcode(code, user)}
    except HTTPException:
        pass
    candidate, errors = lookup.lookup(code, variants, usda_key=settings.get("usda_api_key"))
    if candidate:
        return {"candidate": candidate}
    if errors:
        raise HTTPException(502, "Could not reach the food databases (" + "; ".join(errors) + "). Enter it by hand.")
    raise HTTPException(404, "No database knows this barcode. Enter it by hand or photograph the label.")


class KeyIn(BaseModel):
    key: str = Field(min_length=10, max_length=300)


class DescribeIn(BaseModel):
    text: str = Field(max_length=2000)


def need_key(user: str) -> str:
    key = ai.get_key(user)
    if not key:
        raise HTTPException(400, "Claude is not set up. Add a key in Settings, or enter the product by hand.")
    return key


def ai_call(fn, *a):
    try:
        return fn(*a)
    except ai.AIError as e:
        raise HTTPException(e.status, str(e))


@app.get("/api/claude/status")
def claude_status(user: str = Depends(current_user)):
    return {"configured": bool(ai.get_key(user)), "personal": bool(settings.get(f"user:{user}:claude_key"))}


@app.put("/api/claude/key", status_code=204)
def claude_key_set(k: KeyIn, user: str = Depends(current_user)):
    settings.put(f"user:{user}:claude_key", k.key.strip(), secret=True)


@app.delete("/api/claude/key", status_code=204)
def claude_key_delete(user: str = Depends(current_user)):
    settings.delete(f"user:{user}:claude_key")


@app.post("/api/claude/label")
async def claude_label(image: UploadFile = File(...), user: str = Depends(current_user)):
    key = need_key(user)
    data = await image.read(ai.MAX_IMAGE + 1)
    return {"candidate": ai_call(ai.read_label, data, image.content_type or "", key)}


@app.post("/api/claude/describe")
def claude_describe(d: DescribeIn, user: str = Depends(current_user)):
    return {"candidate": ai_call(ai.describe, d.text, need_key(user))}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "recipes.html"))


@app.get("/pantry.html")
def pantry_page():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/settings.html")
def settings_page():
    return FileResponse(os.path.join(STATIC, "settings.html"))


@app.get("/login.html")
def login_page():
    return FileResponse(os.path.join(STATIC, "login.html"))


@app.get("/recipes.html")
def recipes_page():
    return FileResponse(os.path.join(STATIC, "recipes.html"))


@app.get("/admin.html")
def admin_page():
    return FileResponse(os.path.join(STATIC, "admin.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")
