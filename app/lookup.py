"""Barcode lookup: Open Food Facts first, then USDA. Parsing is separate from I/O so it can be tested offline."""
import os
import re

import httpx

OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
OFF_FIELDS = "code,product_name,brands,quantity,serving_size,serving_quantity,nutriments"
USDA_URL = "https://api.nal.usda.gov/fdc/v1/foods/search"
UA = os.environ.get("PANTRY_USER_AGENT", "openPantry/0.1 (self-hosted)")
TIMEOUT = 8.0

# USDA nutrient numbers, per 100 g for branded foods
USDA_MAP = {"208": "energy", "203": "protein", "205": "carbohydrate", "269": "sugars",
            "291": "fibre", "204": "fat", "606": "saturated_fat", "307": "sodium",
            "605": "trans_fat", "601": "cholesterol", "539": "added_sugars", "306": "potassium", "301": "calcium", "303": "iron",
            "304": "magnesium", "309": "zinc", "305": "phosphorus", "320": "vitamin_a", "401": "vitamin_c", "328": "vitamin_d",
            "415": "vitamin_b6", "418": "vitamin_b12", "404": "thiamin", "405": "riboflavin", "406": "niacin", "417": "folate",
            "410": "pantothenic_acid"}
# Open Food Facts keeps vitamins and minerals in grams per 100 g. Factor to the label unit (mg or mcg).
OFF_MICRO = {"trans-fat": ("trans_fat", 1), "cholesterol": ("cholesterol", 1000), "added-sugars": ("added_sugars", 1),
             "potassium": ("potassium", 1000), "calcium": ("calcium", 1000), "iron": ("iron", 1000), "magnesium": ("magnesium", 1000),
             "zinc": ("zinc", 1000), "phosphorus": ("phosphorus", 1000), "vitamin-a": ("vitamin_a", 1e6), "vitamin-c": ("vitamin_c", 1000),
             "vitamin-d": ("vitamin_d", 1e6), "vitamin-b6": ("vitamin_b6", 1000), "vitamin-b12": ("vitamin_b12", 1e6),
             "vitamin-b1": ("thiamin", 1000), "vitamin-b2": ("riboflavin", 1000), "vitamin-pp": ("niacin", 1000),
             "vitamin-b9": ("folate", 1e6), "pantothenic-acid": ("pantothenic_acid", 1000)}


class LookupError_(Exception):
    pass


def valid_gtin(code: str) -> bool:
    """EAN-8, UPC-A (12), EAN-13 or GTIN-14 check digit."""
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    body, check = code[:-1], int(code[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def parse_amount(text: str | None):
    """'15 ml', '2 tbsp (30g)', '8 fl oz (240 ml)', '28g' -> (size, unit) using the g or ml part when present."""
    if not text:
        return None, None
    t = text.lower().replace(",", ".")
    m = re.findall(r"(\d+(?:\.\d+)?)\s*(g|ml|l|kg|oz|fl oz)\b", t)
    if not m:
        return None, None
    prefer = [x for x in m if x[1] in ("g", "ml", "l", "kg")] or m
    val, unit = float(prefer[-1][0]), prefer[-1][1]
    if unit == "l":
        return val * 1000, "ml"
    if unit == "kg":
        return val * 1000, "g"
    if unit == "oz":
        return round(val * 28.3495, 2), "g"
    if unit == "fl oz":
        return round(val * 29.5735, 2), "ml"
    return val, unit


def parse_off(data: dict, code: str):
    if data.get("status") != 1 or not data.get("product"):
        return None
    p = data["product"]
    n = p.get("nutriments") or {}

    def num(*keys):
        for k in keys:
            v = n.get(k)
            if v not in (None, ""):
                try:
                    return float(v)
                except (TypeError, ValueError):
                    pass
        return None

    kcal = num("energy-kcal_100g")
    if kcal is None:
        kj = num("energy_100g")
        kcal = round(kj / 4.184, 1) if kj is not None else None
    sodium_g = num("sodium_100g")
    values = {
        "energy": kcal, "protein": num("proteins_100g"), "carbohydrate": num("carbohydrates_100g"),
        "sugars": num("sugars_100g"), "fibre": num("fiber_100g"), "fat": num("fat_100g"),
        "saturated_fat": num("saturated-fat_100g"),
        "sodium": None if sodium_g is None else round(sodium_g * 1000, 1),
    }
    for off_key, (key, factor) in OFF_MICRO.items():
        v = num(f"{off_key}_100g")
        if v is not None:
            values[key] = round(v * factor, 4)
    size, unit = parse_amount(p.get("serving_size"))
    if size is None and p.get("serving_quantity"):
        try:
            size = float(p["serving_quantity"])
        except (TypeError, ValueError):
            size = None
    if unit is None:
        _, unit = parse_amount(p.get("quantity"))
    return {
        "name": (p.get("product_name") or "").strip(), "brand": (p.get("brands") or "").split(",")[0].strip() or None,
        "barcode": code, "serving_label": p.get("serving_size"), "serving_size": size, "basis_unit": unit or "g",
        "entered_per": "100", "values": {k: v for k, v in values.items() if v is not None},
        "source": "openfoodfacts", "source_url": f"https://world.openfoodfacts.org/product/{code}",
    }


def parse_usda(data: dict, variants: list[str]):
    for f in data.get("foods", []):
        gtin = re.sub(r"\D", "", f.get("gtinUpc") or "")
        if not gtin or not any(gtin == v or gtin.lstrip("0") == v.lstrip("0") for v in variants):
            continue
        values = {}
        for nut in f.get("foodNutrients", []):
            key = USDA_MAP.get(str(nut.get("nutrientNumber")))
            if key and nut.get("value") is not None and key not in values:
                values[key] = float(nut["value"])
        unit = "ml" if str(f.get("servingSizeUnit", "")).lower() in ("ml", "mlt") else "g"
        size = f.get("servingSize")
        return {
            "name": (f.get("description") or "").title(), "brand": f.get("brandName") or f.get("brandOwner"),
            "barcode": variants[0], "serving_label": f.get("householdServingFullText") or None,
            "serving_size": float(size) if size else None, "basis_unit": unit, "entered_per": "100",
            "values": values, "source": "usda", "source_url": f"https://fdc.nal.usda.gov/food-details/{f.get('fdcId')}/branded",
        }
    return None


def fetch_off(code: str, client: httpx.Client):
    r = client.get(OFF_URL.format(code=code), params={"fields": OFF_FIELDS}, headers={"User-Agent": UA}, timeout=TIMEOUT)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return parse_off(r.json(), code)


def fetch_usda(variants: list[str], client: httpx.Client, api_key: str):
    r = client.get(USDA_URL, params={"query": variants[0], "dataType": "Branded", "pageSize": 5, "api_key": api_key},
                   timeout=TIMEOUT)
    r.raise_for_status()
    return parse_usda(r.json(), variants)


def lookup(code: str, variants: list[str], client: httpx.Client | None = None, usda_key: str | None = None):
    """Returns (candidate or None, errors). Tries Open Food Facts, then USDA. Network errors fall through."""
    own = client is None
    client = client or httpx.Client()
    errors = []
    try:
        for name, fn in (("Open Food Facts", lambda: fetch_off(variants[0], client)),
                         ("USDA", lambda: fetch_usda(variants, client, usda_key or os.environ.get("USDA_API_KEY", "DEMO_KEY")))):
            try:
                hit = fn()
                if hit and hit["name"]:
                    return hit, errors
            except (httpx.HTTPError, ValueError) as e:
                errors.append(f"{name}: {e.__class__.__name__}")
        return None, errors
    finally:
        if own:
            client.close()
