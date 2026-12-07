import json
import os
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, nutrition

app = FastAPI(title="openPantry")
STATIC = os.path.join(os.path.dirname(__file__), "static")


def current_user() -> str:
    """Placeholder until Authentik sign-in lands. Every request is the same local user."""
    return "local"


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


@app.get("/api/export")
def export(user: str = Depends(current_user)):
    rows = db.connect().execute("select * from ingredients where owner=? order by lower(name)", (user,)).fetchall()
    return {"version": 1, "ingredients": [db.row_to_dict(r) for r in rows]}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")
