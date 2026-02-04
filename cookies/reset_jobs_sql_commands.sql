-- ============================================================================
-- QUICK SQL COMMANDS - Reset Failed/Crashed Jobs
-- ============================================================================

-- ============================================================================
-- 1. CHECK CURRENT STATUS
-- ============================================================================

-- Count jobs by status
SELECT status, COUNT(*) as count 
FROM jobs 
GROUP BY status 
ORDER BY status;

-- List failed/crashed jobs with details
SELECT 
    id,
    status,
    LEFT(video_source_url, 60) as video,
    LEFT(error_message, 80) as error,
    created_at,
    started_at,
    completed_at
FROM jobs 
WHERE status IN ('failed', 'crashed')
ORDER BY id;


-- ============================================================================
-- 2. RESET ALL FAILED/CRASHED JOBS TO PENDING
-- ============================================================================

-- Reset all failed jobs
UPDATE jobs 
SET 
    status = 'pending',
    started_at = NULL,
    completed_at = NULL,
    error_message = NULL
WHERE status = 'failed';

-- Reset all crashed jobs
UPDATE jobs 
SET 
    status = 'pending',
    started_at = NULL,
    completed_at = NULL,
    error_message = NULL
WHERE status = 'crashed';

-- Reset both failed and crashed in one query
UPDATE jobs 
SET 
    status = 'pending',
    started_at = NULL,
    completed_at = NULL,
    error_message = NULL
WHERE status IN ('failed', 'crashed')
RETURNING id, status;


-- ============================================================================
-- 3. RESET SPECIFIC JOBS BY ID
-- ============================================================================

-- Reset single job
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE id = 1;

-- Reset multiple specific jobs
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE id IN (1, 2, 3, 5, 7);

-- Reset jobs by ID range
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE id BETWEEN 10 AND 20 
  AND status IN ('failed', 'crashed');


-- ============================================================================
-- 4. RESET STUCK PROCESSING JOBS
-- ============================================================================

-- Find jobs stuck in processing for > 1 hour
SELECT 
    id, 
    status, 
    started_at,
    NOW() - started_at as processing_time
FROM jobs 
WHERE status = 'processing' 
  AND started_at < NOW() - INTERVAL '1 hour';

-- Reset stuck processing jobs
UPDATE jobs 
SET 
    status = 'pending',
    started_at = NULL,
    error_message = 'Reset: Stuck in processing'
WHERE status = 'processing' 
  AND started_at < NOW() - INTERVAL '1 hour';


-- ============================================================================
-- 5. RESET JOBS BY ERROR TYPE
-- ============================================================================

-- Find jobs with specific error
SELECT id, error_message 
FROM jobs 
WHERE error_message ILIKE '%youtube%rate limit%';

-- Reset jobs with YouTube rate limit errors
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE error_message ILIKE '%rate limit%';

-- Reset jobs with API key errors
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE error_message ILIKE '%api%key%';


-- ============================================================================
-- 6. RESET OLD FAILED JOBS (> 24 hours ago)
-- ============================================================================

-- Find old failed jobs
SELECT 
    id, 
    status, 
    completed_at,
    NOW() - completed_at as failed_ago
FROM jobs 
WHERE status IN ('failed', 'crashed')
  AND completed_at < NOW() - INTERVAL '24 hours';

-- Reset old failed jobs
UPDATE jobs 
SET status = 'pending', started_at = NULL, completed_at = NULL, error_message = NULL 
WHERE status IN ('failed', 'crashed')
  AND completed_at < NOW() - INTERVAL '24 hours';


-- ============================================================================
-- 7. RESET WITH PRIORITY (by created_at)
-- ============================================================================

-- Reset oldest failed jobs first (limit 10)
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE id IN (
    SELECT id FROM jobs 
    WHERE status IN ('failed', 'crashed')
    ORDER BY created_at ASC 
    LIMIT 10
)
RETURNING id, created_at;

-- Reset newest failed jobs first (limit 10)
UPDATE jobs 
SET status = 'pending', started_at = NULL, error_message = NULL 
WHERE id IN (
    SELECT id FROM jobs 
    WHERE status IN ('failed', 'crashed')
    ORDER BY created_at DESC 
    LIMIT 10
)
RETURNING id, created_at;


-- ============================================================================
-- 8. VERIFICATION AFTER RESET
-- ============================================================================

-- Check updated status distribution
SELECT status, COUNT(*) as count 
FROM jobs 
GROUP BY status 
ORDER BY status;

-- Check pending jobs ready to process
SELECT 
    id,
    LEFT(video_source_url, 60) as video,
    created_at
FROM jobs 
WHERE status = 'pending'
ORDER BY created_at;

-- Check points balance (make sure users have enough)
SELECT 
    u.deviceid,
    u.points,
    COUNT(j.id) as pending_jobs
FROM users u
LEFT JOIN jobs j ON u.id = j.user_id AND j.status = 'pending'
GROUP BY u.id
HAVING COUNT(j.id) > 0;


-- ============================================================================
-- 9. BATCH RESET WITH TRANSACTION
-- ============================================================================

BEGIN;

-- Show what will be reset
SELECT id, status, error_message 
FROM jobs 
WHERE status IN ('failed', 'crashed')
ORDER BY id;

-- Reset
UPDATE jobs 
SET status = 'pending', started_at = NULL, completed_at = NULL, error_message = NULL 
WHERE status IN ('failed', 'crashed');

-- Check result
SELECT status, COUNT(*) FROM jobs GROUP BY status;

-- If looks good, commit. Otherwise rollback.
COMMIT;
-- ROLLBACK;


-- ============================================================================
-- 10. CLEANUP BAD DATA (OPTIONAL - USE WITH CAUTION)
-- ============================================================================

-- Delete failed jobs older than 7 days (free up space)
DELETE FROM jobs 
WHERE status = 'failed' 
  AND completed_at < NOW() - INTERVAL '7 days'
RETURNING id;

-- Delete jobs with no user (orphaned)
DELETE FROM jobs 
WHERE user_id NOT IN (SELECT id FROM users)
RETURNING id;


-- ============================================================================
-- END OF QUICK COMMANDS
-- ============================================================================
