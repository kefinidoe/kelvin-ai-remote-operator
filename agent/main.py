from pprint import pprint

from agent.core.identity import get_device_identity
from agent.core.logger import get_logger
from agent.tools.system_info import get_system_information


logger = get_logger()


def main():
    logger.info("Kelvin AI Remote Operator is starting.")

    print("\n=== KELVIN AI REMOTE OPERATOR ===")

    print("\n--- DEVICE IDENTITY ---")
    pprint(get_device_identity())

    print("\n--- SYSTEM INFORMATION ---")
    pprint(get_system_information())

    logger.info("Initial system diagnostics completed.")


if __name__ == "__main__":
    main()
