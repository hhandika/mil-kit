from mil_kit.meta.audit import MilCountryAudit
from pathlib import Path

import polars as pl


def write_inputs(tmp_path: Path) -> MilCountryAudit:
    mil_path = tmp_path / "mil.csv"
    mdd_path = tmp_path / "mdd.csv"
    pl.DataFrame({
        "MIL #": ["1", "2", "3", "4", "5", "6", "7", "8"],
        "Genus": ["Puma", "Puma", "Puma", "Canis", "Lynx", "Lynx", "Fakeus", "Puma"],
        "Specific Epithet": [
            "concolor", "concolor?", "concolor", "familiaris",
            "rufus", "rufus", "fakeus", "concolor",
        ],
        "Location Where Image Taken": [
            "USA, CA, Los Angeles",
            "USA AZ, Tucson",
            "Peru, Cusco",
            "Australia, NT, Darwin",
            "UK, London Zoo",
            "Atlantic Ocean",
            "Brazil",
            None,
        ],
    }).write_csv(mil_path)
    pl.DataFrame({
        "sciName": ["Puma_concolor", "Canis_familiaris", "Lynx_rufus", "Meles_meles"],
        "countryDistribution": [
            "United States|Peru?", "Domesticated", "United States", "United Kingdom",
        ],
    }).write_csv(mdd_path)
    return MilCountryAudit(mil_path=mil_path, mdd_path=mdd_path)


def test_audit_flags_only_mismatches(tmp_path):
    result = write_inputs(tmp_path).run()
    statuses = dict(zip(result["milNo"].to_list(), result["status"].to_list()))

    assert statuses == {
        "5": "outside_range",
        "6": "unrecognized_location",
        "7": "species_not_in_mdd",
    }
    assert not result["matches"].any()


def test_audit_outside_range_details(tmp_path):
    result = write_inputs(tmp_path).run()
    row = result.filter(pl.col("milNo") == "5").row(0, named=True)

    assert row["species"] == "Lynx rufus"
    assert row["locationCountry"] == "United Kingdom"
    assert row["mddCountries"] == "United States"


def test_audit_to_csv(tmp_path):
    output = tmp_path / "results" / "audit"
    write_inputs(tmp_path).to_csv(output)

    written = pl.read_csv(output.with_suffix(".csv"), infer_schema_length=0)
    assert written.columns[:3] == ["species", "milNo", "matches"]
    assert written.height == 3


def test_audit_setting(tmp_path):
    result = write_inputs(tmp_path).run()
    settings = dict(zip(result["milNo"].to_list(), result["setting"].to_list()))

    assert settings == {"5": "captive", "6": "wild", "7": "wild"}


def test_classify_setting():
    classify = MilCountryAudit._classify_setting

    assert classify("Germany, Berlin, Tierpark Berlin") == "captive"
    assert classify("Singapore, Mandai, Night Safari") == "captive"
    assert classify("USA, DC, Washington, National Museum of Natural History.") == "museum"
    assert classify("South Africa, Northern Cape, Marrick Safari Camp") == "wild"
    assert classify("Thailand, Ton Nga Chang Wildlife Sanctuary") == "wild"
    assert classify("Zambia, South Luangwa National Park") == "wild"
