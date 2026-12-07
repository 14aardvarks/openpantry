import importlib

from fastapi.testclient import TestClient


def make(tmp, monkeypatch, name):
    monkeypatch.setenv("PANTRY_DB", str(tmp / name))
    from app import admin, auth, backup_routes, db, main, publish, recipe_routes, settings
    for m in (db, settings, auth, admin, publish, recipe_routes, backup_routes, main):
        importlib.reload(m)
    c = TestClient(main.app)
    c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"})
    return c


def test_export_then_restore_into_fresh_pantry(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch, "a.db")
    ing = a.post("/api/ingredients", json={"name": "Gluten", "serving_size": 30, "basis_unit": "g", "entered_per": "serving",
                                           "verified": True, "values": {"energy": 111, "protein": 22}, "barcode": "0041415067080"}).json()
    a.post("/api/recipes", json={"name": "Seitan", "servings": 4, "items": [{"text": "gluten", "ingredient_id": ing["id"], "amount": 200}]})
    dump = a.get("/api/export").json()
    assert dump["version"] == 2 and len(dump["recipes"][0]["items"]) == 1

    b = make(tmp_path, monkeypatch, "b.db")
    r = b.post("/api/import", json=dump).json()
    assert r == {"ingredients_added": 1, "recipes_added": 1}
    rec = b.get("/api/recipes").json()[0]
    assert rec["total"]["protein"] == 146.667 or round(rec["total"]["protein"], 1) == 146.7
    assert b.post("/api/import", json=dump).json() == {"ingredients_added": 0, "recipes_added": 0}
    assert b.post("/api/import", json={"x": 1}).status_code == 422
