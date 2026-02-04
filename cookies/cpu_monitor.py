"""
CPU load monitoring and management
"""
import psutil
from loguru import logger
from config import settings
import time


class CPUMonitor:
    """Monitor and manage CPU usage"""
    
    @staticmethod
    def get_cpu_percent(interval: float = 1.0) -> float:
        """Get current CPU usage percentage"""
        return psutil.cpu_percent(interval=interval)
    
    @staticmethod
    def can_add_task() -> bool:
        """Check if we can add a new task based on CPU threshold"""
        cpu_usage = CPUMonitor.get_cpu_percent()
        can_add = cpu_usage < settings.MIN_CPU_THRESHOLD
        
        if not can_add:
            logger.warning(f"Cannot add new task. CPU usage: {cpu_usage}% (threshold: {settings.MIN_CPU_THRESHOLD}%)")
        
        return can_add
    
    @staticmethod
    def should_throttle() -> bool:
        """Check if we should throttle processing"""
        cpu_usage = CPUMonitor.get_cpu_percent()
        should_throttle = cpu_usage >= settings.MAX_CPU_THRESHOLD
        
        if should_throttle:
            logger.warning(f"CPU throttling triggered. CPU usage: {cpu_usage}% (threshold: {settings.MAX_CPU_THRESHOLD}%)")
        
        return should_throttle
    
    @staticmethod
    def wait_for_cpu_availability(max_wait: int = 300, check_interval: int = 5):
        """Wait until CPU is available for processing"""
        start_time = time.time()
        
        while time.time() - start_time < max_wait:
            if not CPUMonitor.should_throttle():
                return True
            
            logger.info(f"Waiting for CPU availability... Current: {CPUMonitor.get_cpu_percent()}%")
            time.sleep(check_interval)
        
        logger.error(f"CPU availability timeout after {max_wait}s")
        return False
    
    @staticmethod
    def get_system_stats() -> dict:
        """Get comprehensive system statistics"""
        cpu_percent = psutil.cpu_percent(interval=1)
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage('/')
        
        return {
            "cpu_percent": cpu_percent,
            "memory_percent": memory.percent,
            "memory_available_gb": memory.available / (1024**3),
            "disk_percent": disk.percent,
            "disk_free_gb": disk.free / (1024**3),
            "cpu_count": psutil.cpu_count(),
            "load_average": psutil.getloadavg() if hasattr(psutil, 'getloadavg') else None
        }
    
    @staticmethod
    def log_system_stats():
        """Log current system statistics"""
        stats = CPUMonitor.get_system_stats()
        logger.info(f"System Stats - CPU: {stats['cpu_percent']}%, Memory: {stats['memory_percent']}%, Disk: {stats['disk_percent']}%")
        return stats