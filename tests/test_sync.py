import importlib

import pytest
from fastapi.testclient import TestClient

GLUTEN = {"name": "Vital Wheat Gluten", "serving_size": 100, "basis_unit": "g", "entered_per": "100", "verified": True,
          "values": {"energy": 400, "protein": 80, "carbohydrate": 16, "fat": 2}}


def line(qty, unit, food):
    return {"quantity": qty, "unit": {"name": unit} if unit else None, "food": {"name": food}, "display": f"{qty} {unit} {food}"}


class FakeMealie:
    """Just enough of Mealie's API: list, read, patch, tags. Every change bumps the recipe's update stamp."""
    def __init__(self):
        self.recipes, self.n, self.patches, self.tags = {}, 0, [], []

    def add(self, slug, name, servings, lines):
        self.n += 1
        self.recipes[slug] = {"id": f"id-{slug}", "image": "v1", "slug": slug, "name": name, "recipeServings": servings, "recipeIngredient": lines, "nutrition": {"calories": "999"},
                              "tags": [], "settings": {"showNutrition": False}, "updatedAt": f"t{self.n}"}

    def edit(self, slug, **kw):
        self.n += 1
        self.recipes[slug].update(kw, updatedAt=f"t{self.n}")

    def request(self, method, url, headers=None, timeout=None, params=None, json=None):
        path = url.split("/api/")[1]
        out = None
        if path.startswith("media/recipes/"):
            class P:
                status_code = 200 if "id-photo" in path else 404
                content = b"IMGDATA" if "id-photo" in path else b""
                headers = {"content-type": "image/webp"}
            return P()
        if method == "GET" and path == "recipes":
            out = {"page": 1, "total_pages": 1, "items": [{k: r[k] for k in ("id", "image", "slug", "name", "updatedAt", "userId") if k in r} for r in self.recipes.values()]}
        elif method == "GET" and path == "users/self":
            out = {"id": "me"}
        elif method == "GET" and path.startswith("recipes/"):
            out = self.recipes[path.split("/")[1]]
        elif method == "GET" and path == "organizers/tags":
            out = {"items": self.tags}
        elif method == "POST" and path == "organizers/tags":
            t = {"id": "tag1", "name": json["name"], "slug": json["name"]}
            self.tags.append(t)
            out = t
        elif method == "PATCH" and path.startswith("recipes/"):
            slug = path.split("/")[1]
            self.patches.append((slug, json))
            self.edit(slug, **json)
            out = self.recipes[slug]
        assert out is not None, (method, path)

        class R:
            content = b"x"
            def raise_for_status(self): pass
            def json(self): return out
        return R()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "t.db"))
    from app import db, main, mealie_sync, recipe_routes, settings, sync_routes
    for m in (db, settings, mealie_sync, recipe_routes, sync_routes, main):
        importlib.reload(m)
    fake = FakeMealie()
    monkeypatch.setattr(mealie_sync.httpx, "request", fake.request)
    c = TestClient(main.app)
    assert c.post("/api/auth/setup", json={"username": "admin", "password": "correct horse battery"}).status_code in (200, 201)
    settings.put("mealie_url", "http://mealie.test")
    settings.put("mealie_token", "tok", secret=True)
    assert c.post("/api/ingredients", json=GLUTEN).status_code == 201
    return c, fake


def sync(c, dry=False):
    r = c.post("/api/mealie/sync", json={"dry_run": dry, "publish": True})
    assert r.status_code == 200, r.text
    return r.json()


def by_slug(out):
    return {r["slug"]: r for r in out["results"]}


def test_unmatched_recipe_is_left_alone(env):
    c, m = env
    m.add("mystery", "Mystery", 2, [line(1, "cup", "dragon fruit")])
    out = sync(c)
    assert by_slug(out)["mystery"]["state"] == "needs matching"
    assert m.patches == []
    assert m.recipes["mystery"]["nutrition"] == {"calories": "999"}


def test_matched_recipe_is_pushed_once_and_does_not_loop(env):
    c, m = env
    m.add("seitan", "Seitan", 4, [line(200, "g", "vital wheat gluten")])
    out = sync(c)
    assert by_slug(out)["seitan"]["state"] == "synced"
    assert len(m.patches) == 1
    slug, body = m.patches[0]
    assert body["nutrition"]["calories"] == "200" and body["nutrition"]["proteinContent"] == "40"
    assert body["nutrition"]["carbohydrateContent"] == "8" and body["nutrition"]["fatContent"] == "1"
    assert body["nutrition"]["unsaturatedFatContent"] is None  # stale scraped values are cleared
    assert body["settings"]["showNutrition"] is True
    assert [t["name"] for t in body["tags"]] == ["openpantry"]
    again = sync(c)
    assert len(m.patches) == 1  # our own write must not trigger another round
    assert by_slug(again)["seitan"]["did"] == []


def test_edit_in_mealie_triggers_recheck(env):
    c, m = env
    m.add("seitan", "Seitan", 4, [line(200, "g", "vital wheat gluten")])
    sync(c)
    m.edit("seitan", recipeIngredient=[line(400, "g", "vital wheat gluten")])
    out = sync(c)
    assert any("rechecked" in d for d in by_slug(out)["seitan"]["did"])
    assert m.patches[-1][1]["nutrition"]["proteinContent"] == "80"


def test_hand_edited_numbers_in_mealie_are_put_back(env):
    c, m = env
    m.add("seitan", "Seitan", 4, [line(200, "g", "vital wheat gluten")])
    sync(c)
    m.edit("seitan", nutrition={**m.recipes["seitan"]["nutrition"], "proteinContent": "5"})
    out = sync(c)
    assert "numbers in Mealie were edited" in by_slug(out)["seitan"]["did"]
    assert m.recipes["seitan"]["nutrition"]["proteinContent"] == "40"


def test_dry_run_writes_nothing(env):
    c, m = env
    m.add("seitan", "Seitan", 4, [line(200, "g", "vital wheat gluten")])
    out = sync(c, dry=True)
    assert "would push numbers to Mealie" in by_slug(out)["seitan"]["did"]
    assert m.patches == [] and c.get("/api/recipes").json() == []


def test_match_you_make_once_is_remembered(env):
    c, m = env
    m.add("a", "Gluten Dough", 2, [line(100, "g", "seitan flour")])  # name does not match the pantry item
    assert by_slug(sync(c))["a"]["state"] == "needs matching"
    rec = c.get("/api/recipes").json()[0]
    ing = c.get("/api/ingredients").json()[0]
    it = rec["items"][0]
    body = {"name": rec["name"], "servings": rec["servings"], "mealie_slug": "a",
            "items": [{"text": it["text"], "key": it["key"], "ingredient_id": ing["id"], "amount": 100, "unit": "g"}]}
    assert c.put(f"/api/recipes/{rec['id']}", json=body).status_code == 200
    m.add("b", "Other", 1, [line(50, "g", "seitan flour")])
    out = by_slug(sync(c))
    assert out["b"]["state"] == "synced"  # matched itself from the remembered choice
    assert out["a"]["state"] == "synced"


def _save_recipe(c, amount=100):
    ing = c.get("/api/ingredients").json()[0]
    body = {"name": "Dough", "servings": 2, "items": [{"text": "gluten", "ingredient_id": ing["id"], "amount": amount, "unit": "g"}]}
    r = c.post("/api/recipes", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_saving_publishes_to_opennutrition(env, monkeypatch):
    from app import recipe_routes, settings
    c, m = env
    calls = []
    monkeypatch.setattr(recipe_routes, "publish_recipe", lambda rid, user, dry: calls.append(rid) or {"problems": [], "action": "create"})
    assert _save_recipe(c)["publish"]["status"] == "skipped"  # not connected yet
    settings.put("opennutrition_dsn", "postgresql://x", secret=True)
    out = _save_recipe(c)
    assert out["publish"] == {"status": "published", "action": "create"} and calls == [out["id"]]
    put = c.put(f"/api/recipes/{out['id']}", json={"name": "Dough", "servings": 2, "items": [{"text": "x", "ingredient_id": None, "amount": 5}]})
    assert put.json()["publish"]["status"] == "waiting"  # an unmatched line holds it back
    assert len(calls) == 1


def test_publish_failure_does_not_lose_the_save(env, monkeypatch):
    from fastapi import HTTPException
    from app import recipe_routes, settings
    c, m = env
    settings.put("opennutrition_dsn", "postgresql://x", secret=True)
    def boom(*a): raise HTTPException(502, "Could not reach the OpenNutrition database")
    monkeypatch.setattr(recipe_routes, "publish_recipe", boom)
    out = _save_recipe(c)
    assert out["publish"]["status"] == "failed" and c.get("/api/recipes").json()[0]["name"] == "Dough"


def test_skipped_line_is_ignored_and_remembered(env):
    c, m = env
    m.add("a", "Dough", 2, [line(100, "g", "vital wheat gluten"), line(1, "tsp", "smoked paprika"), line(1, "cup", "mystery sauce")])
    assert by_slug(sync(c))["a"]["state"] == "needs matching"  # the sauce has no ingredient yet
    rec = c.get("/api/recipes").json()[0]
    assert {i["text"]: i["skip"] for i in rec["items"]}["1 tsp smoked paprika"] is True  # seasonings start skipped
    items = [{"text": i["text"], "key": i["key"], "ingredient_id": i["ingredient_id"], "amount": i["amount"], "unit": i["unit"],
              "skip": "paprika" in i["text"] or "sauce" in i["text"]} for i in rec["items"]]
    saved = c.put(f"/api/recipes/{rec['id']}", json={"name": "Dough", "servings": 2, "mealie_slug": "a", "items": items})
    assert saved.status_code == 200 and saved.json()["problems"] == []
    assert by_slug(sync(c))["a"]["state"] == "synced"
    assert m.recipes["a"]["nutrition"]["proteinContent"] == "40"  # skipped lines add nothing and block nothing
    m.add("b", "Rub", 1, [line(50, "g", "vital wheat gluten"), line(2, "tsp", "mystery sauce")])
    assert by_slug(sync(c))["b"]["state"] == "synced"  # skipped once, skipped everywhere
    # un-skipping it brings the line back as a problem and forgets the memory
    rec = [r for r in c.get("/api/recipes").json() if r["name"] == "Rub"][0]
    items = [{"text": i["text"], "key": i["key"], "ingredient_id": i["ingredient_id"], "amount": i["amount"], "unit": i["unit"], "skip": False} for i in rec["items"]]
    back = c.put(f"/api/recipes/{rec['id']}", json={"name": "Rub", "servings": 1, "items": items}).json()
    assert len(back["problems"]) == 1


def test_skipped_lines_are_not_published(env):
    from app import opennutrition as on
    class Conn:
        def execute(self, *a, **k):
            class R:
                def fetchone(s): return {"id": "f1", "basis_unit": "g"}
            return R()
    p = on.plan_recipe(Conn(), {"name": "x", "on_id": None}, [{"text": "salt", "skip": True}, {"text": "g", "general": {"food_id": "f1"}, "amount": 5}], {})
    assert len(p["rows"]) == 1 and p["problems"] == []


def test_photo_is_passed_through_from_mealie(env):
    c, m = env
    m.add("photo", "Pretty", 2, [line(100, "g", "vital wheat gluten")])
    m.add("nophoto", "Plain", 2, [line(100, "g", "vital wheat gluten")])
    sync(c)
    recs = {r["name"]: r for r in c.get("/api/recipes").json()}
    assert recs["Pretty"]["mealie_id"] == "id-photo" and recs["Pretty"]["mealie_image"] == "v1"
    ok = c.get(f"/api/mealie/image/{recs['Pretty']['id']}")
    assert ok.status_code == 200 and ok.content == b"IMGDATA" and ok.headers["content-type"] == "image/webp"
    assert c.get(f"/api/mealie/image/{recs['Plain']['id']}").status_code == 404  # Mealie has no photo, the page shows a placeholder
    assert c.get("/api/mealie/image/nope").status_code == 404


def test_seasonings_start_skipped_but_matched_lines_do_not():
    from app import recipes
    pantry = [{"id": "p1", "name": "Salt", "brand": None, "basis_unit": "g", "nutrients": {}}]
    r = {"name": "x", "recipeServings": 2, "recipeIngredient": [
        {"display": "1 tsp ground cumin", "quantity": 1, "unit": {"name": "tsp"}, "food": {"name": "cumin"}},
        {"display": "1 tsp garlic powder"},
        {"display": "1 red bell pepper"},
        {"display": "1 cup lentils"},
        {"display": "1 tsp salt", "quantity": 1, "unit": {"name": "tsp"}, "food": {"name": "salt"}}]}
    items = recipes.parse_mealie(r, pantry)["items"]
    assert [i["skip"] for i in items] == [True, True, False, False, False]


def test_whole_foods_match_general_foods_on_import(env, monkeypatch):
    from app import sync_routes, settings
    class Cur:
        def __init__(s, row): s.row = row
        def fetchone(s): return s.row
    class OC:
        def execute(s, sql, args):
            q = args[0].strip("%")
            if q == "sweet potato":
                return Cur({"id": "f1", "name": "Sweet potato, raw", "basis_unit": "g", "nutrients": {"energy": 86, "protein": 1.6},
                            "servings": [{"unit": "g", "label": "1 medium", "quantity": 130}]})
            return Cur(None)
        def close(s): pass
    monkeypatch.setattr(sync_routes, "_general_conn", lambda: OC())
    c, m = env
    m.add("w", "Wedges", 2, [{"quantity": 3, "unit": None, "food": {"name": "sweet potatoes"}, "note": "medium", "display": "3 sweet potatoes medium"},
                             line(1, "tsp", "salt")])
    out = by_slug(sync(c))["w"]
    rec = c.get("/api/recipes").json()[0]
    sp = [i for i in rec["items"] if "sweet" in i["text"]][0]
    assert sp["general"]["name"] == "Sweet potato, raw" and sp["general"]["estimate"] and sp["amount"] == 390
    assert out["state"] == "synced" and rec["problems"] == []
    # switched off in settings, a new import leaves the line alone
    settings.put("mealie_autofill_foods", "0")
    m.add("x", "Wedges 2", 2, [{"quantity": 3, "unit": None, "food": {"name": "sweet potatoes"}, "display": "3 sweet potatoes"}])
    assert by_slug(sync(c))["x"]["state"] == "needs matching"


def test_units_are_editable_and_converted(env):
    from app import recipes
    c, m = env
    ing = c.get("/api/ingredients").json()[0]
    base = {"name": "U", "servings": 1}
    def put(qty, qunit):
        r = c.post("/api/recipes", json={**base, "items": [{"text": "x", "ingredient_id": ing["id"], "qty": qty, "qunit": qunit}]}).json()
        return r["items"][0]
    it = put(2, "oz")
    assert abs(it["amount"] - 56.699) < 0.01 and it["entered_unit"] == "oz" and it["entered_qty"] == 2
    assert put(5, "g")["amount"] == 5
    assert put(1, "tbsp")["amount"] is None  # weight food, no serving size for a tablespoon
    assert recipes.convert(2, "tbsp", "g", 15, "1 tbsp (15 mL)") == 30
    assert recipes.convert(3, "each", "g", None, None, [{"unit": "g", "label": "1 medium", "quantity": 130}]) == 390
    assert recipes.normalize_unit("Tablespoons") == "tbsp" and recipes.normalize_unit("clove") is None


def test_only_my_recipes_are_pulled(env):
    from app import settings
    c, m = env
    m.add("mine", "Mine", 1, [line(10, "g", "vital wheat gluten")])
    m.add("theirs", "Theirs", 1, [line(10, "g", "vital wheat gluten")])
    m.recipes["mine"]["userId"] = "me"; m.recipes["theirs"]["userId"] = "other"
    out = by_slug(sync(c))
    assert "mine" in out and "theirs" not in out
    settings.put("mealie_only_mine", "0")
    assert "theirs" in by_slug(sync(c))
