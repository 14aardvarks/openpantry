"""Mealie sync. openPantry owns the nutrition numbers: it reads recipes from Mealie, matches their ingredients to your
pantry, and writes the computed numbers back to Mealie and into OpenNutrition. It only rechecks what changed."""
import json
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from . import auth, db, mealie_sync as ms, recipes, recipe_routes as rr, settings

router = APIRouter(prefix="/api/mealie")
_lock = threading.Lock()


def _merge(draft, old_items):
    """Keep choices you already made. Same line: keep everything. Same ingredient, new wording: keep the match."""
    by_text = {o["text"]: o for o in old_items}
    by_key = {}
    for o in old_items:
        by_key.setdefault(o.get("key"), o)
    for it in draft["items"]:
        o = by_text.get(it["text"])
        if o:
            it.update(ingredient_id=o["ingredient_id"], general=o["general"], amount=o["amount"], unit=o["unit"], skip=bool(o.get("skip")),
                      qty=o.get("entered_qty"), qunit=o.get("entered_unit"))
            continue
        o = by_key.get(it["key"])
        if o and not it["ingredient_id"]:
            it["ingredient_id"], it["general"] = o["ingredient_id"], o["general"]


def _general_conn():
    return rr._conn()


def autofill(draft):
    """Whole foods with no pantry match get the closest general food (USDA first), flagged as an estimate, so recipes complete themselves."""
    if settings.get("mealie_autofill_foods") == "0":
        return 0
    try:
        oc = _general_conn()
    except Exception:
        return 0
    n = 0
    try:
        for it in draft["items"]:
            if it.get("skip") or it.get("ingredient_id") or it.get("general"):
                continue
            q = recipes.food_phrase(it["text"], it.get("_food"))
            if len(q) < 2:
                continue
            try:
                f = oc.execute("select id, name, basis_unit, nutrients, servings from foods where status='active' and brand is null and search_text ilike %s "
                               "order by (source='user') desc, (source='usda') desc, length(name) limit 1", ("%" + q + "%",)).fetchone()
            except Exception:
                continue
            if not f or not f["nutrients"]:
                continue
            hint = next((w for w in ("small", "medium", "large") if w in it["text"].lower()), "")
            it["general"] = {"food_id": str(f["id"]), "name": f["name"], "nutrients": f["nutrients"], "estimate": True,
                          "basis_unit": f["basis_unit"], "servings": f.get("servings") or []}
            if it.get("amount") is None:
                it["amount"] = recipes.serving_grams(f.get("servings") or [], it.get("_qty"), it.get("_unit"), f["basis_unit"], hint)
            it["unit"] = f["basis_unit"] if it.get("amount") is not None else None
            if it.get("amount") is not None and it.get("_qty"):
                it["qty"], it["qunit"] = it["_qty"], recipes.normalize_unit(it.get("_unit")) or ("each" if not it.get("_unit") else None)
            n += 1
    finally:
        oc.close()
    return n


def _recipe_in(draft, row=None):
    return rr.RecipeIn(name=draft["name"][:200], servings=draft["servings"], source="mealie",
                       cooked_weight_g=row["cooked_weight_g"] if row else None, notes=row["notes"] if row else None,
                       items=[rr.Item(text=i["text"], key=i.get("key"), ingredient_id=i["ingredient_id"], general=i.get("general"),
                                      amount=i["amount"], unit=i.get("unit"), qty=i.get("qty"), qunit=i.get("qunit"), skip=bool(i.get("skip"))) for i in draft["items"]])


def run_sync(user, dry_run=True, publish=True):
    url, h = ms.conn()
    pantry = rr._pantry(user)
    pantry_list, memory = list(pantry.values()), rr._memory(user)
    c = db.connect()
    rows = {r["mealie_slug"]: dict(r) for r in c.execute("select * from recipes where owner=? and mealie_slug is not null", (user,))}
    summaries = ms.list_all(url, h)
    tag_box = []

    def tag():
        if not tag_box:
            tag_box.append(ms.ensure_tag(url, h))
        return tag_box[0]

    def one(s):
        slug, name = s["slug"], s.get("name") or s["slug"]
        row, st = rows.get(slug), ms.stamp(s)
        changed = row is None or not st or row["mealie_updated"] != st
        did, d, draft = [], None, None

        def get_d():
            nonlocal d
            d = d or ms.detail(url, h, slug)
            return d

        if row is None:
            draft = recipes.parse_mealie(get_d(), pantry_list, memory)
            did.append("imported")
        elif changed:
            get_d()
            if recipes.ing_hash(d) != row["mealie_hash"]:
                old = rr._load(row["id"], user)["items"]
                draft = recipes.parse_mealie(d, pantry_list, memory)
                _merge(draft, old)
                did.append("rechecked after an edit in Mealie")
        if draft is not None:
            if autofill(draft):
                did.append("matched whole foods to general foods")
            name = draft["name"]
            if dry_run:
                total, problems = recipes.totals(draft["items"], pantry)
                rec = {"per_serving": recipes.per_serving(total, draft["servings"]), "problems": problems, "items": draft["items"], "name": name,
                       "servings": draft["servings"]}
            else:
                rid = row["id"] if row else db.new_id()
                rec = rr._save(rid, _recipe_in(draft, row), user, row is None)
                row = row or {"id": rid, "pushed_hash": None, "on_hash": None, "mealie_hash": None}
        else:
            rec = rr._load(row["id"], user)
        rid = None if (row is None) else row["id"]
        mealie_hash = recipes.ing_hash(d) if d else (row or {}).get("mealie_hash")
        problems = rec["problems"]
        has_numbers = any(v is not None for v in rec["per_serving"].values())
        if not rec["items"]:
            problems = [{"item": "recipe", "problem": "No ingredients."}]
        if problems or not has_numbers:
            state, note = "needs matching", f"{len(problems) or 1} line(s) need an ingredient or an amount in openPantry"
            res = {"slug": slug, "name": name, "state": state, "did": did, "note": note}
        else:
            payload = recipes.nutrition_payload(rec["per_serving"])
            ph, new_stamp = recipes.digest(payload), st
            need = ph != (row or {}).get("pushed_hash")
            if not need and changed and d is not None and not recipes.nutrition_matches(d.get("nutrition"), payload):
                need = True  # someone edited the numbers in Mealie, so put ours back
                did.append("numbers in Mealie were edited")
            if need:
                did.append("pushed numbers to Mealie" if not dry_run else "would push numbers to Mealie")
                if not dry_run:
                    new_stamp = ms.stamp(ms.push(url, h, slug, get_d(), payload, tag())) or st
            else:
                ph = (row or {}).get("pushed_hash")
            state, note = "synced", ""
            on_hash = (row or {}).get("on_hash")
            if publish and rid and not dry_run and recipes.fingerprint(rec) != on_hash:
                try:
                    out = rr.publish_recipe(rid, user, False)
                    if out["problems"]:
                        note = "OpenNutrition not updated: " + out["problems"][0]
                    else:
                        on_hash = recipes.fingerprint(rec)
                        did.append("published to OpenNutrition")
                except HTTPException as e:
                    note = "OpenNutrition not updated: " + str(e.detail)[:160]
            res = {"slug": slug, "name": name, "state": state, "did": did, "note": note}
        if not dry_run and rid:
            with db.connect() as cx:
                cx.execute("update recipes set mealie_id=coalesce(?, mealie_id), mealie_image=coalesce(?, mealie_image), mealie_slug=?, mealie_updated=?, mealie_hash=?, pushed_hash=?, on_hash=?, sync_state=?, sync_note=?, synced_at=? where id=?",
                           (s.get("id"), s.get("image"), slug, new_stamp if res["state"] == "synced" else st, mealie_hash, ph if res["state"] == "synced" else (row or {}).get("pushed_hash"),
                            on_hash if res["state"] == "synced" else (row or {}).get("on_hash"), res["state"], res["note"], db.now(), rid))
        return res

    results, seen = [], set()
    for s in summaries:
        seen.add(s["slug"])
        try:
            results.append(one(s))
        except HTTPException as e:
            results.append({"slug": s["slug"], "name": s.get("name"), "state": "error", "did": [], "note": str(e.detail)[:200]})
    for slug, row in rows.items():
        if slug not in seen:
            results.append({"slug": slug, "name": row["name"], "state": "missing in Mealie", "did": [], "note": "Kept here, not deleted."})
            if not dry_run:
                with db.connect() as cx:
                    cx.execute("update recipes set sync_state='missing in Mealie', synced_at=? where id=?", (db.now(), row["id"]))
    counts = {}
    for r in results:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return {"dry_run": dry_run, "counts": counts, "results": results}


def locked_sync(user, dry_run=True, publish=True):
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "A sync is already running.")
    try:
        out = run_sync(user, dry_run, publish)
        if not dry_run:
            settings.put("mealie_last_sync", json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "counts": out["counts"]}))
        return out
    finally:
        _lock.release()


class SyncIn(BaseModel):
    dry_run: bool = True
    publish: bool = True


@router.post("/sync")
def sync(body: SyncIn, user: str = Depends(auth.current_user)):
    return locked_sync(user, body.dry_run, body.publish)


@router.get("/sync/last")
def last(user: str = Depends(auth.current_user)):
    return json.loads(settings.get("mealie_last_sync") or "null")


@router.get("/image/{rid}")
def image(rid: str, user: str = Depends(auth.current_user)):
    """The recipe's Mealie photo, passed straight through so nothing is copied here."""
    row = db.connect().execute("select mealie_id from recipes where id=? and owner=?", (rid, user)).fetchone()
    if not row or not row["mealie_id"]:
        raise HTTPException(404, "No photo.")
    url, h = ms.conn()
    got = ms.media(url, h, row["mealie_id"])
    if not got:
        raise HTTPException(404, "No photo.")
    return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=86400"})
