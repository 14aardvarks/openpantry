import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "t.db"))
    from app import db, main
    importlib.reload(db)
    importlib.reload(main)
    return TestClient(main.app)


SOY = {
    "name": "Less Sodium Soy Sauce", "brand": "Publix", "barcode": "0041415067080",
    "serving_label": "1 tbsp (15 mL)", "serving_size": 15, "basis_unit": "ml", "entered_per": "serving",
    "values": {"energy": 10, "protein": 2, "carbohydrate": 1, "sugars": 0, "fat": 0, "sodium": 575},
    "verified": True,
}


def test_preview_converts_and_warns(client):
    r = client.post("/api/preview", json={"serving_size": 15, "entered_per": "serving", "values": SOY["values"]})
    assert r.status_code == 200
    assert r.json()["per100"]["protein"] == pytest.approx(13.3333, abs=1e-3)


def test_preview_needs_serving_for_label_values(client):
    r = client.post("/api/preview", json={"entered_per": "serving", "values": {"energy": 10}})
    assert r.status_code == 422


def test_create_list_get_barcode_update_delete_export(client):
    r = client.post("/api/ingredients", json=SOY)
    assert r.status_code == 201
    ing = r.json()
    assert ing["status"] == "verified"
    assert ing["barcodes"] == ["0041415067080", "041415067080"]

    assert [x["name"] for x in client.get("/api/ingredients?q=soy").json()] == ["Less Sodium Soy Sauce"]
    assert client.get("/api/ingredients?q=nothing").json() == []

    # a scanner may report either form
    assert client.get("/api/barcode/041415067080").json()["id"] == ing["id"]
    assert client.get("/api/barcode/0041415067080").json()["id"] == ing["id"]
    assert client.get("/api/barcode/9999999999999").status_code == 404

    upd = {**SOY, "entered_per": "100", "values": {"energy": 60, "protein": 12, "carbohydrate": 6, "fat": 0},
           "verified": False}
    r = client.put(f"/api/ingredients/{ing['id']}", json=upd)
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert r.json()["nutrients"]["protein"] == 12

    exp = client.get("/api/export").json()
    assert exp["version"] == 1 and len(exp["ingredients"]) == 1

    assert client.delete(f"/api/ingredients/{ing['id']}").status_code == 204
    assert client.get(f"/api/ingredients/{ing['id']}").status_code == 404


def test_saved_bad_data_still_returns_warnings(client):
    bad = {**SOY, "entered_per": "100", "values": {"energy": 355.7, "protein": 44.4667, "carbohydrate": 44.4667,
                                                   "sugars": 44.4667, "fat": 0}}
    r = client.post("/api/ingredients", json=bad)
    assert any(w["code"] == "identical_macros" for w in r.json()["warnings"])


def test_name_required(client):
    assert client.post("/api/ingredients", json={**SOY, "name": ""}).status_code == 422
