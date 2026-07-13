# %% [markdown]
# # clean_and_merge.py -- runtime pipeline (deterministic; NO fuzzy matching)
#
# Architecture:
#   countries-codes.csv .......... dimension spine (ISO-3 = primary key)
#   country_crosswalk.csv ........ curated, reviewed, version-controlled map
#                                  from each source system's identifiers to
#                                  ISO-3 (built once by build_crosswalk.py)
#   this script .................. deterministic joins + validation gates
#
# Contract: a source row either (a) resolves through an APPROVED crosswalk
# entry, (b) is EXCLUDED by a reviewed decision (aggregates, absent
# territories), or (c) is an identifier the crosswalk has never seen ->
# QUARANTINED to data/logs/ and, if STRICT_MODE, the run fails. Nothing is
# ever guessed at runtime.

# %% ---------------------------------------------------------------
# Block 1: Imports, config, data loading
# ------------------------------------------------------------------
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = next(p for p in [Path.cwd(), *Path.cwd().parents] if (p / "data" / "raw").exists())
RAW, REF = ROOT / "data/raw", ROOT / "data/reference"
LOGS, STAGED = ROOT / "data/logs", ROOT / "data/staged"
LOGS.mkdir(parents=True, exist_ok=True)
STAGED.mkdir(parents=True, exist_ok=True)

# Fail the run on unknown identifiers (True for scheduled/CI runs;
# set False when exploring interactively).
STRICT_MODE = True

df_coffee = pd.read_csv(RAW / "psd_coffee.csv")
df_pop = pd.read_csv(RAW / "API_SP_POP_TOTL_DS2_EN_csv_v2_3107.csv", skiprows=4)
df_pop = df_pop.loc[:, ~df_pop.columns.str.startswith("Unnamed")]
df_codes = pd.read_csv(RAW / "countries-codes.csv", sep=";").drop(
    columns=["Geo Shape", "geo_point_2d"], errors="ignore"
)
crosswalk = pd.read_csv(REF / "country_crosswalk.csv")

print(f"coffee: {df_coffee.shape} | pop: {df_pop.shape} | "
      f"codes: {df_codes.shape} | crosswalk: {crosswalk.shape}")

# %% ---------------------------------------------------------------
# Block 2: Standardization
# ------------------------------------------------------------------
def standardize(series: pd.Series) -> pd.Series:
    """Uppercase, strip, remove special chars, collapse whitespace.
    MUST stay byte-identical to build_crosswalk.py's version -- the PSD
    join key is this normalized name."""
    return (
        series.astype(str).str.upper().str.strip()
        .str.replace(r"[^A-Z0-9 ]", "", regex=True)
        .str.replace(r"\s+", " ", regex=True)
    )

df_codes["ISO3 CODE"] = df_codes["ISO3 CODE"].str.upper().str.strip()
df_codes["COUNTRY"] = standardize(df_codes["LABEL EN"])
df_pop["JOIN_KEY"] = df_pop["Country Code"].str.upper().str.strip()
df_coffee["JOIN_KEY"] = standardize(df_coffee["Country_Name"])

# Crosswalk integrity gates -- fail fast on a corrupted artifact.
spine_iso3 = set(df_codes["ISO3 CODE"])
approved = crosswalk[crosswalk["status"] == "approved"]
assert not approved.duplicated(["source_system", "source_key"]).any(), \
    "Crosswalk has duplicate approved keys"
assert approved["iso3"].isin(spine_iso3).all(), \
    "Crosswalk references ISO3 codes missing from the spine"

# %% ---------------------------------------------------------------
# Block 3: Deterministic resolution via the crosswalk
# ------------------------------------------------------------------
def resolve(df: pd.DataFrame, source_system: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Left-join the crosswalk; split into (resolved, quarantined).
    Excluded keys (aggregates etc.) are dropped silently by design --
    they were reviewed. Unknown keys are quarantined."""
    xw = crosswalk[crosswalk["source_system"] == source_system]
    merged = df.merge(
        xw[["source_key", "iso3", "status"]],
        left_on="JOIN_KEY", right_on="source_key", how="left",
    )
    resolved = merged[merged["status"] == "approved"].copy()
    resolved["ISO3"] = resolved["iso3"]
    quarantined = (
        merged[merged["status"].isna()]
        .drop_duplicates("JOIN_KEY")[["JOIN_KEY"]]
        .assign(SOURCE_SYSTEM=source_system,
                REASON="identifier not in crosswalk - needs review via build_crosswalk.py")
    )
    return resolved.drop(columns=["source_key", "iso3", "status"]), quarantined

pop_ok, pop_q = resolve(df_pop, "worldbank")
coffee_ok, coffee_q = resolve(df_coffee, "usda_psd")

print(f"WB resolved: {pop_ok['ISO3'].nunique()} countries | "
      f"PSD resolved: {coffee_ok['ISO3'].nunique()} countries")

# %% ---------------------------------------------------------------
# Block 4: Quarantine log (+ hard stop in strict mode)
# ------------------------------------------------------------------
quarantine = pd.concat([pop_q, coffee_q], ignore_index=True)
q_path = LOGS / "unmapped_countries.csv"
quarantine.to_csv(q_path, index=False)
print(f"{len(quarantine)} unknown identifiers -> {q_path}")

if not quarantine.empty:
    print(quarantine.to_string(index=False))
    if STRICT_MODE:
        sys.exit("STRICT_MODE: unknown country identifiers found. "
                 "Re-run build_crosswalk.py, review, and commit the diff.")

# %% ---------------------------------------------------------------
# Block 5: Reshape, merge, export to data/staged/
# ------------------------------------------------------------------
# Coffee: long attribute rows -> one row per ISO3 x Market_Year.
coffee_wide = coffee_ok.pivot_table(
    index=["ISO3", "Market_Year"], columns="Attribute_Description",
    values="Value", aggfunc="sum",
).reset_index()
coffee_wide.columns = [
    re.sub(r"[^A-Z0-9]+", "_", str(c).upper()).strip("_") for c in coffee_wide.columns
]

# Population: wide years -> long.
year_cols = [c for c in pop_ok.columns if re.fullmatch(r"\d{4}", str(c))]
pop_long = (
    pop_ok.melt(id_vars=["ISO3"], value_vars=year_cols,
                var_name="YEAR", value_name="POPULATION")
    .dropna(subset=["POPULATION"])
    .astype({"YEAR": int})
)

# Merge on composite key (ISO3, year); left join keeps PSD years beyond
# WB coverage (PSD -> 2025, WB -> 2023) visible as null population.
merged = (
    coffee_wide
    .merge(df_codes[["ISO3 CODE", "COUNTRY"]].rename(columns={"ISO3 CODE": "ISO3"}),
           on="ISO3", how="left")
    .merge(pop_long, left_on=["ISO3", "MARKET_YEAR"],
           right_on=["ISO3", "YEAR"], how="left")
    .drop(columns=["YEAR"])
)

# Reconciliation gate: the pivot+merge must not invent or lose country-years.
assert len(merged) == len(coffee_wide), "Merge fan-out detected (duplicate keys)"

coffee_wide.to_csv(STAGED / "coffee_psd_clean.csv", index=False)
pop_long.to_csv(STAGED / "population_long.csv", index=False)
merged.to_csv(STAGED / "coffee_population_merged.csv", index=False)

print(f"staged -> {STAGED}")
print(f"coffee_psd_clean: {coffee_wide.shape} | population_long: {pop_long.shape} | "
      f"merged: {merged.shape} | population coverage: {merged['POPULATION'].notna().mean():.1%}")
merged.head()