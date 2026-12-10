import json
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import auth, db, mealie_sync, opennutrition as on, recipes, settings
from .publish import BACKUPS, _conn

router = APIRouter(prefix="/api")


class Item(BaseModel):
    text: str | None = None
    key: str | None = None
    skip: bool = False
    ingredient_id: str | None = None
    general: dict | None = None  # {"food_id", "name", "nutrients"}
    amount: float | None = Field(default=None, ge=0)  # in the food's own g or ml
    unit: Literal["g", "ml"] | None = None
    qty: float | None = Field(default=None, ge=0)  # what you typed, in qunit
    qunit: str | None = Field(default=None, max_length=12)


class RecipeIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    servings: float = Field(default=1, gt=0)
    cooked_weight_g: float | None = Field(default=None, gt=0)
    notes: str | None = None
    source: str | None = None
    mealie_slug: str | None = None
    items: list[Item] = []


def _pantry(user):
    rows = db.connect().execute("select * from ingredients where owner=?", (user,)).fetchall()
    return {r["id"]: db.row_to_dict(r) for r in rows}


def _load(rid, user, full=True):
    c = db.connect()
    r = c.execute("select * from recipes where id=? and owner=?", (rid, user)).fetchone()
    if not r:
        raise HTTPException(404, "No such recipe.")
    rec = dict(r)
    items = [dict(i) | {"general": json.loads(i["general"]) if i["general"] else None, "skip": bool(i["skip"])}
             for i in c.execute("select * from recipe_items where recipe_id=? order by position", (rid,)).fetchall()]
    rec["items"] = items
    t, problems = recipes.totals(items, _pantry(user))
    rec |= {"total": t, "per_serving": recipes.per_serving(t, rec["servings"]),
            "per_100_cooked": recipes.per_100_cooked(t, rec["cooked_weight_g"]), "problems": problems}
    return rec


def _save(rid, r: RecipeIn, user, creating):
    c = db.connect()
    pantry = _pantry(user)
    for it in r.items:
        if it.ingredient_id and it.ingredient_id not in pantry:
            raise HTTPException(422, "One of the ingredients is not in your pantry.")
    need = [it for it in r.items if it.general and it.general.get("food_id") and not it.general.get("nutrients")]
    if need:
        oc = _conn()
        try:
            for it in need:
                f = oc.execute("select name, nutrients from foods where id=%s", (it.general["food_id"],)).fetchone()
                if not f:
                    raise HTTPException(422, f"General food not found for {it.text or 'an item'}.")
                it.general = {"food_id": it.general["food_id"], "name": f["name"], "nutrients": f["nutrients"]}
        finally:
            oc.close()
    for it in r.items:
        if it.skip or it.qty is None or not it.qunit:
            continue
        if it.amount is not None:
            continue  # already worked out (an import)
        if it.ingredient_id:
            ing = pantry[it.ingredient_id]
            it.amount = recipes.convert(it.qty, it.qunit, ing["basis_unit"], ing.get("serving_size"), ing.get("serving_label"))
        else:
            g = it.general or {}
            it.amount = recipes.convert(it.qty, it.qunit, g.get("basis_unit") or "g", None, None, g.get("servings"))
    with c:
        if creating:
            c.execute("insert into recipes (id, owner, name, servings, cooked_weight_g, notes, source, created_at, updated_at) values (?,?,?,?,?,?,?,?,?)",
                      (rid, user, r.name.strip(), r.servings, r.cooked_weight_g, r.notes, r.source, db.now(), db.now()))
        else:
            if c.execute("update recipes set name=?, servings=?, cooked_weight_g=?, notes=?, updated_at=? where id=? and owner=?",
                         (r.name.strip(), r.servings, r.cooked_weight_g, r.notes, db.now(), rid, user)).rowcount == 0:
                raise HTTPException(404, "No such recipe.")
            c.execute("delete from recipe_items where recipe_id=?", (rid,))
        if r.mealie_slug:
            c.execute("update recipes set mealie_slug=? where id=? and mealie_slug is null", (r.mealie_slug, rid))
        for n, it in enumerate(r.items):
            c.execute("insert into recipe_items (id, recipe_id, position, text, key, ingredient_id, general, amount, unit, skip, entered_qty, entered_unit) values (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (db.new_id(), rid, n, it.text, it.key, None if it.skip else it.ingredient_id, None if it.skip else (json.dumps(it.general) if it.general else None),
                       None if it.skip else it.amount, it.unit or (pantry[it.ingredient_id]["basis_unit"] if it.ingredient_id else ((it.general or {}).get("basis_unit") or "g")), int(it.skip),
                       None if it.skip else it.qty, None if it.skip else it.qunit))
    return _load(rid, user)


def _remember(user, r: RecipeIn):
    """A match you chose is remembered, so the same ingredient line matches itself in every recipe from now on."""
    c = db.connect()
    with c:
        for it in r.items:
            if not it.key:
                continue
            choice = recipes.SKIP if it.skip else it.ingredient_id
            if choice:
                c.execute("insert into ingredient_map (owner, key, ingredient_id) values (?,?,?) "
                          "on conflict(owner, key) do update set ingredient_id=excluded.ingredient_id", (user, it.key, choice))
            else:  # un-skipped with nothing chosen yet: forget the old skip
                c.execute("delete from ingredient_map where owner=? and key=? and ingredient_id=?", (user, it.key, recipes.SKIP))


def _autopublish(rid, user):
    """A saved recipe goes straight into OpenNutrition when it is connected and the recipe is complete."""
    rec = _load(rid, user)
    if rec["problems"] or not rec["items"]:
        return {"status": "waiting", "note": "Some lines still need an ingredient or an amount, so OpenNutrition was not updated."}
    if not settings.get("opennutrition_dsn"):
        return {"status": "skipped", "note": "OpenNutrition is not connected."}
    try:
        out = publish_recipe(rid, user, False)
    except HTTPException as e:
        return {"status": "failed", "note": str(e.detail)[:200]}
    if out["problems"]:
        return {"status": "failed", "note": out["problems"][0]}
    with db.connect() as c:
        c.execute("update recipes set on_hash=? where id=?", (recipes.fingerprint(rec), rid))
    return {"status": "published", "action": out["action"]}


@router.post("/recipes", status_code=201)
def create(r: RecipeIn, user: str = Depends(auth.current_user)):
    out = _save(db.new_id(), r, user, True)
    _remember(user, r)
    return out | {"publish": _autopublish(out["id"], user)}


@router.put("/recipes/{rid}")
def update(rid: str, r: RecipeIn, user: str = Depends(auth.current_user)):
    out = _save(rid, r, user, False)
    _remember(user, r)
    return out | {"publish": _autopublish(rid, user)}


@router.get("/recipes")
def listing(user: str = Depends(auth.current_user)):
    rows = db.connect().execute("select id from recipes where owner=? order by lower(name)", (user,)).fetchall()
    return [_load(r["id"], user) for r in rows]


@router.get("/recipes/{rid}")
def get(rid: str, user: str = Depends(auth.current_user)):
    return _load(rid, user)


@router.delete("/recipes/{rid}", status_code=204)
def delete(rid: str, user: str = Depends(auth.current_user)):
    with db.connect() as c:
        if c.execute("delete from recipes where id=? and owner=?", (rid, user)).rowcount == 0:
            raise HTTPException(404, "No such recipe.")


@router.get("/foods/search")
def food_search(q: str, user: str = Depends(auth.current_user)):
    """General foods (USDA and others) from OpenNutrition, for lines you have not added to your pantry."""
    q = recipes.food_phrase(q, q) or q  # plural and prep words out: "sweet potatoes" finds "sweet potato"
    c = _conn()
    try:
        return [{"food_id": str(f["id"]), "name": f["name"], "brand": f["brand"], "source": f["source"],
                 "nutrients": f["nutrients"], "basis_unit": f["basis_unit"], "servings": f["servings"]} for f in on.search_foods(c, q)]
    finally:
        c.close()


_mealie = mealie_sync.conn


@router.get("/mealie/recipes")
def mealie_list(user: str = Depends(auth.current_user)):
    url, h = _mealie()
    try:
        r = httpx.get(f"{url}/api/recipes", params={"perPage": 200}, headers=h, timeout=20)
        r.raise_for_status()
    except Exception as e:
        raise HTTPException(502, f"Could not read Mealie: {str(e)[:160]}")
    return [{"slug": x["slug"], "name": x["name"]} for x in r.json().get("items", [])]


@router.post("/mealie/import/{slug}")
def mealie_import(slug: str, user: str = Depends(auth.current_user)):
    """Draft a recipe from Mealie with ingredients matched to your pantry. Nothing is saved until you save it."""
    url, h = _mealie()
    try:
        r = httpx.get(f"{url}/api/recipes/{slug}", headers=h, timeout=20)
        r.raise_for_status()
    except Exception as e:
        raise HTTPException(502, f"Could not read that recipe from Mealie: {str(e)[:160]}")
    d = recipes.parse_mealie(r.json(), list(_pantry(user).values()), _memory(user))
    return d | {"mealie_slug": slug}


def _memory(user):
    return {r["key"]: r["ingredient_id"] for r in db.connect().execute("select key, ingredient_id from ingredient_map where owner=?", (user,))}


class PubIn(BaseModel):
    dry_run: bool = True


def publish_recipe(rid, user, dry_run):
    rec = _load(rid, user)
    c = _conn()
    try:
        problems = on.schema_problems(c) + on.recipe_schema_problems(c)
        if problems:
            raise HTTPException(409, "OpenNutrition changed shape, so nothing was written. " + " ".join(problems))
        try:
            owner = on.resolve_owner(c, settings.get("opennutrition_user_email"))
        except on.PublishError as e:
            raise HTTPException(409, str(e))
        p = on.plan_recipe(c, rec, rec["items"], _pantry(user))
        out = {"dry_run": dry_run, "action": p["action"], "problems": p["problems"], "items": len(p["rows"]),
               "per_serving": rec["per_serving"]}
        if dry_run or p["problems"]:
            return out
        if settings.get("opennutrition_backed_up") != "1":
            out["backup"] = on.backup(c, BACKUPS)
            settings.put("opennutrition_backed_up", "1")
        on_id = on.apply_recipe(c, rec, p, owner)
        db.connect().execute("update recipes set on_id=? where id=?", (on_id, rid)).connection.commit()
        out["published_id"] = on_id
        return out
    finally:
        c.close()


@router.post("/recipes/{rid}/publish")
def publish(rid: str, body: PubIn, user: str = Depends(auth.current_user)):
    return publish_recipe(rid, user, body.dry_run)
