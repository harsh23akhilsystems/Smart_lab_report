import pytest

from app.services.bodymap.regions import REGION_KEYS
from app.services.rules.catalog import load_catalog, normalize_name, to_default_unit
from app.services.rules.score import GROUP_WEIGHTS

REQUIRED_SEED = {
    # CBC
    "HB",
    "RBC",
    "HCT",
    "MCV",
    "MCH",
    "MCHC",
    "RDW",
    "WBC",
    "NEUT",
    "LYMPH",
    "MONO",
    "EOS",
    "BASO",
    "PLT",
    # diabetes
    "HBA1C",
    "FBS",
    # lipids
    "TC",
    "TG",
    "HDL",
    "LDL",
    "VLDL",
    "NONHDL",
    # liver
    "AST",
    "ALT",
    "AST_ALT",
    "GGT",
    "ALP",
    "BILT",
    "BILD",
    "BILI",
    "TP",
    "ALB",
    "GLOB",
    "AG",
    # kidney
    "CREAT",
    "EGFR",
    "UREA",
    "BUN",
    "URIC",
    "NA",
    "K",
    "CL",
    "CA",
    "PHOS",
    # thyroid
    "TSH",
    "FT3",
    "FT4",
    "T3",
    "T4",
    # vitamins, iron, inflammation, apo
    "B12",
    "VITD",
    "IRON",
    "TIBC",
    "TSAT",
    "FERRITIN",
    "HSCRP",
    "APOA1",
    "APOB",
    # urine routine basics
    "U_PH",
    "U_SG",
    "U_PROTEIN",
    "U_GLUCOSE",
    "U_KETONES",
    "U_PUS",
    "U_RBC",
}


def test_catalog_loads_and_validates() -> None:
    cat = load_catalog()
    assert len(cat.analytes) >= len(REQUIRED_SEED)


def test_required_seed_present() -> None:
    assert set(load_catalog().by_code()) >= REQUIRED_SEED


def test_every_region_and_group_is_known() -> None:
    for a in load_catalog().analytes:
        assert a.bodyRegion in REGION_KEYS, a.code
        assert a.group in GROUP_WEIGHTS, a.code


def test_static_fallback_texts_present() -> None:
    for a in load_catalog().analytes:
        for t in (a.staticDescription, a.staticImpactHigh, a.staticImpactLow):
            assert t.strip(), a.code
            assert len(t.split()) <= 30, (a.code, t)


def test_name_index_resolves_synonyms() -> None:
    idx = load_catalog().name_index()
    assert idx[normalize_name("SGOT")] == "AST"
    assert idx[normalize_name("TSH Ultrasensitive")] == "TSH"
    assert idx[normalize_name("Haemoglobin")] == "HB"
    assert idx[normalize_name("Vitamin D Total (CLIA)")] == "VITD"
    assert idx[normalize_name("Free T4, Serum")] == "FT4"


@pytest.mark.parametrize(
    ("code", "value", "unit", "expected"),
    [
        ("VITD", 50.7, "nmol/L", 20.31),
        ("FBS", 5.5, "mmol/L", 99.09),
        ("TC", 5.0, "mmol/L", 193.35),
        ("TSH", 2.0, "mIU/L", 2.0),
        ("TSH", 2.0, "uIU/ml", 2.0),
        ("PLT", 2.5, "lakh/cumm", 250.0),
        ("WBC", 7200, "/cumm", 7.2),
        ("CREAT", 88.4, "µmol/L", 1.0),
        ("HBA1C", 48, "mmol/mol", 6.54),
    ],
)
def test_unit_conversion(code: str, value: float, unit: str, expected: float) -> None:
    a = load_catalog().by_code()[code]
    c = to_default_unit(a, value, unit)
    assert c.unit_known
    assert round(c.value, 2) == pytest.approx(expected, abs=0.01)


def test_unknown_unit_is_flagged() -> None:
    a = load_catalog().by_code()["TSH"]
    assert not to_default_unit(a, 2.0, "furlongs").unit_known


@pytest.mark.parametrize(
    ("code", "unit"),
    [
        ("HBA1C", "percent"),
        ("HBA1C", "per cent"),
        ("HBA1C", "Percent"),
        ("TC", "milligrams per decilitre"),
        ("TC", "mg per dL"),
        ("VITD", "nanograms per millilitre"),
        ("ALT", "units/L"),
    ],
)
def test_unit_words_are_understood(code: str, unit: str) -> None:
    a = load_catalog().by_code()[code]
    c = to_default_unit(a, 5.0, unit)
    assert c.unit_known and c.value == 5.0, unit
