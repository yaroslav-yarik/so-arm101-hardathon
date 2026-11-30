"""Import the stand's profiles into an installed LeLab."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from lelab.utils.config import (
    FOLLOWER_CONFIG_PATH,
    LEADER_CONFIG_PATH,
    get_robot_record,
    is_robot_record_clean,
    save_robot_record,
)

ROOT = Path(__file__).resolve().parent
USB = "/dev/serial/by-id/usb-1a86_USB_Single_Serial_{}-if00"
ARMS = {
    "black": ("5B41532578", "black_leader.json"),
    "white": ("5B79081423", "white_follower.json"),
}
PROFILES = (
    ("Белая → чёрная", "white", "black"),
    ("Чёрная → белая", "black", "white"),
)


def install_calibrations():
    for color, (serial, filename) in ARMS.items():
        origin = ROOT / "calibration" / filename
        for folder in (LEADER_CONFIG_PATH, FOLLOWER_CONFIG_PATH):
            destination = Path(folder) / f"mephi-{color}-{serial}.json"
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                with NamedTemporaryFile(dir=destination.parent) as temporary:
                    temporary.write(origin.read_bytes())
                    temporary.flush()
                    try:
                        # Publish the complete file without replacing a concurrent calibration.
                        destination.hardlink_to(temporary.name)
                    except FileExistsError:
                        pass
            try:
                json.loads(destination.read_bytes())
            except (OSError, ValueError) as error:
                raise RuntimeError(f"Не удалось прочитать калибровку: {destination}") from error


def main():
    install_calibrations()
    for name, leader, follower in PROFILES:
        record = get_robot_record(name)
        if record is None:
            leader_serial = ARMS[leader][0]
            follower_serial = ARMS[follower][0]
            record = {
                "leader_port": USB.format(leader_serial),
                "follower_port": USB.format(follower_serial),
                "leader_config": f"mephi-{leader}-{leader_serial}.json",
                "follower_config": f"mephi-{follower}-{follower_serial}.json",
            }
            if not save_robot_record(name, record):
                raise RuntimeError(f"Не удалось создать профиль «{name}».")
        if not is_robot_record_clean(record):
            raise RuntimeError(f"Профиль «{name}» существует, но LeLab не находит его калибровку.")
        print(f"Профиль готов: {name}")


if __name__ == "__main__":
    main()
