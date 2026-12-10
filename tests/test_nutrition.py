import pytest

from app import nutrition as n


def test_to_per_100_converts_label_serving():
    # Label: 15 ml serving, 10 kcal, 2 g protein, 1 g carbs, 575 mg sodium
    out = n.to_per_100({"energy": 10, "protein": 2, "carbohydrate": 1, "sodium": 575}, 15)
    assert out["energy"] == pytest.approx(66.6667, abs=1e-3)
    assert out["protein"] == pytest.approx(13.3333, abs=1e-3)
    assert out["sodium"] == pytest.approx(3833.3333, abs=1e-3)


def test_to_per_100_needs_serving():
    with pytest.raises(ValueError):
        n.to_per_100({"energy": 10}, 0)


def codes(w):
    return {x["code"] for x in w}


def test_identical_macros_flagged_like_the_publix_soy_sauce():
    bad = {"energy": 355.7, "protein": 44.4667, "carbohydrate": 44.4667, "sugars": 44.4667, "fat": 0}
    assert "identical_macros" in codes(n.check(bad, 15))


def test_clean_product_has_no_warnings():
    good = {"energy": 400, "protein": 20, "carbohydrate": 50, "sugars": 5, "fat": 13.3, "saturated_fat": 2}
    assert n.check(good, 100) == []


def test_energy_mismatch_flagged():
    w = n.check({"energy": 50, "protein": 20, "carbohydrate": 50, "fat": 13}, 100)
    assert "energy_mismatch" in codes(w)


def test_small_energy_difference_ignored():
    w = n.check({"energy": 10, "protein": 2, "carbohydrate": 1, "fat": 0.2}, 15)
    assert "energy_mismatch" not in codes(w)


def test_sugars_and_satfat_sanity():
    w = n.check({"energy": 100, "protein": 1, "carbohydrate": 10, "sugars": 12, "fat": 2, "saturated_fat": 3}, 100)
    assert {"sugars_gt_carbs", "satfat_gt_fat"} <= codes(w)


def test_missing_serving_and_fields_flagged():
    w = n.check({"energy": 100}, None)
    assert {"no_serving", "missing_protein", "missing_carbohydrate", "missing_fat"} <= codes(w)


def test_barcode_variants_match_opennutrition_format():
    assert n.barcode_variants("0000000000017") == ["0000000000017", "000000000017"]
    assert n.barcode_variants("000000000017") == ["0000000000017", "000000000017"]
    assert n.barcode_variants("3017620422003") == ["3017620422003"]
    assert n.barcode_variants("0850017142190") == ["0850017142190", "850017142190"]
    assert n.barcode_variants("0 85001-7142190") == ["0850017142190", "850017142190"]
    assert n.barcode_variants("") == []


def test_micronutrients_convert_per_100():
    from app import nutrition as n
    out = n.to_per_100({"energy": 160, "calcium": 90, "vitamin_d": 0, "iron": 6.4, "vitamin_b12": 0.0}, 51)
    assert out["calcium"] == round(90 * 100 / 51, 4) and out["iron"] == round(6.4 * 100 / 51, 4) and out["vitamin_d"] == 0
