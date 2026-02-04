"""sudo su - cd PythonProjects/AutoClippers && source venv/bin/activate - celery -A celery_app beat -l info / uvicorn main:app --host 0.0.0.0 --port 8000 --workers 2"""

#!/bin/bash
# fix_database.sh - Apply missing migrations to existing database 
# psql postgresql://podcast_user:password123@localhost:5432/podcast_highlights << 'SQL' ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0; SQL
#!/usr/bin/env python3
"""
run_pending_jobs.py

Manually process pending jobs tanpa Celery worker.
Useful untuk development/testing.

Usage:
    python3 run_pending_jobs.py              # Process all pending
    python3 run_pending_jobs.py --limit 3    # Process first 3
    python3 run_pending_jobs.py --job-id 5   # Process specific job
"""

import argparse
import sys
from database import get_db_session
from models import Job, JobStatus
from pipeline import PodcastPipeline as Pipeline
from loguru import logger

def process_job_direct(job_id: int) -> dict:
    """Process single job directly (bypass Celery)."""
    
    logger.info(f"{'='*60}")
    logger.info(f"Processing Job {job_id}")
    logger.info(f"{'='*60}")
    
    try:
        # Verify job exists and is pending
        with get_db_session() as db:
            job = db.query(Job).filter_by(id=job_id).first()
            
            if not job:
                logger.error(f"Job {job_id} not found")
                return {"status": "error", "message": "Job not found"}
            
            if job.status != JobStatus.PENDING:
                logger.warning(f"Job {job_id} is not pending (status: {job.status.value})")
                return {"status": "skipped", "message": f"Job status is {job.status.value}"}
            
            logger.info(f"Video: {job.video_source_url}")
            logger.info(f"Target language: {job.target_language or 'auto'}")
        
        # Run pipeline
        pipeline = Pipeline(job_id=job_id)
        result = pipeline.run()

        # Handle actual pipeline output format
        # Pipeline returns: {"selected_clips": [...], ...}
        selected_clips = result.get("selected_clips", [])
        clips_count = len(selected_clips) if selected_clips else 0

        logger.success(f"✓ Job {job_id} completed successfully")
        logger.info(f"  Clips created: {clips_count}")
        return {"status": "success", "clips": clips_count}
            
    except Exception as e:
        logger.exception(f"✗ Job {job_id} crashed")
        return {"status": "crashed", "error": str(e)}


def process_pending_jobs(limit=None):
    """Process all pending jobs."""
    
    with get_db_session() as db:
        query = db.query(Job).filter_by(status=JobStatus.PENDING).order_by(Job.created_at)
        
        if limit:
            query = query.limit(limit)
        
        pending_jobs = query.all()
        
        if not pending_jobs:
            logger.info("No pending jobs found")
            return
        
        logger.info(f"Found {len(pending_jobs)} pending job(s)")
        
        results = {
            "success": 0,
            "failed": 0,
            "crashed": 0,
            "skipped": 0
        }
        
        for i, job in enumerate(pending_jobs, 1):
            logger.info(f"\n[{i}/{len(pending_jobs)}] Job ID: {job.id}")
            
            result = process_job_direct(job.id)
            
            if result["status"] == "success":
                results["success"] += 1
            elif result["status"] == "failed":
                results["failed"] += 1
            elif result["status"] == "crashed":
                results["crashed"] += 1
            elif result["status"] == "skipped":
                results["skipped"] += 1
        
        # Summary
        logger.info(f"\n{'='*60}")
        logger.info(f"SUMMARY")
        logger.info(f"{'='*60}")
        logger.info(f"✓ Success:  {results['success']}")
        logger.info(f"✗ Failed:   {results['failed']}")
        logger.info(f"⚠ Crashed:  {results['crashed']}")
        logger.info(f"○ Skipped:  {results['skipped']}")
        logger.info(f"{'='*60}")


def main():
    parser = argparse.ArgumentParser(description="Manually process pending jobs")
    parser.add_argument("--limit", type=int, help="Process only first N jobs")
    parser.add_argument("--job-id", type=int, help="Process specific job by ID")
    
    args = parser.parse_args()
    
    if args.job_id:
        # Process single job
        result = process_job_direct(args.job_id)
        sys.exit(0 if result["status"] == "success" else 1)
    else:
        # Process all pending jobs
        process_pending_jobs(limit=args.limit)


if __name__ == "__main__":
    main()