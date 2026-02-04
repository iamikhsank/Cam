#!/bin/bash
# demo_without_cache.sh
# 
# Menjalankan demo job dengan cache disabled menggunakan Environment Variables.
# Tidak ada modify file source code.

set -e

echo "================================================"
echo "DEMO JOB - CACHE DISABLED"
echo "================================================"
echo ""

# Export env var untuk override config.py
export USE_VIDEO_CACHE=False
export TEMP_STORAGE_PATH="./temp_storage"

echo "✓ USE_VIDEO_CACHE set to False"
echo ""

# Reset job status to PENDING (in case previous run failed)
./venv/bin/python3 -c "from database import get_db_session; from models import Job, JobStatus; 
with get_db_session() as db:
    job = db.query(Job).filter_by(id=2).first()
    if job:
        job.status = JobStatus.PENDING
        db.commit()
        print('Job 2 reset to PENDING')
"

# Run sample job 2
echo "Running sample job id=2..."
./venv/bin/python3 sample_job.py --job-id 2

echo ""
echo "================================================"
echo "✓ Demo completed"
echo "================================================"