"""Recipes: items point at one of your pantry ingredients or a general food, and totals are computed, never typed."""
import re

from . import nutrition

UNITS_G = {"g": 1, "gram": 1, "grams": 1, "kg": 1000, "oz": 28.3495, "ounce": 28.3495, "ounces": 28.3495,
           "lb": 453.592, "lbs": 453.592, "pound": 453.592, "pounds": 453.592}
UNITS_ML = {"ml": 1, "l": 1000, "liter": 1000, "tsp": 4.92892, "teaspoon": 4.92892, "tbsp": 14.7868, "tablespoon": 14.7868,
            "cup": 236.588, "cups": 236.588, "fl oz": 29.5735}
STOP = {"of", "the", "a", "an", "and", "or", "fresh", "dried", "chopped", "diced", "minced", "sliced", "large", "small",
        "medium", "to", "taste", "cut", "into", "pieces", "for", "organic", "extra"}


def to_basis(amount, unit, basis_unit):
    """Convert an amount to the ingredient's own g or ml. None when it needs a gram weight from you."""
    if amount is None:
        return None
    u = (unit or "").strip().lower().rstrip(".")
    if u in ("", "unit"):
        return None
    table = UNITS_G if basis_unit == "g" else UNITS_ML
    if u in table:
        return round(amount * table[u], 3)
    if u in ("g", "gram", "grams", "ml") or u in UNITS_G or u in UNITS_ML:
        return None  # weight vs volume mismatch needs a density
    return None


def tokens(text):
    return {t for t in re.findall(r"[a-z]+", (text or "").lower()) if t not in STOP and len(t) > 1}


def stem(t):
    return t[:-1] if t.endswith("s") and len(t) > 3 else t


def match(text, ingredients):
    """Best pantry ingredient for an ingredient line, or None. Needs all of the ingredient's name words in the line."""
    want = {stem(t) for t in tokens(text)}
    best, score = None, 0
    for i in ingredients:
        have = {stem(t) for t in tokens(i["name"])}
        if not have or not have <= want:
            continue
        s = len(have) + (0.5 if i.get("brand") and tokens(i["brand"]) <= tokens(text) else 0)
        if s > score:
            best, score = i, s
    return best


def totals(items, ingredients_by_id):
    """Sum nutrients over items. Returns (total, problems) where problems list items that cannot be counted yet."""
    total = {k: 0.0 for k in nutrition.KEYS}
    seen = {k: False for k in nutrition.KEYS}
    problems = []
    for it in items:
        src = ingredients_by_id.get(it.get("ingredient_id")) if it.get("ingredient_id") else None
        n = src["nutrients"] if src else (it.get("general") or {}).get("nutrients")
        if not n:
            problems.append({"item": it.get("text") or "item", "problem": "No ingredient chosen."}); continue
        if it.get("amount") is None:
            problems.append({"item": it.get("text") or "item", "problem": "Needs an amount in grams or ml."}); continue
        for k in nutrition.KEYS:
            if n.get(k) is not None:
                total[k] += n[k] * it["amount"] / 100.0
                seen[k] = True
    return {k: (round(v, 3) if seen[k] else None) for k, v in total.items()}, problems


def per_serving(total, servings):
    s = servings or 1
    return {k: (None if v is None else round(v / s, 3)) for k, v in total.items()}


def per_100_cooked(total, cooked_weight_g):
    if not cooked_weight_g:
        return None
    return {k: (None if v is None else round(v / cooked_weight_g * 100, 3)) for k, v in total.items()}


def parse_mealie(r, ingredients):
    """Turn one Mealie recipe JSON into a recipe draft with matched pantry ingredients."""
    items = []
    for n, line in enumerate(r.get("recipeIngredient") or []):
        food = (line.get("food") or {}).get("name") or ""
        unit = (line.get("unit") or {}).get("name") or ""
        text = line.get("display") or line.get("originalText") or " ".join(x for x in [str(line.get("quantity") or ""), unit, food, line.get("note") or ""] if x)
        m = match(f"{food} {line.get('note') or ''} {text}", ingredients)
        qty = line.get("quantity")
        amount = to_basis(qty, unit, m["basis_unit"]) if m and qty else None
        items.append({"position": n, "text": text.strip(), "ingredient_id": m["id"] if m else None, "amount": amount, "unit": m["basis_unit"] if m and amount is not None else None})
    return {"name": r.get("name") or "Recipe", "servings": _num(r.get("recipeServings") or r.get("recipeYield")) or 1,
            "notes": None, "source": "mealie", "items": items}


def _num(v):
    try:
        return float(re.findall(r"[\d.]+", str(v))[0])
    except Exception:
        return None
