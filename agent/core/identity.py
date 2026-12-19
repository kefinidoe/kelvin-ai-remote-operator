import platform
import socket
import sys


APP_NAME = "Kelvin AI Remote Operator"
APP_VERSION = "0.1.0"


def get_device_identity() -> dict:
    """Return basic information identifying the computer."""

    return {
        "application": APP_NAME,
        "version": APP_VERSION,
        "device_name": socket.gethostname(),
        "operating_system": platform.system(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
    }
