import os

import pytest

DSN = os.environ.get("PANTRY_TEST_PG")
pytestmark = pytest.mark.skipif(not DSN, reason="set PANTRY_TEST_PG to a scratch Postgres to run these")

SCHEMA = """
drop table if exists recipe_ingredients, recipes, food_barcodes, foods, users cascade;
create table users(id uuid primary key default gen_random_uuid(), email text);
create table foods(id uuid primary key, source text not null, source_id text not null, name text not null, brand text,
  barcode text, basis_unit text not null default 'g', nutrients jsonb not null default '{}', servings jsonb not null default '[]',
  default_serving_id text, license text, attribution text, completeness real, status text not null default 'active',
  created_by uuid, search_text text, unique(source, source_id));
create table food_barcodes(barcode text not null, food_id uuid references foods(id) on delete cascade, primary key(barcode, food_id));
create table recipes(id uuid primary key, user_id uuid not null, name text not null, servings real not null, cooked_weight_g real, notes text, created_at timestamptz default now());
create table recipe_ingredients(id uuid primary key, recipe_id uuid references recipes(id) on delete cascade, position int not null, food_id uuid, amount real not null, unit text not null, snapshot jsonb not null);
insert into users(email) values ('m@example.com');
"""

ING = {"id": "abc", "name": "Soy Sauce", "brand": "Publix", "barcodes": ["0041415067080", "041415067080"],
       "serving_label": "1 tbsp", "serving_size": 15, "basis_unit": "ml",
       "nutrients": {"energy": 67, "protein": 13.3, "carbohydrate": 6.7, "sodium": 3833, "fat": None}}


@pytest.fixture()
def conn():
    from app import opennutrition as on
    c = on.connect(DSN)
    c.execute(SCHEMA); c.commit()
    yield c
    c.close()


def test_schema_ok_and_missing(conn):
    from app import opennutrition as on
    assert on.schema_problems(conn) == []
    conn.execute("alter table foods add column extra text not null"); conn.commit()
    assert any("extra" in p for p in on.schema_problems(conn))


def test_owner(conn):
    from app import opennutrition as on
    assert on.resolve_owner(conn, None)
    with pytest.raises(on.PublishError):
        on.resolve_owner(conn, "nobody@x.com")


def test_dry_run_changes_nothing_then_apply_idempotent(conn):
    from app import opennutrition as on
    owner = on.resolve_owner(conn, None)
    p = on.plan(conn, [ING], owner)
    assert p[0]["action"] == "create"
    assert conn.execute("select count(*) n from foods").fetchone()["n"] == 0
    assert on.apply(conn, p)["created"] == 1
    row = conn.execute("select * from foods").fetchone()
    assert row["nutrients"]["protein"] == 13.3 and "fat" not in row["nutrients"] and row["created_by"] == owner
    assert conn.execute("select count(*) n from food_barcodes").fetchone()["n"] == 2
    assert on.plan(conn, [ING], owner)[0]["action"] == "unchanged"
    changed = dict(ING, name="Soy Sauce Less Sodium")
    p = on.plan(conn, [changed], owner)
    assert p[0]["action"] == "update"
    assert on.apply(conn, p)["updated"] == 1
    assert conn.execute("select name from foods").fetchone()["name"] == "Soy Sauce Less Sodium"
    assert conn.execute("select count(*) n from food_barcodes").fetchone()["n"] == 2


def test_failure_rolls_back_everything(conn):
    from app import opennutrition as on
    owner = on.resolve_owner(conn, None)
    bad = dict(ING, id="zzz", name=None)
    p = on.plan(conn, [ING, bad], owner)
    with pytest.raises(Exception):
        on.apply(conn, p)
    conn.rollback()
    assert conn.execute("select count(*) n from foods").fetchone()["n"] == 0


def test_barcode_conflict_noted_backup_and_pull(conn, tmp_path):
    from app import opennutrition as on
    owner = on.resolve_owner(conn, None)
    conn.execute("insert into foods(id,source,source_id,name) values (gen_random_uuid(),'off','1','Other')")
    fid = conn.execute("select id from foods").fetchone()["id"]
    conn.execute("insert into food_barcodes values ('0041415067080', %s)", (fid,)); conn.commit()
    p = on.plan(conn, [ING], owner)
    assert any("Other" in n for n in p[0]["notes"])
    on.apply(conn, p)
    path = on.backup(conn, str(tmp_path))
    assert os.path.exists(path)
    assert on.pull(conn)[0]["source_id"] == "openpantry:abc"


def test_publish_endpoints(conn, tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "t.db"))
    from app import admin, auth, db, main, publish, settings
    for m in (db, settings, auth, admin, publish, main):
        importlib.reload(m)
    c = TestClient(main.app)
    c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"})
    assert c.post("/api/publish", json={}).status_code == 409
    c.put("/api/admin/settings", json={"values": {"opennutrition_dsn": DSN}})
    assert c.get("/api/publish/status").json()["ok"] is True
    body = {"name": "Soy", "serving_size": 15, "basis_unit": "ml", "entered_per": "serving", "verified": True,
            "values": {"energy": 10, "protein": 2, "carbohydrate": 1, "fat": 0}, "barcode": "0041415067080"}
    c.post("/api/ingredients", json=body)
    c.post("/api/ingredients", json=dict(body, name="Draft", barcode="", verified=False))
    d = c.post("/api/publish", json={"dry_run": True}).json()
    assert d["skipped_unverified"] == 1 and d["plan"][0]["action"] == "create"
    assert conn.execute("select count(*) n from foods").fetchone()["n"] == 0
    r = c.post("/api/publish", json={"dry_run": False}).json()
    assert r["result"]["created"] == 1 and os.path.exists(r["backup"])
    assert "backup" not in c.post("/api/publish", json={"dry_run": False}).json()
    assert len(c.get("/api/publish/pull").json()["foods"]) == 1


def test_recipe_publish_flow(conn, tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "t.db"))
    from app import admin, auth, db, main, publish, recipe_routes, settings
    for m in (db, settings, auth, admin, publish, recipe_routes, main):
        importlib.reload(m)
    c = TestClient(main.app)
    c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"})
    c.put("/api/admin/settings", json={"values": {"opennutrition_dsn": DSN}})
    conn.execute("insert into foods(id,source,source_id,name,nutrients,search_text) values (gen_random_uuid(),'usda','9','Onion, raw','{\"energy\":40}','onion, raw')")
    conn.commit()
    gf = c.get("/api/foods/search", params={"q": "onion"}).json()
    assert gf and gf[0]["name"] == "Onion, raw"
    ing = c.post("/api/ingredients", json={"name": "Gluten", "serving_size": 30, "basis_unit": "g", "entered_per": "serving", "verified": True,
                                           "values": {"energy": 111, "protein": 22}}).json()
    rec = {"name": "Seitan", "servings": 4, "cooked_weight_g": 500, "items": [
        {"text": "gluten", "ingredient_id": ing["id"], "amount": 200},
        {"text": "onion", "general": {"food_id": gf[0]["food_id"], "name": "Onion"}, "amount": 50}]}
    r = c.post("/api/recipes", json=rec)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["total"]["energy"] == 740 + 20 and saved["per_serving"]["energy"] == 190
    # ingredient not published yet: blocked, nothing written
    d = c.post(f"/api/recipes/{saved['id']}/publish", json={"dry_run": False}).json()
    assert d["problems"] and conn.execute("select count(*) n from recipes").fetchone()["n"] == 0
    assert c.post("/api/publish", json={"dry_run": False}).json()["result"]["created"] == 1
    d = c.post(f"/api/recipes/{saved['id']}/publish", json={"dry_run": True}).json()
    assert d["problems"] == [] and d["action"] == "create"
    d = c.post(f"/api/recipes/{saved['id']}/publish", json={"dry_run": False}).json()
    assert d["published_id"]
    assert conn.execute("select count(*) n from recipe_ingredients").fetchone()["n"] == 2
    d = c.post(f"/api/recipes/{saved['id']}/publish", json={"dry_run": False}).json()
    assert d["action"] == "update"
    assert conn.execute("select count(*) n from recipes").fetchone()["n"] == 1
    assert conn.execute("select count(*) n from recipe_ingredients").fetchone()["n"] == 2
