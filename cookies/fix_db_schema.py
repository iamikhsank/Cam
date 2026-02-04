import os
import sqlalchemy
from sqlalchemy import text
from database import engine

def fix_schema():
    print("Checking database schema...")
    with engine.connect() as conn:
        # Check if video_cache table exists
        # This is a basic check; stricter checks might use inspect
        try:
            # Attempt to select from the table to see if it exists
            conn.execute(text("SELECT 1 FROM video_cache LIMIT 1"))
            print("Table 'video_cache' exists.")
        except Exception as e:
            print(f"Table 'video_cache' might not exist or error: {e}")
            return

        # Check if video_url column exists
        try:
            conn.execute(text("SELECT video_url FROM video_cache LIMIT 1"))
            print("Column 'video_url' already exists.")
        except Exception:
            print("Column 'video_url' missing. Adding it...")
            try:
                # Add the column. 
                # Note: We cannot easily add NOT NULL without a default value if there are existing rows.
                # models.py says: video_url = Column(Text, nullable=False, unique=True, index=True)
                # We will add it as nullable first, or simply generic Text.
                # Given this is likely a dev environment, we might just drop the table?
                # User prompted "demo run", suggesting we want to preserve data if possible, but "fixing cache errors" implies the cache might be broken.
                # Let's try to add the column.
                
                # We'll assume Postgres or SQLite.
                # For SQLite, ADD COLUMN is limited. For Postgres it's fine.
                
                # Let's try a safe approach: Add column, then try to add index.
                conn.execute(text("ALTER TABLE video_cache ADD COLUMN video_url TEXT"))
                conn.commit()
                print("Added 'video_url' column.")
                
                try:
                    conn.execute(text("CREATE UNIQUE INDEX ix_video_cache_video_url ON video_cache (video_url)"))
                    conn.commit()
                    print("Added unique index on 'video_url'.")
                except Exception as index_err:
                    print(f"Warning: Could not create unique index: {index_err}")
                    
            except Exception as e:
                print(f"Failed to add column 'video_url': {e}")
                
if __name__ == "__main__":
    fix_schema()
