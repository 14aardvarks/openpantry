from app import recipes

SEITAN = {"id": "w", "name": "Vital Wheat Gluten", "brand": None, "basis_unit": "g", "nutrients": {"energy": 370, "protein": 75, "carbohydrate": 14, "fat": 1.9}}
SOY = {"id": "s", "name": "Soy Sauce", "brand": "Publix", "basis_unit": "ml", "nutrients": {"energy": 67, "protein": 13.3}}


def test_to_basis():
    assert recipes.to_basis(2, "tbsp", "ml") == 29.574
    assert recipes.to_basis(8, "oz", "g") == 226.796
    assert recipes.to_basis(1, "cup", "g") is None  # volume of a weight ingredient needs a gram weight
    assert recipes.to_basis(2, "", "g") is None


def test_match_needs_all_name_words():
    ings = [SEITAN, SOY]
    assert recipes.match("1 cup vital wheat gluten", ings)["id"] == "w"
    assert recipes.match("2 tbsp soy sauce, low sodium", ings)["id"] == "s"
    assert recipes.match("1 cup wheat flour", ings) is None


def test_totals_and_servings():
    items = [{"ingredient_id": "w", "amount": 200, "text": "gluten"}, {"ingredient_id": "s", "amount": 30, "text": "soy"},
             {"ingredient_id": None, "amount": 5, "text": "mystery"}, {"ingredient_id": "s", "amount": None, "text": "more soy"},
             {"ingredient_id": None, "general": {"nutrients": {"energy": 100}}, "amount": 50, "text": "general"}]
    t, problems = recipes.totals(items, {"w": SEITAN, "s": SOY})
    assert t["protein"] == 150 + 3.99 and t["energy"] == 740 + 20.1 + 50
    assert len(problems) == 2
    assert recipes.per_serving(t, 4)["protein"] == round(153.99 / 4, 3)
    assert recipes.per_100_cooked(t, 400)["protein"] == round(153.99 / 4, 3)
    assert recipes.per_100_cooked(t, None) is None


def test_parse_mealie():
    r = {"name": "Seitan", "recipeServings": 4, "recipeIngredient": [
        {"quantity": 1, "unit": {"name": "cup"}, "food": {"name": "vital wheat gluten"}, "display": "1 cup vital wheat gluten"},
        {"quantity": 2, "unit": {"name": "tbsp"}, "food": {"name": "soy sauce"}, "display": "2 tbsp soy sauce"},
        {"quantity": 1, "unit": None, "food": {"name": "onion"}, "display": "1 onion"}]}
    d = recipes.parse_mealie(r, [SEITAN, SOY])
    assert d["servings"] == 4
    assert [i["ingredient_id"] for i in d["items"]] == ["w", "s", None]
    assert d["items"][0]["amount"] is None and d["items"][1]["amount"] == 29.574
