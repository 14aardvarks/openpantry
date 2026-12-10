"""Label math and sanity checks. Pure functions, no I/O."""

NUTRIENTS = [
    ("energy", "Energy", "kcal"),
    ("protein", "Protein", "g"),
    ("carbohydrate", "Carbs", "g"),
    ("sugars", "Sugars", "g"),
    ("fibre", "Fibre", "g"),
    ("fat", "Fat", "g"),
    ("saturated_fat", "Saturated fat", "g"),
    ("sodium", "Sodium", "mg"),
    # Label micronutrients
    ("trans_fat", "Trans fat", "g"),
    ("cholesterol", "Cholesterol", "mg"),
    ("added_sugars", "Added sugars", "g"),
    ("potassium", "Potassium", "mg"),
    ("calcium", "Calcium", "mg"),
    ("iron", "Iron", "mg"),
    ("magnesium", "Magnesium", "mg"),
    ("zinc", "Zinc", "mg"),
    ("phosphorus", "Phosphorus", "mg"),
    ("vitamin_a", "Vitamin A", "mcg"),
    ("vitamin_c", "Vitamin C", "mg"),
    ("vitamin_d", "Vitamin D", "mcg"),
    ("vitamin_b6", "Vitamin B6", "mg"),
    ("vitamin_b12", "Vitamin B12", "mcg"),
    ("thiamin", "Thiamin", "mg"),
    ("riboflavin", "Riboflavin", "mg"),
    ("niacin", "Niacin", "mg"),
    ("folate", "Folate", "mcg"),
    ("pantothenic_acid", "Pantothenic acid", "mg"),
]
KEYS = [k for k, _, _ in NUTRIENTS]


def to_per_100(values: dict, serving_size: float) -> dict:
    """Convert label values for one serving into values per 100 g or ml."""
    if not serving_size or serving_size <= 0:
        raise ValueError("serving size must be greater than zero")
    out = {}
    for k in KEYS:
        v = values.get(k)
        if v is None or v == "":
            continue
        out[k] = round(float(v) * 100.0 / serving_size, 4)
    return out


def check(per100: dict, serving_size: float | None = None) -> list[dict]:
    """Return warnings as {code, message}. An empty list means nothing looks off."""
    w = []

    def g(k):
        v = per100.get(k)
        return None if v is None else float(v)

    if not serving_size:
        w.append({"code": "no_serving", "message": "No serving size, so nothing can be checked against the label."})

    for k in ("energy", "protein", "carbohydrate", "fat"):
        if g(k) is None:
            w.append({"code": f"missing_{k}", "message": f"{k.capitalize()} is missing."})

    p, c, s = g("protein"), g("carbohydrate"), g("sugars")
    if p and c and s and abs(p - c) < 1e-6 and abs(c - s) < 1e-6:
        w.append({"code": "identical_macros", "message": "Protein, carbs and sugars are identical. This is usually bad data."})

    if s is not None and c is not None and s > c + 0.05:
        w.append({"code": "sugars_gt_carbs", "message": "Sugars are higher than total carbs."})

    f, sf = g("fat"), g("saturated_fat")
    if sf is not None and f is not None and sf > f + 0.05:
        w.append({"code": "satfat_gt_fat", "message": "Saturated fat is higher than total fat."})

    e = g("energy")
    if None not in (e, p, c, f):
        fib = g("fibre")
        # Fibre gives about 2 kcal per gram, not 4, and labels often count even less, so it is weighed at half
        calc = 4 * p + 4 * c + 9 * f if not fib or fib > c else 4 * p + 4 * (c - fib) + 2 * fib + 9 * f
        if abs(e - calc) > 0.2 * max(e, calc, 1) and abs(e - calc) > 15:
            w.append({"code": "energy_mismatch",
                      "message": "The calories do not match the protein, carbs and fat. Check them against the label."})

    for k in ("protein", "carbohydrate", "fat"):
        v = g(k)
        if v is not None and v > 100.5:
            w.append({"code": f"{k}_over_100", "message": f"{k.capitalize()} is over 100 per 100 g or ml."})
    return w


def barcode_variants(raw: str) -> list[str]:
    """All forms a scanner may report: 13-digit EAN and the 12-digit form with one leading zero removed."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if not digits:
        return []
    out = [digits]
    if len(digits) == 12:
        out.insert(0, "0" + digits)
    elif len(digits) == 13 and digits.startswith("0"):
        out.append(digits[1:])
    return list(dict.fromkeys(out))
