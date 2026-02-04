#!/usr/bin/env python3
"""
create_sample_data_sql.py

Alternative script untuk create sample data dengan SQL direct insert.
Bypass API validation — useful untuk testing tanpa admin key.

Requirements:
    pip install psycopg2-binary

Usage:
    python3 create_sample_data_sql.py --users 5 --points 100 --jobs 3
"""

import argparse
import sys
import psycopg2
from datetime import datetime

# Sample YouTube URLs
SAMPLE_VIDEOS = [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://www.youtube.com/watch?v=jNQXAC9IVRw",
    "https://www.youtube.com/watch?v=9bZkp7q19f0",
    "https://www.youtube.com/watch?v=kJQP7kiw5Fk",
]


def get_db_connection(db_url: str):
    """Connect to PostgreSQL database."""
    try:
        conn = psycopg2.connect(db_url)
        return conn
    except Exception as e:
        print(f"❌ Database connection failed: {e}")
        print(f"   Make sure PostgreSQL is running and DATABASE_URL is correct")
        sys.exit(1)


def create_user(conn, deviceid: str, points: int) -> int:
    """Create user dengan initial points."""
    cursor = conn.cursor()
    
    try:
        # Check if user exists
        cursor.execute(
            "SELECT id, points FROM users WHERE deviceid = %s",
            (deviceid,)
        )
        existing = cursor.fetchone()
        
        if existing:
            user_id, current_points = existing
            print(f"    ℹ User exists (ID: {user_id}), updating points: {current_points} → {current_points + points}")
            
            # Update points
            cursor.execute(
                "UPDATE users SET points = points + %s WHERE id = %s RETURNING points",
                (points, user_id)
            )
            new_points = cursor.fetchone()[0]
            
            # Add ledger entry
            cursor.execute(
                """INSERT INTO points_ledger (user_id, points_type, amount, balance_after, created_at)
                   VALUES (%s, 'topup', %s, %s, NOW())""",
                (user_id, points, new_points)
            )
            
            conn.commit()
            return user_id
        
        # Create new user
        cursor.execute(
            """INSERT INTO users (deviceid, points, token_version, created_date)
               VALUES (%s, %s, 0, NOW())
               RETURNING id""",
            (deviceid, points)
        )
        user_id = cursor.fetchone()[0]
        
        # Add ledger entry for initial points
        cursor.execute(
            """INSERT INTO points_ledger (user_id, points_type, amount, balance_after, created_at)
               VALUES (%s, 'topup', %s, %s, NOW())""",
            (user_id, points, points)
        )
        
        conn.commit()
        print(f"    ✓ User created: ID={user_id}, Balance={points} points")
        return user_id
        
    except Exception as e:
        conn.rollback()
        print(f"    ✗ Failed to create user: {e}")
        return None
    finally:
        cursor.close()


def create_job(conn, user_id: int, video_url: str) -> int:
    """Create job untuk user."""
    cursor = conn.cursor()
    
    try:
        # Check user has enough points
        cursor.execute("SELECT points FROM users WHERE id = %s", (user_id,))
        current_points = cursor.fetchone()[0]
        
        if current_points < 2:
            print(f"      ✗ Insufficient points: {current_points} (need 2)")
            return None
        
        # Deduct points
        cursor.execute(
            "UPDATE users SET points = points - 2 WHERE id = %s RETURNING points",
            (user_id,)
        )
        new_balance = cursor.fetchone()[0]
        
        # Create job
        cursor.execute(
            """INSERT INTO jobs (
                user_id, status, refund_status, points_used,
                video_source_type, video_source_url, created_at
            ) VALUES (
                %s, 'pending', 'none', 2,
                'youtube', %s, NOW()
            ) RETURNING id""",
            (user_id, video_url)
        )
        job_id = cursor.fetchone()[0]
        
        # Add ledger entry
        cursor.execute(
            """INSERT INTO points_ledger (
                user_id, points_type, amount, balance_after, job_id, created_at
            ) VALUES (
                %s, 'job_creation', -2, %s, %s, NOW()
            )""",
            (user_id, new_balance, job_id)
        )
        
        conn.commit()
        print(f"      ✓ Job created: ID={job_id}, URL={video_url[:50]}...")
        return job_id
        
    except Exception as e:
        conn.rollback()
        print(f"      ✗ Failed to create job: {e}")
        return None
    finally:
        cursor.close()


def main():
    parser = argparse.ArgumentParser(description="Create sample data via SQL")
    parser.add_argument("--users", type=int, default=3, help="Number of test users")
    parser.add_argument("--points", type=int, default=50, help="Initial points per user")
    parser.add_argument("--jobs", type=int, default=2, help="Number of jobs per user")
    parser.add_argument("--db-url", type=str, help="Database URL (atau set DATABASE_URL env)")
    
    args = parser.parse_args()
    
    # Get database URL
    import os
    db_url = args.db_url or os.getenv("DATABASE_URL")
    if not db_url:
        print("❌ ERROR: Database URL required!")
        print("   Set via: --db-url postgresql://user:pass@localhost/dbname")
        print("   Or env:  export DATABASE_URL=...")
        sys.exit(1)
    
    print(f"🔌 Connecting to database...")
    conn = get_db_connection(db_url)
    print(f"   ✓ Connected")
    
    print(f"\n{'='*60}")
    print(f"CREATE SAMPLE DATA (SQL Direct)")
    print(f"{'='*60}")
    print(f"Users:  {args.users}")
    print(f"Points: {args.points} per user")
    print(f"Jobs:   {args.jobs} per user")
    print(f"Total jobs: {args.users * args.jobs}")
    print(f"{'='*60}\n")
    
    created_users = []
    created_jobs = []
    
    # Create users and jobs
    for i in range(1, args.users + 1):
        deviceid = f"test-device-sql-{i:03d}"
        print(f"[{i}/{args.users}] Creating user: {deviceid}")
        
        user_id = create_user(conn, deviceid, args.points)
        if user_id:
            created_users.append(user_id)
            
            # Create jobs
            print(f"    Creating {args.jobs} jobs...")
            for j in range(args.jobs):
                video_url = SAMPLE_VIDEOS[j % len(SAMPLE_VIDEOS)]
                job_id = create_job(conn, user_id, video_url)
                if job_id:
                    created_jobs.append(job_id)
    
    # Close connection
    conn.close()
    
    # Summary
    print(f"\n{'='*60}")
    print(f"SUMMARY")
    print(f"{'='*60}")
    print(f"✓ Users created/updated: {len(created_users)}")
    print(f"✓ Jobs created:          {len(created_jobs)}")
    print(f"✓ Total points spent:    {len(created_jobs) * 2}")
    
    if created_jobs:
        print(f"\n📊 Monitor jobs:")
        print(f"   SELECT id, status, video_source_url FROM jobs")
        print(f"   WHERE id IN ({','.join(map(str, created_jobs[:5]))});")
    
    print(f"\n💡 Check data:")
    print(f"   SELECT * FROM users WHERE deviceid LIKE 'test-device-sql-%';")
    print(f"   SELECT * FROM jobs ORDER BY created_at DESC LIMIT 10;")
    print(f"\n{'='*60}")


if __name__ == "__main__":
    main()