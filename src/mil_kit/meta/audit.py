"""
Audit MIL metadata against MDD species distributions.
"""
import polars as pl
import re

from pathlib import Path

from mil_kit.meta.mdd import MetadataForMdd
from mil_kit.meta.utils import clean_column_names, load_file

# MIL country spellings that differ from MDD country names.
COUNTRY_ALIASES = {
    "USA": "United States",
    "UK": "United Kingdom",
    "México": "Mexico",
    "The Gambia": "Gambia",
    "Swaziland": "Eswatini",
    "UAE": "United Arab Emirates",
    "Phillipines": "Philippines",
    "The Bahamas": "Bahamas",
    "Ivory Coast": "Cote d'Ivoire",
    "Slovak Republic": "Slovakia",
    "Columbia": "Colombia",
}

# Location keywords marking photos of captive animals (zoos, parks, labs).
# Sanctuaries, reserves, national parks, and safari camps are treated as wild.
CAPTIVE_PATTERN = re.compile(
    r"zoo|tierpark|tiergarten|wildpark|wildlife park|gehege|aquarium|sea world"
    r"|safari(?! camp)|captiv|breeding cent|rescue|game farm|reptile park"
    r"|lion park|nature park|animal park|voliere|monkey jungle|primate center"
    r"|lemur center|laborator|animal care|parc des felins|vallee des singes"
    r"|nordens ark|al wabra|conservation and research center",
    re.IGNORECASE,
)
# Location keywords marking photos of museum specimens.
MUSEUM_PATTERN = re.compile(r"muse(um|o)|muséum", re.IGNORECASE)

DOMESTICATED = "Domesticated"
OUTPUT_COLS = [
    "species", "milNo", "matches", "status", "setting",
    "locationCountry", "location", "mddCountries",
]


class MilCountryAudit:
    """
    Flag MIL images whose photo location country falls outside the
    species' MDD country distribution.

    The country is taken from the first comma-separated token of the
    MIL 'Location Where Image Taken' column. Records without a location
    and domesticated species are skipped. Only flagged records are returned.

    Statuses:
        outside_range: The country is not in the species' MDD country list.
        species_not_in_mdd: The MIL species name has no match in MDD.
        unrecognized_location: The location country could not be resolved.

    Settings (from location keywords):
        captive: Zoo, wildlife park, aquarium, lab, or breeding center.
        museum: Museum specimen.
        wild: No captive or museum keyword found.

    Attributes:
        mil_path (Path): Path to the MIL metadata file.
        mdd_path (Path): Path to the MDD metadata file.
    """
    def __init__(self, mil_path: Path, mdd_path: Path) -> None:
        self.mil_path = mil_path
        self.mdd_path = mdd_path

    def to_csv(self, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.suffix.lower() != ".csv":
            output_path = output_path.with_suffix(output_path.suffix + ".csv")
        flagged_df = self.run()
        flagged_df.write_csv(output_path)
        print(f"Flagged {flagged_df.height} MIL records:")
        counts = flagged_df.group_by(["status", "setting"]).len().sort(["status", "setting"])
        for status, setting, count in counts.iter_rows():
            print(f"  {status} ({setting}): {count}")
        print(f"Audit results exported to {output_path}")

    def run(self) -> pl.DataFrame:
        mdd_countries = self._load_mdd_countries()
        known_countries = set().union(*mdd_countries.values())
        mil_df = self._load_mil()

        records = []
        for row in mil_df.iter_rows(named=True):
            countries = mdd_countries.get(row["scientificName"])
            if countries is not None and DOMESTICATED in countries:
                continue
            country = self._normalize_country(row["location"], known_countries)
            if countries is None:
                status = "species_not_in_mdd"
            elif country is None:
                status = "unrecognized_location"
            elif country not in countries:
                status = "outside_range"
            else:
                continue
            records.append({
                "species": row["species"],
                "milNo": row["milNo"],
                "matches": False,
                "status": status,
                "setting": self._classify_setting(row["location"]),
                "locationCountry": country,
                "location": row["location"],
                "mddCountries": "|".join(sorted(countries)) if countries else None,
            })

        return (
            pl.DataFrame(records, schema={
                "species": pl.String,
                "milNo": pl.String,
                "matches": pl.Boolean,
                "status": pl.String,
                "setting": pl.String,
                "locationCountry": pl.String,
                "location": pl.String,
                "mddCountries": pl.String,
            })
            .select(OUTPUT_COLS)
            .sort(["species", pl.col("milNo").cast(pl.Int64, strict=False)])
        )

    def _load_mil(self) -> pl.DataFrame:
        mil_df = clean_column_names(load_file(self.mil_path))
        return (
            mil_df.select(["milNo", "genus", "specificEpithet", "locationWhereImageTaken"])
            .rename({"locationWhereImageTaken": "location"})
            .with_columns([
                pl.col("genus").str.strip_chars(),
                pl.col("specificEpithet").str.strip_chars(),
                pl.col("location").str.strip_chars(),
            ])
            .filter(pl.col("location").is_not_null() & (pl.col("location") != ""))
            .with_columns([
                (pl.col("genus") + " " + pl.col("specificEpithet")).alias("species"),
                (
                    pl.col("genus") + "_" + pl.col("specificEpithet").map_elements(
                        MetadataForMdd._strip_epithet_qualifier, return_dtype=pl.String
                    )
                ).alias("scientificName"),
            ])
        )

    def _load_mdd_countries(self) -> dict[str, set[str]]:
        """Map MDD sciName to its set of countries. Questionable ('?') entries count as present."""
        mdd_df = clean_column_names(load_file(self.mdd_path))
        mdd_countries = {}
        for sci_name, distribution in mdd_df.select(["sciName", "countryDistribution"]).iter_rows():
            countries = set()
            if distribution:
                countries = {c.strip().rstrip("?").strip() for c in distribution.split("|")}
                countries.discard("NA")
                countries.discard("")
            mdd_countries[sci_name] = countries
        return mdd_countries

    @staticmethod
    def _classify_setting(location: str) -> str:
        """Classify a location as 'museum', 'captive', or 'wild' by keyword."""
        if MUSEUM_PATTERN.search(location):
            return "museum"
        if CAPTIVE_PATTERN.search(location):
            return "captive"
        return "wild"

    @staticmethod
    def _normalize_country(location: str, known_countries: set[str]) -> str | None:
        """
        Resolve the country from a MIL location string.

        Tries an alias lookup and exact match on the first comma token, then
        progressively shorter word prefixes (e.g. 'USA AZ' -> 'USA').
        Returns None if no MDD country matches.
        """
        token = location.split(",")[0].strip().rstrip(".")
        words = token.split()
        for end in range(len(words), 0, -1):
            candidate = " ".join(words[:end])
            candidate = COUNTRY_ALIASES.get(candidate, candidate)
            if candidate in known_countries:
                return candidate
        return None
