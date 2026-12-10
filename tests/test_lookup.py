import httpx
import pytest

from app import lookup as lk

OFF_OK = {"status": 1, "product": {
    "product_name": "Nutella", "brands": "Ferrero,Other", "serving_size": "15 g", "serving_quantity": "15",
    "nutriments": {"energy-kcal_100g": 539, "proteins_100g": 6.3, "carbohydrates_100g": 57.5, "sugars_100g": 56.3,
                   "fat_100g": 30.9, "saturated-fat_100g": 10.6, "sodium_100g": 0.042, "fiber_100g": 0}}}
OFF_NO_NUTRIMENTS = {"status": 1, "product": {"product_name": "Mystery", "nutriments": {}}}
USDA_OK = {"foods": [{
    "fdcId": 123, "description": "SOY SAUCE", "brandName": "Publix", "gtinUpc": "041415067080",
    "servingSize": 15, "servingSizeUnit": "ml", "householdServingFullText": "1 tbsp",
    "foodNutrients": [{"nutrientNumber": "208", "value": 60}, {"nutrientNumber": "203", "value": 13.3},
                      {"nutrientNumber": "205", "value": 6.7}, {"nutrientNumber": "307", "value": 3833}]}]}


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_valid_gtin():
    assert lk.valid_gtin("3017620422003")
    assert lk.valid_gtin("0000000000017")
    assert lk.valid_gtin("041415067080")  # the Publix soy sauce UPC
    assert lk.valid_gtin("012000001536")  # a real UPC-A
    assert not lk.valid_gtin("3017620422004")
    assert not lk.valid_gtin("12345")
    assert not lk.valid_gtin("abc")


def test_parse_amount():
    assert lk.parse_amount("15 ml") == (15.0, "ml")
    assert lk.parse_amount("2 tbsp (30g)") == (30.0, "g")
    assert lk.parse_amount("8 fl oz (240 ml)") == (240.0, "ml")
    assert lk.parse_amount("1 cup (240ml)") == (240.0, "ml")
    assert lk.parse_amount("3/4 cup (30 g)") == (30.0, "g")
    assert lk.parse_amount("1.5 l") == (1500.0, "ml")
    assert lk.parse_amount("no numbers") == (None, None)
    assert lk.parse_amount(None) == (None, None)


def test_parse_off_found_and_sodium_to_mg():
    c = lk.parse_off(OFF_OK, "3017620422003")
    assert c["name"] == "Nutella" and c["brand"] == "Ferrero"
    assert c["values"]["sodium"] == 42.0 and c["values"]["energy"] == 539
    assert c["serving_size"] == 15.0 and c["basis_unit"] == "g" and c["entered_per"] == "100"


def test_parse_off_missing_nutriments_and_not_found():
    c = lk.parse_off(OFF_NO_NUTRIMENTS, "1")
    assert c["name"] == "Mystery" and c["values"] == {}
    assert lk.parse_off({"status": 0}, "1") is None


def test_parse_usda_matches_variants():
    c = lk.parse_usda(USDA_OK, ["0041415067080", "041415067080"])
    assert c["name"] == "Soy Sauce" and c["basis_unit"] == "ml" and c["values"]["sodium"] == 3833
    assert lk.parse_usda(USDA_OK, ["9999999999999"]) is None


def test_lookup_off_hit():
    def h(req):
        return httpx.Response(200, json=OFF_OK)
    cand, errs = lk.lookup("3017620422003", ["3017620422003"], client(h))
    assert cand["source"] == "openfoodfacts" and errs == []


def test_lookup_falls_back_to_usda_when_off_has_nothing():
    def h(req):
        if "openfoodfacts" in req.url.host:
            return httpx.Response(200, json={"status": 0})
        return httpx.Response(200, json=USDA_OK)
    cand, errs = lk.lookup("0041415067080", ["0041415067080", "041415067080"], client(h))
    assert cand["source"] == "usda"


def test_lookup_network_error_falls_through_and_reports():
    def h(req):
        raise httpx.ConnectError("down")
    cand, errs = lk.lookup("3017620422003", ["3017620422003"], client(h))
    assert cand is None and len(errs) == 2


def test_lookup_not_found_anywhere():
    def h(req):
        if "openfoodfacts" in req.url.host:
            return httpx.Response(404)
        return httpx.Response(200, json={"foods": []})
    cand, errs = lk.lookup("3017620422003", ["3017620422003"], client(h))
    assert cand is None and errs == []


def test_off_micronutrients_are_converted_to_label_units():
    from app import lookup
    p = {"product_name": "X", "nutriments": {"energy-kcal_100g": 300, "calcium_100g": 0.176, "iron_100g": 0.0125, "vitamin-d_100g": 0.0000015}}
    v = lookup.parse_off({"status": 1, "product": p}, "123")["values"]
    assert abs(v["calcium"] - 176) < 0.01 and abs(v["iron"] - 12.5) < 0.01 and abs(v["vitamin_d"] - 1.5) < 0.01
