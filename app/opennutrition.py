"""Publish pantry ingredients into OpenNutrition's Postgres as 'Mine' foods.

Safe by design: schema check first, dry run by default, one transaction, a JSON backup of the
rows we may touch before the first real write, and only rows we created (source_id openpantry:<id>) are updated.
"""
import json
import os
import re
import uuid

SRC = "user"
PREFIX = "openpantry:"
WRITE_COLS = ["id", "source", "source_id", "name", "brand", "barcode", "basis_unit", "nutrients", "servings",
              "default_serving_id", "license", "attribution", "status", "created_by", "search_text"]
NEEDED = {"foods": WRITE_COLS, "food_barcodes": ["barcode", "food_id"], "users": ["id", "email"]}
NUT_KEYS = ["energy", "protein", "carbohydrate", "sugars", "fibre", "fat", "saturated_fat", "sodium"]


class PublishError(Exception):
    pass


def connect(dsn: str):
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=8)


def schema_problems(conn) -> list[str]:
    """Everything we rely on must exist, and we must not leave a required column unfilled."""
    cols = {}
    for r in conn.execute("select table_name, column_name, is_nullable, column_default from information_schema.columns "
                          "where table_schema='public'").fetchall():
        cols.setdefault(r["table_name"], {})[r["column_name"]] = r
    out = []
    for t, need in NEEDED.items():
        if t not in cols:
            out.append(f"Table {t} is missing."); continue
        for c in need:
            if c not in cols[t]:
                out.append(f"Column {t}.{c} is missing.")
        for c, r in cols[t].items():
            if c not in need and r["is_nullable"] == "NO" and r["column_default"] is None and t in ("foods", "food_barcodes"):
                out.append(f"Column {t}.{c} is required but openPantry does not fill it.")
    return out


def resolve_owner(conn, email: str | None):
    rows = conn.execute("select id, email from users").fetchall()
    if email:
        for r in rows:
            if (r["email"] or "").lower() == email.lower():
                return r["id"]
        raise PublishError(f"No OpenNutrition user has the email {email}.")
    if len(rows) == 1:
        return rows[0]["id"]
    raise PublishError("OpenNutrition has more than one user. Enter which email owns the published foods.")


def search_text(name, brand, barcodes):
    return re.sub(r"\s+", " ", " ".join(x for x in [name, brand, *barcodes] if x)).strip().lower()


def food_values(ing: dict, owner) -> dict:
    nutrients = {k: ing["nutrients"][k] for k in NUT_KEYS if ing["nutrients"].get(k) is not None}
    unit = ing.get("basis_unit") or "g"
    servings = []
    if ing.get("serving_size"):
        servings.append({"id": "s1", "unit": unit, "label": ing.get("serving_label") or f"{ing['serving_size']:g} {unit}",
                         "quantity": ing["serving_size"]})
    bars = ing.get("barcodes") or []
    return {"source": SRC, "source_id": PREFIX + ing["id"], "name": ing["name"], "brand": ing.get("brand") or None,
            "barcode": bars[0] if bars else None, "basis_unit": unit, "nutrients": nutrients, "servings": servings,
            "default_serving_id": "s1" if servings else None, "license": "user-contributed",
            "attribution": "Contributed on this openNutrition server", "status": "active", "created_by": owner,
            "search_text": search_text(ing["name"], ing.get("brand"), bars)}, bars


def plan(conn, ingredients: list[dict], owner) -> list[dict]:
    """What would happen, per ingredient, without changing anything."""
    out = []
    for ing in ingredients:
        vals, bars = food_values(ing, owner)
        row = conn.execute("select id, name, brand, barcode, nutrients, servings from foods where source=%s and source_id=%s",
                           (SRC, vals["source_id"])).fetchone()
        entry = {"ingredient_id": ing["id"], "name": ing["name"], "barcodes": bars, "notes": []}
        taken = conn.execute("select b.barcode, f.name, f.id from food_barcodes b join foods f on f.id=b.food_id "
                             "where b.barcode = any(%s)", (bars,)).fetchall() if bars else []
        mine = row["id"] if row else None
        others = [t for t in taken if t["id"] != mine]
        if others:
            entry["notes"].append("Barcode also on: " + ", ".join(sorted({f"{t['name']}" for t in others})) +
                                  ". Scans will match this one first only if the others are removed.")
        if not row:
            entry["action"] = "create"
        elif (row["name"], row["brand"], row["barcode"], row["nutrients"], row["servings"]) == \
                (vals["name"], vals["brand"], vals["barcode"], vals["nutrients"], vals["servings"]):
            entry["action"] = "unchanged"
        else:
            entry["action"] = "update"
        entry["_vals"], entry["_row"] = vals, row
        out.append(entry)
    return out


def public_plan(p):
    return [{k: v for k, v in e.items() if not k.startswith("_")} for e in p]


def apply(conn, p: list[dict]) -> dict:
    from psycopg.types.json import Jsonb
    done = {"created": 0, "updated": 0, "unchanged": 0}
    with conn.transaction():
        for e in p:
            if e["action"] == "unchanged":
                done["unchanged"] += 1; continue
            v = dict(e["_vals"])
            for k in ("nutrients", "servings"):
                v[k] = Jsonb(v[k])
            if e["action"] == "create":
                v["id"] = str(uuid.uuid4())
                cols = [c for c in WRITE_COLS if c in v]
                conn.execute(f"insert into foods ({','.join(cols)}) values ({','.join('%(' + c + ')s' for c in cols)})", v)
                fid = v["id"]; done["created"] += 1
            else:
                fid = e["_row"]["id"]; v["fid"] = fid
                sets = [c for c in WRITE_COLS if c not in ("id", "source", "source_id", "created_by")]
                conn.execute(f"update foods set {','.join(c + '=%(' + c + ')s' for c in sets)} where id=%(fid)s", v)
                done["updated"] += 1
            conn.execute("delete from food_barcodes where food_id=%s", (fid,))
            for b in e["barcodes"]:
                conn.execute("insert into food_barcodes (barcode, food_id) values (%s,%s) on conflict do nothing", (b, fid))
    conn.commit()  # the transaction above is only a savepoint when reads came first
    return done


def backup(conn, folder: str) -> str:
    """Copy of every row we could touch, written once before the first real write."""
    os.makedirs(folder, exist_ok=True)
    data = {"foods": conn.execute("select * from foods where source=%s", (SRC,)).fetchall()}
    ids = [r["id"] for r in data["foods"]]
    data["food_barcodes"] = conn.execute("select * from food_barcodes where food_id = any(%s)", (ids,)).fetchall() if ids else []
    path = os.path.join(folder, f"opennutrition-before-{__import__('time').strftime('%Y%m%d-%H%M%S')}.json")
    with open(path, "w") as f:
        json.dump(data, f, default=str, indent=1)
    return path


def pull(conn) -> list[dict]:
    """Our published foods as they are in OpenNutrition now, for export or restore after an upgrade."""
    return conn.execute("select source_id, name, brand, barcode, basis_unit, nutrients, servings from foods "
                        "where source=%s and source_id like %s order by lower(name)", (SRC, PREFIX + "%")).fetchall()


# ---- recipes ----
RECIPE_NEEDED = {"recipes": ["id", "user_id", "name", "servings", "cooked_weight_g", "notes"],
                 "recipe_ingredients": ["id", "recipe_id", "position", "food_id", "amount", "unit", "snapshot"]}


def recipe_schema_problems(conn) -> list[str]:
    have = {}
    for r in conn.execute("select table_name, column_name, is_nullable, column_default from information_schema.columns "
                          "where table_schema='public'").fetchall():
        have.setdefault(r["table_name"], {})[r["column_name"]] = r
    out = []
    for t, need in RECIPE_NEEDED.items():
        if t not in have:
            out.append(f"Table {t} is missing."); continue
        for c in need:
            if c not in have[t]:
                out.append(f"Column {t}.{c} is missing.")
        for c, r in have[t].items():
            if c not in need and r["is_nullable"] == "NO" and r["column_default"] is None:
                out.append(f"Column {t}.{c} is required but openPantry does not fill it.")
    return out


def search_foods(conn, q: str, limit: int = 15) -> list[dict]:
    q = " ".join(q.lower().split())
    if len(q) < 2:
        return []
    return conn.execute("select id, name, brand, source, basis_unit, nutrients, servings from foods where status='active' and "
                        "search_text ilike %s order by (source='user') desc, (source='usda') desc, length(name) limit %s",
                        ("%" + q + "%", limit)).fetchall()


def _snapshot(f):
    return {"name": f["name"], "brand": f["brand"], "foodId": str(f["id"]), "source": f["source"], "basisUnit": f["basis_unit"],
            "nutrients": f["nutrients"], "servings": f["servings"], "sourceId": f["source_id"],
            "license": f["license"], "attribution": f["attribution"], "capturedFrom": "openpantry"}


def plan_recipe(conn, recipe: dict, items: list[dict], pantry_by_id: dict) -> dict:
    """Resolve every item to an OpenNutrition food. Unpublished pantry ingredients are reported, not guessed."""
    rows, problems = [], []
    for it in items:
        if it.get("skip"):
            continue
        food = None
        if it.get("ingredient_id"):
            ing = pantry_by_id.get(it["ingredient_id"])
            food = conn.execute("select * from foods where source=%s and source_id=%s", (SRC, PREFIX + it["ingredient_id"])).fetchone()
            if not food:
                problems.append(f"{ing['name'] if ing else it.get('text')} is not published yet. Publish ingredients first.")
        elif (it.get("general") or {}).get("food_id"):
            food = conn.execute("select * from foods where id=%s", (it["general"]["food_id"],)).fetchone()
            if not food:
                problems.append(f"{it.get('text')}: that general food no longer exists in OpenNutrition.")
        else:
            problems.append(f"{it.get('text')}: no ingredient chosen.")
        if food and it.get("amount") is None:
            problems.append(f"{it.get('text')}: needs an amount.")
        elif food:
            rows.append((it, food))
    existing = conn.execute("select id from recipes where id::text = %s", (recipe.get("on_id") or "",)).fetchone() if recipe.get("on_id") else None
    return {"name": recipe["name"], "problems": problems, "rows": rows, "action": "update" if existing else "create",
            "existing_id": existing["id"] if existing else None}


def apply_recipe(conn, recipe: dict, p: dict, owner) -> str:
    from psycopg.types.json import Jsonb
    rid = str(p["existing_id"] or uuid.uuid4())
    with conn.transaction():
        if p["existing_id"]:
            conn.execute("update recipes set name=%s, servings=%s, cooked_weight_g=%s, notes=%s where id=%s",
                         (recipe["name"], recipe["servings"], recipe.get("cooked_weight_g"), recipe.get("notes"), rid))
            conn.execute("delete from recipe_ingredients where recipe_id=%s", (rid,))
        else:
            conn.execute("insert into recipes (id, user_id, name, servings, cooked_weight_g, notes) values (%s,%s,%s,%s,%s,%s)",
                         (rid, owner, recipe["name"], recipe["servings"], recipe.get("cooked_weight_g"), recipe.get("notes")))
        for n, (it, food) in enumerate(p["rows"]):
            conn.execute("insert into recipe_ingredients (id, recipe_id, position, food_id, amount, unit, snapshot) values (%s,%s,%s,%s,%s,%s,%s)",
                         (str(uuid.uuid4()), rid, n, food["id"], it["amount"], food["basis_unit"], Jsonb(_snapshot(food))))
    conn.commit()
    return rid
