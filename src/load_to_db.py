# %% [markdown]
# # load_to_db.py -- Stage Ingestion into Supabase PostgreSQL
# Run cell-by-cell in VS Code using Jupyter interactive blocks (# %%)
# Consumes clean CSVs from data/staged/ and pushes them to the cloud.

# %% ---------------------------------------------------------------
# Block 1: Setup SQLAlchemy Engine via Environment Variables
# ------------------------------------------------------------------
import os
from pathlib import Path
import pandas as pd
from sqlalchemy import create_engine, text
from dotenv import load_dotenv

# Find project root and load environment variables from the .env file
ROOT = next(p for p in [Path.cwd(), *Path.cwd().parents] if (p / "data" / "raw").exists())
load_dotenv(ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise ValueError("CRITICAL ERROR: DATABASE_URL not found in environment variables. Check your .env file.")

# Create the database connection engine
engine = create_engine(DATABASE_URL)
print("SQLAlchemy engine successfully initialized.")

# %% ---------------------------------------------------------------
# Block 2: Read Clean Staged CSVs into DataFrames
# ------------------------------------------------------------------
STAGED = ROOT / "data/staged"

df_coffee = pd.read_csv(STAGED / "coffee_psd_clean.csv")
df_pop = pd.read_csv(STAGED / "population_long.csv")
df_merged = pd.read_csv(STAGED / "coffee_population_merged.csv")

print(f"DataFrames loaded successfully from staging.")
print(f"Coffee: {df_coffee.shape} | Population: {df_pop.shape} | Merged: {df_merged.shape}")

# %% ---------------------------------------------------------------
# Block 3: Schema Creation & Idempotency Setup
# ------------------------------------------------------------------
# We create a dedicated schema 'nium_coffee' and drop existing staging tables 
# to guarantee that re-running this pipeline provides fresh data without duplication.
setup_sql = """
CREATE SCHEMA IF NOT EXISTS nium_coffee;

DROP TABLE IF EXISTS nium_coffee.stg_coffee CASCADE;
DROP TABLE IF EXISTS nium_coffee.stg_population CASCADE;
DROP TABLE IF EXISTS nium_coffee.stg_coffee_population_merged CASCADE;
"""

with engine.connect() as conn:
    conn.execute(text(setup_sql))
    conn.commit()
print("Database schema 'nium_coffee' prepared. Old tables dropped successfully.")

# %% ---------------------------------------------------------------
# Block 4: Ingestion via Pandas to_sql
# ------------------------------------------------------------------
print("Beginning ingestion to Supabase cloud database...")

# Ingest dataframes using the correct schema
df_coffee.to_sql("stg_coffee", engine, schema="nium_coffee", if_exists="append", index=False)
print("-> stg_coffee uploaded successfully.")

df_pop.to_sql("stg_population", engine, schema="nium_coffee", if_exists="append", index=False)
print("-> stg_population uploaded successfully.")

df_merged.to_sql("stg_coffee_population_merged", engine, schema="nium_coffee", if_exists="append", index=False)
print("-> stg_coffee_population_merged uploaded successfully.")

print("All tables successfully written to database.")

# %% ---------------------------------------------------------------
# Block 5: QA Ingestion Assertions
# ------------------------------------------------------------------
print("\n--- Running QA Ingestion Assertions ---")

qa_query = """
SELECT 
    (SELECT COUNT(*) FROM nium_coffee.stg_coffee) as coffee_count,
    (SELECT COUNT(*) FROM nium_coffee.stg_population) as pop_count,
    (SELECT COUNT(*) FROM nium_coffee.stg_coffee_population_merged) as merged_count;
"""

with engine.connect() as conn:
    result = conn.execute(text(qa_query)).fetchone()
    
print(f"Supabase Verified Record Counts:")
print(f" - nium_coffee.stg_coffee: {result[0]} rows")
print(f" - nium_coffee.stg_population: {result[1]} rows")
print(f" - nium_coffee.stg_coffee_population_merged: {result[2]} rows")

if result[0] > 0 and result[1] > 0 and result[2] > 0:
    print("\n[QA SUCCESS]: Ingestion validated. Row counts are greater than zero.")
else:
    print("\n[QA WARNING]: Ingestion failed validation. One or more tables are empty.")