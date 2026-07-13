# ☕ Coffee Consumption Around the World — Nium Case Study

**Submission for the Nium Data Analyst case study.**

This repository builds a clean PostgreSQL data model from three public datasets —
global coffee supply & demand (USDA PSD), world population (World Bank), and ISO
country codes (OpenDataSoft) — transforms them into an analytical star schema, and
presents the findings in a Streamlit dashboard that answers ACME Baristas' three
market-expansion questions.

Thank you for reviewing. The section below maps each requirement in the brief to
exactly where and how it is fulfilled, so you can navigate straight to the evidence.

---

## ✅ How each requirement is met

### Requirement 1 — Build a clean PostgreSQL data model that joins all three sources
The three sources use **different country identifiers**, so joining them reliably is
the crux of the task. It is solved with a deterministic, auditable entity-resolution
approach and then modelled in PostgreSQL:

| What | Where | How it is fulfilled |
|------|-------|---------------------|
| Entity resolution | [`src/build_crosswalk.py`](src/build_crosswalk.py) → [`data/reference/country_crosswalk.csv`](data/reference/country_crosswalk.csv) | Every source identifier is mapped to a single **ISO-3 spine**. Exact matches auto-approve; fuzzy matching is used **only to propose** the rest, which are then manually reviewed and justified. The reviewed map is version-controlled. |
| The join | [`src/clean_and_merge.py`](src/clean_and_merge.py) → [`data/staged/coffee_population_merged.csv`](data/staged/coffee_population_merged.csv) | Joins all three sources **deterministically through the crosswalk** (no fuzzy matching at runtime); unknown identifiers are quarantined to [`data/logs/unmapped_countries.csv`](data/logs/unmapped_countries.csv) rather than guessed. |
| Load into PostgreSQL | [`src/load_to_db.py`](src/load_to_db.py) | Creates the `nium_coffee` schema and staging tables (idempotent), loads the joined data, and verifies row counts. |
| Clean dimensional model | [`sql/transformations.sql`](sql/transformations.sql) | `dim_location`, `dim_date`, `fct_coffee_metrics` — a tidy star schema over the joined data. |

### Requirement 2 — Write SQL transformation queries that produce your analytical tables
All transformation logic is in a single, idempotent (`CREATE OR REPLACE`) file:
**[`sql/transformations.sql`](sql/transformations.sql)**.
- `dim_location`, `dim_date`, `fct_coffee_metrics` — star-schema dimensions and fact.
- **`vw_market_analysis`** — the analytical view the dashboard reads. It derives the
  three metrics that answer the business questions: **per-capita consumption
  (kg/person/yr)**, **year-over-year growth %** (`LAG()` partitioned by country), and a
  **net-importer flag** (consumption > production).

### Requirement 3 — Create a dashboard that addresses the business questions
**[`dashboard/app.py`](dashboard/app.py)** — a Streamlit app with one section per
business question:

| Business question | Where in `app.py` | Approach |
|-------------------|-------------------|----------|
| Which 3 markets would maximise the client base, and why? | Section **“1 · Which 3 markets…”** + `build_scores()` | A toggle between an **opportunity-score model** (market scale + growth + per-capita headroom + proven demand) and the naïve **biggest-by-volume** ranking. |
| Does the data suggest this is a good time to enter? | Section **“2 · Is this a good time…”** | Global year-over-year growth and the long-run consumption trend, plus the fastest-growing markets. |
| What opportunities or risks do you see? | Section **“3 · Opportunities & risks”** + `enrich()` | Net-importer vs producer split and the production − consumption balance for the recommended markets. |

### Requirement 4 — Written reflection
The full written reflection — key design choices, challenges, assumptions, what I would
do with more time, and additional data that would strengthen the work — is provided in
**[`Reflection_Question.txt`](Reflection_Question.txt)** (also linked under
[Reflection](#-reflection) below).

---

## 📦 Submission contents

| Deliverable required by the brief | Provided here |
|-----------------------------------|---------------|
| Python pipeline code | [`src/build_crosswalk.py`](src/build_crosswalk.py), [`src/clean_and_merge.py`](src/clean_and_merge.py), [`src/load_to_db.py`](src/load_to_db.py) |
| SQL transformations as separate `.sql` files | [`sql/transformations.sql`](sql/transformations.sql) |
| Database output (hosted, read-only) | [`reviewer_connection.txt`](reviewer_connection.txt) — see **Database access** below |
| Dashboard | [`dashboard/app.py`](dashboard/app.py) (Streamlit) |
| README with reflection & run instructions | this file |

---

## 🔑 Database access (for review)

A **read-only** connection string to the live hosted PostgreSQL database (Supabase) is
provided in **[`reviewer_connection.txt`](reviewer_connection.txt)**. The role behind
it can `SELECT` from every table and view in the `nium_coffee` schema and cannot modify
anything.

Query it with any PostgreSQL client, for example:
```bash
psql "$(cut -d'"' -f2 reviewer_connection.txt)" -c \
  "SELECT country_name, year, consumption, per_capita_consumption_kg
   FROM nium_coffee.vw_market_analysis
   WHERE year = 2023 ORDER BY consumption DESC LIMIT 5;"
```

Useful objects to explore:
- `nium_coffee.vw_market_analysis` — the analytical view powering the dashboard.
- `nium_coffee.fct_coffee_metrics`, `nium_coffee.dim_location`, `nium_coffee.dim_date` — the star schema.
- `nium_coffee.stg_coffee_population_merged` — the joined staging table.

---

## ▶️ Running the dashboard

```bash
python -m venv venv
# Windows:  .\venv\Scripts\activate
# macOS/Linux:  source venv/bin/activate

pip install -r requirements.txt
streamlit run dashboard/app.py
```

To point the dashboard at the live database, save the line from
[`reviewer_connection.txt`](reviewer_connection.txt) into a file named `.env` in the
project root. If no database is configured or reachable, the dashboard **automatically
falls back to the bundled data snapshot** in [`data/staged/`](data/staged/), so it runs
and renders either way.

*(All headline metrics — per-capita, growth, net-importer — are recomputed in the app
from the base columns, so the figures are identical whether it reads the live database
or the bundled snapshot.)*

---

## 🗂️ Repository structure

```
nium_coffee_pipeline/
├── data/
│   ├── raw/            # The three source datasets (as downloaded) + World Bank metadata
│   ├── reference/      # country_crosswalk.csv — the reviewed entity-resolution map
│   ├── staged/         # Clean, joined outputs of the pipeline (also the dashboard's offline snapshot)
│   └── logs/           # unmapped_countries.csv — quarantined unknown identifiers
├── src/
│   ├── build_crosswalk.py   # Propose + review each source identifier → ISO-3
│   ├── clean_and_merge.py   # Deterministic join of all three sources
│   └── load_to_db.py        # Load the joined data into PostgreSQL (schema nium_coffee)
├── sql/
│   └── transformations.sql  # Star schema + analytical view (PostgreSQL)
├── dashboard/
│   └── app.py               # Streamlit dashboard (three business questions)
├── reviewer_connection.txt  # Read-only hosted database connection string
├── Reflection_Question.txt  # Written answers to the reflection questions
├── requirements.txt
└── README.md
```

*Reproducing the pipeline end-to-end (optional) requires a PostgreSQL instance you can
write to; run `src/build_crosswalk.py` → `src/clean_and_merge.py` → `src/load_to_db.py`,
then apply `sql/transformations.sql`.*

---

## 📊 Business findings

*Coffee volumes follow USDA's unit of “thousand 60-kg bags”. 2024–25 are USDA
projections and are labelled as such; population-based views use the latest year with
population data.*

**1 · Which 3 markets to enter?**
Ranking purely on today's volume returns saturated, flat markets (USA ~4.2 kg/head and
flat, Japan declining, Brazil already a heavy-consuming producer) — a weak basis for a
*new* chain. The opportunity model instead rewards **large population + strong recent
growth + low per-capita consumption (headroom to convert new drinkers)**. Its top
scorers are **China** (1.41 B people, only ~0.25 kg/head, ~+9.6%/yr), **Iran**, and
**India** (1.44 B, ~0.05 kg/head). Applying real-world entry feasibility (e.g.
sanctions, competition), the **recommended actionable trio is China, Indonesia, and the
Philippines** — all large, fast-growing (~6–10%/yr), and far from saturated, with
**Indonesia additionally being a domestic producer** (a built-in supply hedge).

**2 · Is now a good time to enter?**
Yes. Global consumption grew from ~102 M bags (2013) to ~124 M (2023) — roughly
**2%/yr compounded** — reaching ~132 M in 2025. The 2019–20 (COVID) and 2022 dips were
shocks, not a trend reversal; demand rebounded strongly afterwards. Growth is
concentrated in exactly the emerging markets above.

**3 · Opportunities & risks.**
The dominant operational risk is **supply dependency**: the large majority of global
consumption sits in **net-importer** markets exposed to price spikes, export bans, and
climate-driven yield shocks. China, the Philippines, and every mature market import
essentially all their coffee → they require **hedged, multi-origin supplier contracts**.
The hedge: pair importer-market entries with a **producer-market footprint (Indonesia,
Vietnam, Brazil)** so local sourcing insulates ACME from global shocks.

---

## 🧠 Reflection

The full written reflection is in **[`Reflection_Question.txt`](Reflection_Question.txt)**,
which answers each of the brief's reflection questions in detail:

1. Walk us through your key design choices
2. What challenges did you face and how did you overcome them?
3. What assumptions did you make?
4. If you had more time, what would you have done differently?
5. What additional data would have strengthened your insights?
