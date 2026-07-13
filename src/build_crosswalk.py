# %% [markdown]
# # build_crosswalk.py -- ONE-TIME crosswalk builder
#
# Design principle: fuzzy matching NEVER runs in production. This script uses
# exact + fuzzy matching only to PROPOSE mappings from each source system's
# country identifiers to the ISO-3 spine (`countries-codes.csv`). Output:
#
#   data/reference/country_crosswalk.csv
#     source_system | source_key | source_name | iso3 | method | confidence
#     | status (approved / pending_review / excluded) | reviewer_note
#
# Rules:
#   - Exact code / exact normalized-name hits -> auto-approved.
#   - Anything resolved by fuzzy -> status=pending_review, top-3 candidates
#     recorded. An analyst reviews, fixes iso3 where needed, flips status.
#   - Review decisions are recorded in REVIEW_DECISIONS below with
#     justifications, so re-running the builder reproduces the reviewed
#     artifact deterministically (decisions are code-reviewed like any change).
#   - The runtime pipeline (clean_and_merge.py) consumes ONLY approved rows.
#
# Re-run this script only when a source adds new countries; the diff of the
# crosswalk CSV in version control is the audit trail.

# %% ---------------------------------------------------------------
# Setup
# ------------------------------------------------------------------
import re
from pathlib import Path

import pandas as pd
from thefuzz import process as fuzz_process

ROOT = next(p for p in [Path.cwd(), *Path.cwd().parents] if (p / "data" / "raw").exists())
RAW, REF = ROOT / "data/raw", ROOT / "data/reference"
REF.mkdir(parents=True, exist_ok=True)

def standardize(series: pd.Series) -> pd.Series:
    return (
        series.astype(str).str.upper().str.strip()
        .str.replace(r"[^A-Z0-9 ]", "", regex=True)
        .str.replace(r"\s+", " ", regex=True)
    )

# The guiding library / dimension spine.
spine = pd.read_csv(RAW / "countries-codes.csv", sep=";").drop(
    columns=["Geo Shape", "geo_point_2d"], errors="ignore"
)
spine["ISO3 CODE"] = spine["ISO3 CODE"].str.upper().str.strip()
spine["ISO2 CODE"] = spine["ISO2 CODE"].astype(str).str.upper().str.strip()
spine["NAME_CLEAN"] = standardize(spine["LABEL EN"])

SPINE_ISO3 = set(spine["ISO3 CODE"])
# Names in every language the spine offers widen the exact-match net.
NAME_TO_ISO3: dict[str, str] = {}
for col in ("LABEL EN", "LABEL FR", "LABEL SP"):
    for name, iso3 in zip(standardize(spine[col]), spine["ISO3 CODE"]):
        NAME_TO_ISO3.setdefault(name, iso3)

# %% ---------------------------------------------------------------
# Propose mappings per source system
# ------------------------------------------------------------------
def propose(source_key: str, source_name: str, name_clean: str, code: str | None):
    """Return (iso3, method, confidence, candidates). Fuzzy only PROPOSES."""
    if code and code in SPINE_ISO3:
        return code, "iso3_exact", 100, ""
    if name_clean in NAME_TO_ISO3:
        return NAME_TO_ISO3[name_clean], "name_exact", 100, ""
    cands = fuzz_process.extract(name_clean, list(NAME_TO_ISO3.keys()), limit=3)
    best_iso = NAME_TO_ISO3[cands[0][0]] if cands else None
    cand_str = "; ".join(f"{n}={NAME_TO_ISO3[n]}({s})" for n, s in cands)
    return best_iso, "fuzzy_suggestion", (cands[0][1] if cands else 0), cand_str

rows = []

# -- Source 1: World Bank (joins by its own ISO3-style code) --------
wb = pd.read_csv(RAW / "API_SP_POP_TOTL_DS2_EN_csv_v2_3107.csv", skiprows=4)
wb_meta = pd.read_csv(RAW / "Metadata_Country_API_SP_POP_TOTL_DS2_EN_csv_v2_3107.csv")
wb_aggs = set(wb_meta.loc[wb_meta["Region"].isna(), "Country Code"])
for _, r in wb[["Country Name", "Country Code"]].drop_duplicates().iterrows():
    key, name = r["Country Code"].strip().upper(), r["Country Name"]
    if key in wb_aggs:
        rows.append(("worldbank", key, name, None, "aggregate", 100, "excluded", "WB regional/income aggregate (Region null in metadata)"))
        continue
    iso3, method, conf, cands = propose(key, name, standardize(pd.Series([name]))[0], key)
    status = "approved" if method.endswith("exact") else "pending_review"
    rows.append(("worldbank", key, name, iso3, method, conf, status, cands))

# -- Source 2: USDA PSD (proprietary 2-letter codes; join by name) ---
psd = pd.read_csv(RAW / "psd_coffee.csv", usecols=["Country_Code", "Country_Name"]).drop_duplicates()
for _, r in psd.iterrows():
    name = r["Country_Name"]
    name_clean = standardize(pd.Series([name]))[0]
    iso3, method, conf, cands = propose(name_clean, name, name_clean, code=None)
    status = "approved" if method.endswith("exact") else "pending_review"
    # PSD joins by normalized name (its codes are proprietary, unusable).
    rows.append(("usda_psd", name_clean, name, iso3, method, conf, status, cands))

crosswalk = pd.DataFrame(rows, columns=[
    "source_system", "source_key", "source_name", "iso3",
    "method", "confidence", "status", "reviewer_note",
])
print(crosswalk.groupby(["source_system", "status"]).size())

# %% ---------------------------------------------------------------
# Analyst review decisions (recorded, justified, reproducible)
# ------------------------------------------------------------------
# Every pending_review row below was manually verified against the spine and
# authoritative sources on 2026-07-13. Fuzzy's own suggestion was WRONG for
# the first three -- the reason fuzzy output is never trusted unreviewed.
REVIEW_DECISIONS = {
    # (source_system, source_key): (iso3 or None, note)
    ("usda_psd", "CONGO KINSHASA"):    ("COD", "DR Congo. Fuzzy suggested COG (Congo-Brazzaville) at 90 - rejected."),
    ("usda_psd", "TANZANIA"):          ("TZA", "United Republic. Fuzzy suggested TZ1 (Tanganyika, historical) at 90 - rejected."),
    ("usda_psd", "KOREA SOUTH"):       ("KOR", "Republic of Korea. Fuzzy best guess was South Sudan (86) - rejected."),
    ("usda_psd", "CONGO BRAZZAVILLE"): ("COG", "Republic of the Congo. Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "COTE DIVOIRE"):      ("CIV", "Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "IRAN"):              ("IRN", "Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "LAOS"):              ("LAO", "Lao PDR. Fuzzy scored only 77 - confirmed manually."),
    ("usda_psd", "NORTH MACEDONIA"):   ("MKD", "Spine uses pre-2019 name (FYROM). Confirmed."),
    ("usda_psd", "RUSSIA"):            ("RUS", "Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "TAIWAN"):            ("TWN", "Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "VENEZUELA"):         ("VEN", "Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "VIETNAM"):           ("VNM", "Fuzzy suggestion correct - confirmed."),
    ("usda_psd", "YEMEN SANAA"):       ("YEM", "North Yemen 1960-1990; PSD 'Yemen' covers 1991+. Ranges verified non-overlapping -> both map to YEM, stitching one continuous series."),
    ("usda_psd", "EUROPEAN UNION"):    (None,  "Political/economic aggregate, not a country - excluded."),
    ("worldbank", "CHI"):              ("CHA", "Channel Islands: spine uses non-standard code CHA. Confirmed."),
    ("worldbank", "XKX"):              ("KOS", "Kosovo: spine uses non-standard code KOS. Confirmed."),
    ("worldbank", "CUW"):              (None,  "Curacao absent from spine - quarantine until spine is extended."),
    ("worldbank", "FSM"):              (None,  "Micronesia absent from spine - quarantine."),
    ("worldbank", "MAF"):              (None,  "St. Martin (French part) absent from spine - quarantine."),
    ("worldbank", "SXM"):              (None,  "Sint Maarten (Dutch part) absent from spine - quarantine."),
    ("worldbank", "INX"):              (None,  "WB 'Not classified' placeholder - excluded."),
}

for (sys_, key), (iso3, note) in REVIEW_DECISIONS.items():
    m = (crosswalk["source_system"] == sys_) & (crosswalk["source_key"] == key)
    if not m.any():
        raise KeyError(f"Review decision targets unknown row: {sys_}/{key}")
    crosswalk.loc[m, ["iso3", "status", "reviewer_note", "method"]] = [
        iso3, "approved" if iso3 else "excluded", note, "manual_review",
    ]

# %% ---------------------------------------------------------------
# Validate & write the artifact
# ------------------------------------------------------------------
pending = crosswalk[crosswalk["status"] == "pending_review"]
assert pending.empty, f"Unreviewed mappings remain:\n{pending}"
approved = crosswalk[crosswalk["status"] == "approved"]
assert approved["iso3"].isin(SPINE_ISO3).all(), "Approved iso3 not in spine!"
assert not approved.duplicated(["source_system", "source_key"]).any(), "Duplicate keys!"

out = REF / "country_crosswalk.csv"
crosswalk.sort_values(["source_system", "source_key"]).to_csv(out, index=False)
print(f"crosswalk -> {out}")
print(crosswalk.groupby(["source_system", "status"]).size())