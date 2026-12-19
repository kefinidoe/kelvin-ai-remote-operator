import platform
import psutil


def get_system_information() -> dict:
    """Collect basic computer health information."""

    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")

    return {
        "processor": platform.processor(),
        "cpu_usage_percent": psutil.cpu_percent(interval=0.2),
        "memory": {
            "total_gb": round(memory.total / (1024 ** 3), 2),
            "available_gb": round(memory.available / (1024 ** 3), 2),
            "usage_percent": memory.percent,
        },
        "disk": {
            "total_gb": round(disk.total / (1024 ** 3), 2),
            "free_gb": round(disk.free / (1024 ** 3), 2),
            "usage_percent": disk.percent,
        },
        "battery": get_battery_information(),
    }


def get_battery_information() -> dict | None:
    """Return battery information when available."""

    battery = psutil.sensors_battery()

    if battery is None:
        return None

    return {
        "percentage": battery.percent,
        "plugged_in": battery.power_plugged,
    }
