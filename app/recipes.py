"""Recipes: items point at one of your pantry ingredients or a general food, and totals are computed, never typed."""
import hashlib
import json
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
    if u.endswith("s") and u not in UNITS_G and u not in UNITS_ML:
        u = u[:-1]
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
        if it.get("skip"):
            continue  # ignored on purpose, such as spices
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


SKIP = "__skip__"  # stored in the match memory for lines you chose to ignore


def line_key(line):
    """Stable key for an ingredient line, so a match you made once is remembered for every recipe that uses it."""
    food = ((line.get("food") or {}).get("name") or "").strip()
    text = food or line.get("display") or line.get("originalText") or line.get("note") or ""
    return " ".join(sorted({stem(t) for t in tokens(text)}))


SEASONINGS = {"salt", "pepper", "peppercorn", "paprika", "cumin", "oregano", "thyme", "rosemary", "sage", "cinnamon", "nutmeg", "turmeric",
              "cayenne", "coriander", "cardamom", "clove", "allspice", "seasoning", "spice", "masala", "garam", "cumin", "fennel", "saffron",
              "bay", "dill", "marjoram", "tarragon", "sumac", "zaatar", "paprika", "msg", "herb"}
NOT_SEASONING = {"bell", "sweet", "pepperoncini", "jalapeno", "roasted", "stuffed"}


def is_seasoning(text):
    """Spices and dried herbs add almost nothing to the numbers, so they start out skipped."""
    t = {stem(x) for x in tokens(text)}
    if t & {stem(x) for x in NOT_SEASONING}:
        return False
    powder = "powder" in {x for x in t} and bool(t & {stem(x) for x in ("garlic", "onion", "chili", "chile", "curry", "mustard", "ginger", "chilli")})
    return powder or bool(t & {stem(x) for x in SEASONINGS})


def parse_mealie(r, ingredients, memory=None):
    """Turn one Mealie recipe JSON into a recipe draft. Remembered matches win over guessed ones."""
    memory = memory or {}
    by_id = {i["id"]: i for i in ingredients}
    items = []
    for n, line in enumerate(r.get("recipeIngredient") or []):
        food = (line.get("food") or {}).get("name") or ""
        unit = (line.get("unit") or {}).get("name") or ""
        text = line.get("display") or line.get("originalText") or " ".join(x for x in [str(line.get("quantity") or ""), unit, food, line.get("note") or ""] if x)
        if memory.get(line_key(line)) == SKIP:
            items.append({"position": n, "text": text.strip(), "key": line_key(line), "ingredient_id": None, "amount": None, "unit": None, "skip": True})
            continue
        m = by_id.get(memory.get(line_key(line))) or match(f"{food} {line.get('note') or ''} {text}", ingredients)
        qty = line.get("quantity")
        amount = to_basis(qty, unit, m["basis_unit"]) if m and qty else None
        items.append({"position": n, "text": text.strip(), "key": line_key(line), "ingredient_id": m["id"] if m else None,
                      "amount": amount, "unit": m["basis_unit"] if m and amount is not None else None, "_food": food, "_qty": qty, "_unit": unit,
                      "skip": m is None and is_seasoning(f"{food} {text}")})
    return {"name": r.get("name") or "Recipe", "servings": _num(r.get("recipeServings") or r.get("recipeYield")) or 1,
            "notes": None, "source": "mealie", "items": items}


def ing_hash(r):
    """Fingerprint of what affects the numbers: servings and the ingredient lines."""
    lines = [[line.get("quantity"), (line.get("unit") or {}).get("name"), (line.get("food") or {}).get("name"), line.get("note"),
              line.get("display") or line.get("originalText")] for line in (r.get("recipeIngredient") or [])]
    return hashlib.sha1(json.dumps([_num(r.get("recipeServings") or r.get("recipeYield")), lines], sort_keys=True).encode()).hexdigest()


MEALIE_FIELDS = {"energy": "calories", "protein": "proteinContent", "carbohydrate": "carbohydrateContent", "sugars": "sugarContent",
                 "fibre": "fiberContent", "fat": "fatContent", "saturated_fat": "saturatedFatContent", "sodium": "sodiumContent"}
MEALIE_CLEARED = ("cholesterolContent", "transFatContent", "unsaturatedFatContent")


def _fmt(v):
    return None if v is None else (f"{v:.1f}".rstrip("0").rstrip(".") or "0")


def nutrition_payload(per_serving):
    """Mealie's nutrition block (per serving). Values openPantry does not compute are cleared so old scraped numbers cannot linger."""
    out = {MEALIE_FIELDS[k]: _fmt(per_serving.get(k)) for k in MEALIE_FIELDS}
    out.update({k: None for k in MEALIE_CLEARED})
    return out


def nutrition_matches(current, payload):
    """True when Mealie already holds these numbers (strings like '12 g' count as 12)."""
    current = current or {}
    for k, want in payload.items():
        have = _num(current.get(k)) if current.get(k) not in (None, "") else None
        w = None if want is None else float(want)
        if (have is None) != (w is None) or (w is not None and abs(have - w) > 0.05):
            return False
    return True


def digest(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def fingerprint(rec):
    """Everything that decides what OpenNutrition should hold for this recipe."""
    return digest([rec["name"], rec["servings"], rec["per_serving"],
                   [[(i.get("general") or {}).get("food_id") or i.get("ingredient_id"), i.get("amount")] for i in rec["items"] if not i.get("skip")]])


def _num(v):
    try:
        return float(re.findall(r"[\d.]+", str(v))[0])
    except Exception:
        return None


def _singular(w):
    if w.endswith("oes") or w.endswith("ses"):
        return w[:-2]
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    return stem(w)


def food_phrase(line_text, food_name=None):
    """Words to search general foods with: the Mealie food name when there is one, otherwise the line without amounts and prep words."""
    base = food_name or line_text or ""
    words = [_singular(w) for w in re.findall(r"[a-z]+", base.lower()) if w not in STOP and w not in UNIT_WORDS and len(w) > 1]
    return " ".join(words[-3:]) if not food_name else " ".join(words)


UNIT_WORDS = {"tsp", "tbsp", "teaspoon", "teaspoons", "tablespoon", "tablespoons", "cup", "cups", "g", "gram", "grams", "kg", "oz", "ounce",
              "ounces", "lb", "lbs", "pound", "pounds", "ml", "l", "can", "cans", "clove", "cloves", "pinch", "dash", "plus", "additional",
              "servings", "serving", "whole", "ripe", "freshly", "ground", "cooked", "raw", "peeled", "drained", "rinsed", "block", "package"}


def serving_grams(servings, qty, unit, basis_unit, size_hint=""):
    """Grams or ml for a counted line (3 sweet potatoes), from the food's own serving sizes. None when it has no usable one."""
    got = to_basis(qty, unit, basis_unit)
    if got is not None:
        return got
    if not qty:
        return None
    u = stem((unit or "").strip().lower())
    u = {"tablespoon": "tbsp", "teaspoon": "tsp"}.get(u, u)
    best = None
    for sv in servings or []:
        q, label = sv.get("quantity"), (sv.get("label") or "").lower()
        if not q or sv.get("unit") != basis_unit:
            continue
        if u:  # a measured line (2 tbsp): needs a serving of that measure
            if u in label:
                return round(qty * q, 3)
            continue
        if size_hint and size_hint in label:
            return round(qty * q, 3)
        best = best or sv
    return round(qty * best["quantity"], 3) if best else None
