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
        self.recipes[slug] = {"slug": slug, "name": name, "recipeServings": servings, "recipeIngredient": lines, "nutrition": {"calories": "999"},
                              "tags": [], "settings": {"showNutrition": False}, "updatedAt": f"t{self.n}"}

    def edit(self, slug, **kw):
        self.n += 1
        self.recipes[slug].update(kw, updatedAt=f"t{self.n}")

    def request(self, method, url, headers=None, timeout=None, params=None, json=None):
        path = url.split("/api/")[1]
        out = None
        if method == "GET" and path == "recipes":
            out = {"page": 1, "total_pages": 1, "items": [{k: r[k] for k in ("slug", "name", "updatedAt")} for r in self.recipes.values()]}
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
    assert body["nutrition"]["cholesterolContent"] is None  # stale scraped values are cleared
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
