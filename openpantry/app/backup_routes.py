"""Everything of yours as one JSON file, and a way to put it back."""
import json

from fastapi import APIRouter, Depends, HTTPException

from . import auth, db

router = APIRouter(prefix="/api")


@router.get("/export")
def export(user: str = Depends(auth.current_user)):
    c = db.connect()
    ings = [db.row_to_dict(r) for r in c.execute("select * from ingredients where owner=? order by lower(name)", (user,))]
    recs = []
    for r in c.execute("select * from recipes where owner=? order by lower(name)", (user,)).fetchall():
        d = dict(r)
        d["items"] = [dict(i) | {"general": json.loads(i["general"]) if i["general"] else None}
                      for i in c.execute("select * from recipe_items where recipe_id=? order by position", (r["id"],))]
        recs.append(d)
    return {"version": 2, "ingredients": ings, "recipes": recs}


@router.post("/import")
def restore(data: dict, user: str = Depends(auth.current_user)):
    """Adds what is missing. An ingredient with the same name and brand is left alone, and recipes point at it."""
    if not isinstance(data.get("ingredients"), list):
        raise HTTPException(422, "That is not an openPantry export.")
    c = db.connect()
    idmap, added_i, added_r = {}, 0, 0
    with c:
        for i in data["ingredients"]:
            ex = c.execute("select id from ingredients where owner=? and lower(name)=lower(?) and lower(coalesce(brand,''))=lower(?)",
                           (user, i["name"], i.get("brand") or "")).fetchone()
            if ex:
                idmap[i["id"]] = ex["id"]; continue
            nid = db.new_id(); idmap[i["id"]] = nid; added_i += 1
            c.execute("insert into ingredients values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (nid, user, i["name"], i.get("brand"), json.dumps(i.get("barcodes") or []), i.get("serving_label"),
                       i.get("serving_size"), i.get("basis_unit") or "g", json.dumps(i.get("nutrients") or {}),
                       i.get("source") or "manual", i.get("status") or "draft", db.now(), db.now()))
        for r in data.get("recipes") or []:
            if c.execute("select 1 from recipes where owner=? and lower(name)=lower(?)", (user, r["name"])).fetchone():
                continue
            rid = db.new_id(); added_r += 1
            c.execute("insert into recipes (id, owner, name, servings, cooked_weight_g, notes, source, created_at, updated_at) values (?,?,?,?,?,?,?,?,?)",
                      (rid, user, r["name"], r.get("servings") or 1, r.get("cooked_weight_g"), r.get("notes"), r.get("source"), db.now(), db.now()))
            for n, it in enumerate(r.get("items") or []):
                c.execute("insert into recipe_items (id, recipe_id, position, text, ingredient_id, general, amount, unit) values (?,?,?,?,?,?,?,?)",
                          (db.new_id(), rid, n, it.get("text"), idmap.get(it.get("ingredient_id")),
                           json.dumps(it["general"]) if it.get("general") else None, it.get("amount"), it.get("unit")))
    return {"ingredients_added": added_i, "recipes_added": added_r}
