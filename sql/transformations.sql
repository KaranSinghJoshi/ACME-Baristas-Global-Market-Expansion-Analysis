-- ==============================================================================
-- PostgreSQL Star Schema & Analytical View Transformations
-- ==============================================================================
-- INPUT
--   nium_coffee.stg_coffee_population_merged  — the single staging table loaded
--   by src/load_to_db.py. One row per (ISO3, MARKET_YEAR); coffee attributes
--   pivoted wide, joined to World Bank population on the composite key. Country
--   identity was already resolved to ISO-3 upstream via the reviewed crosswalk,
--   so the star schema below can trust ISO3 as a clean primary key.
--
-- DESIGN: classic Kimball star schema, expressed as VIEWS (not materialised
-- tables) so the whole analytical layer is:
--   * idempotent      — CREATE OR REPLACE re-runs safely, no DROP/rebuild;
--   * always fresh     — a re-load of staging is instantly reflected;
--   * zero-copy        — no duplicated storage over the staging table.
-- (At this data volume — thousands of rows — view overhead is irrelevant; if it
-- grew we would swap vw_market_analysis to a MATERIALIZED VIEW. See README.)
--
-- GRAIN
--   dim_location        : one row per country            (the "who")
--   dim_date            : one row per year                (the "when")
--   fct_coffee_metrics  : one row per country-year        (the facts)
--   vw_market_analysis  : fact grain + derived analytics  (what the app reads)
--
-- UNITS: all USDA PSD volumes are in THOUSANDS of 60-KG bags. Kilograms =
-- value * 1000 * 60. This matters for per-capita below and is the one place a
-- unit slip silently corrupts every downstream metric.
-- ==============================================================================

-- 1. dim_location — country dimension. DISTINCT collapses the many country-year
--    staging rows down to one row per ISO-3 code + display name.
CREATE OR REPLACE VIEW nium_coffee.dim_location AS
SELECT DISTINCT
    "ISO3" AS iso3,
    "COUNTRY" AS country_name
FROM nium_coffee.stg_coffee_population_merged;

-- 2. dim_date — trivial time dimension (year only, since the PSD grain is
--    annual "market years"). Kept as a separate dimension for star-schema
--    completeness and so future time attributes (decade, is_projection, ...)
--    have a home without touching the fact.
CREATE OR REPLACE VIEW nium_coffee.dim_date AS
SELECT DISTINCT
    "MARKET_YEAR" AS year
FROM nium_coffee.stg_coffee_population_merged;

-- 3. fct_coffee_metrics — the fact table: additive measures at the
--    (country, year) grain. Columns are renamed from the wide staging headers
--    to clean, lower-case analytical names. Only the measures actually used by
--    the analysis are surfaced (production, consumption, trade flows); the
--    staging table retains the full set if more are needed later.
CREATE OR REPLACE VIEW nium_coffee.fct_coffee_metrics AS
SELECT
    "ISO3" AS iso3,
    "MARKET_YEAR" AS year,
    "POPULATION" AS population,
    "PRODUCTION" AS production,
    "DOMESTIC_CONSUMPTION" AS consumption,
    "BEAN_EXPORTS" AS bean_exports,
    "BEAN_IMPORTS" AS bean_imports
FROM nium_coffee.stg_coffee_population_merged;

-- 4. vw_market_analysis — the presentation view the dashboard queries. It joins
--    the fact to dim_location and layers on the three derived metrics that map
--    directly to the business questions:
--      per_capita_consumption_kg  -> Q1 "headroom" (saturated vs room to grow)
--      yoy_growth_rate_pct        -> Q2 "momentum" (is demand expanding?)
--      is_net_importer            -> Q3 "supply risk" (imports its coffee?)
--    The CTE isolates the window function (LAG) so the outer query can reference
--    prev_year_consumption cleanly when computing YoY.
CREATE OR REPLACE VIEW nium_coffee.vw_market_analysis AS
WITH metrics AS (
    SELECT
        f.iso3,
        l.country_name,
        f.year,
        f.population,
        f.production,
        f.consumption,
        -- Per-capita in real kg/person/year. consumption is in thousands of
        -- 60-KG bags, so kg = consumption * 1000 * 60 = consumption * 60000.
        -- NULLIF(...,0) makes a zero/missing population yield NULL instead of a
        -- division error, so the row survives with a NULL per-capita.
        (f.consumption * 60000.0) / NULLIF(f.population, 0) AS per_capita_consumption_kg,
        -- Prior year's consumption for the SAME country, ordered by year — the
        -- input to the YoY calculation. PARTITION BY iso3 keeps each country's
        -- series independent (no bleed across borders at year boundaries).
        LAG(f.consumption) OVER (PARTITION BY f.iso3 ORDER BY f.year) AS prev_year_consumption
    FROM nium_coffee.fct_coffee_metrics f
    JOIN nium_coffee.dim_location l ON f.iso3 = l.iso3
)
SELECT
    iso3,
    country_name,
    year,
    population,
    production,
    consumption,
    per_capita_consumption_kg,
    -- Year-over-year consumption growth %. Guarded so the first year of a
    -- series (prev = NULL) and any zero-base year return NULL rather than a
    -- divide-by-zero or a meaningless "infinite %" spike.
    CASE
        WHEN prev_year_consumption > 0 THEN
            ((consumption - prev_year_consumption) / prev_year_consumption) * 100
        ELSE NULL
    END AS yoy_growth_rate_pct,
    -- Supply-chain risk flag: a market that consumes more than it produces must
    -- import the balance, and is therefore exposed to global price / export /
    -- logistics shocks. Producers can source locally as a hedge.
    CASE
        WHEN consumption > production THEN TRUE
        ELSE FALSE
    END AS is_net_importer
FROM metrics;
