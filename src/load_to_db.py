# load_to_db.py -- stage ingestion into PostgreSQL.
# Consumes clean CSVs from data/staged/ and loads them into the database.

# Setup SQLAlchemy engine from environment variables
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

# Read clean staged CSVs into DataFrames
STAGED = ROOT / "data/staged"

df_coffee = pd.read_csv(STAGED / "coffee_psd_clean.csv")
df_pop = pd.read_csv(STAGED / "population_long.csv")
df_merged = pd.read_csv(STAGED / "coffee_population_merged.csv")

print(f"DataFrames loaded successfully from staging.")
print(f"Coffee: {df_coffee.shape} | Population: {df_pop.shape} | Merged: {df_merged.shape}")

# Schema creation & idempotency setup.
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

# Ingestion via pandas to_sql
print("Beginning ingestion to the database...")

df_coffee.to_sql("stg_coffee", engine, schema="nium_coffee", if_exists="append", index=False)
print("-> stg_coffee uploaded successfully.")

df_pop.to_sql("stg_population", engine, schema="nium_coffee", if_exists="append", index=False)
print("-> stg_population uploaded successfully.")

df_merged.to_sql("stg_coffee_population_merged", engine, schema="nium_coffee", if_exists="append", index=False)
print("-> stg_coffee_population_merged uploaded successfully.")

print("All tables successfully written to database.")

# Verify record counts after load
print("\n--- Verifying record counts ---")

count_query = """
SELECT
    (SELECT COUNT(*) FROM nium_coffee.stg_coffee) as coffee_count,
    (SELECT COUNT(*) FROM nium_coffee.stg_population) as pop_count,
    (SELECT COUNT(*) FROM nium_coffee.stg_coffee_population_merged) as merged_count;
"""

with engine.connect() as conn:
    result = conn.execute(text(count_query)).fetchone()

print(f"Verified record counts:")
print(f" - nium_coffee.stg_coffee: {result[0]} rows")
print(f" - nium_coffee.stg_population: {result[1]} rows")
print(f" - nium_coffee.stg_coffee_population_merged: {result[2]} rows")

if result[0] > 0 and result[1] > 0 and result[2] > 0:
    print("\n[OK]: Load validated. All tables have rows.")
else:
    print("\n[WARNING]: Load validation failed. One or more tables are empty.")