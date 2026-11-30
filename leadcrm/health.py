"""Live system health  RAM / CPU / disk, for the dashboard.
"""
import os

try:
    import psutil
    _PSUTIL = True

    psutil.cpu_percent(interval=None)
except Exception:  
    psutil = None
    _PSUTIL = False


def get_health():
    """Returns {cpu_percent, ram{total_mb, used_mb, percent},
    disk{total_mb, used_mb, percent}, app_rss_mb} or None fields."""
    if not _PSUTIL:
        return {"cpu_percent": None, "ram": None, "disk": None,
                "app_rss_mb": None}
    try:
        vm = psutil.virtual_memory()
        du = psutil.disk_usage("/")
        proc = psutil.Process(os.getpid())
        return {
            "cpu_percent": round(psutil.cpu_percent(interval=None) or 0, 1),
            "ram": {
                "total_mb": round(vm.total / 1024 / 1024),
                "used_mb": round(vm.used / 1024 / 1024),
                "percent": round(vm.percent, 1),
            },
            "disk": {
                "total_mb": round(du.total / 1024 / 1024),
                "used_mb": round(du.used / 1024 / 1024),
                "percent": round(du.percent, 1),
            },
            "app_rss_mb": round(proc.memory_info().rss / 1024 / 1024, 1),
        }
    except Exception: 
        return {"cpu_percent": None, "ram": None, "disk": None,
                "app_rss_mb": None}
