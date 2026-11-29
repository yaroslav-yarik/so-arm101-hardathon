"""Follow the black elbow with the white elbow from their current positions."""

import argparse
from pathlib import Path
from time import monotonic, sleep

from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("leader_port")
    parser.add_argument("follower_port")
    parser.add_argument("calibration_dir", type=Path)
    parser.add_argument("--seconds", type=float)
    args = parser.parse_args()

    leader = SO101Leader(
        SO101LeaderConfig(port=args.leader_port, id="black_leader", calibration_dir=args.calibration_dir)
    )
    follower = SO101Follower(
        SO101FollowerConfig(port=args.follower_port, id="white_follower", calibration_dir=args.calibration_dir)
    )
    joint = "elbow_flex"
    bus = follower.bus
    elbow_enabled = False

    try:
        leader.bus.connect()
        bus.connect()
        if not leader.is_calibrated or not follower.is_calibrated:
            raise RuntimeError("Калибровка не совпадает с контроллерами")

        black_origin = leader.bus.read("Present_Position", joint)
        white_origin = bus.read("Present_Position", joint)
        present_raw = bus.read("Present_Position", joint, normalize=False)
        bus.write("Goal_Position", joint, present_raw, normalize=False)
        if bus.read("Goal_Position", joint, normalize=False) != present_raw:
            raise RuntimeError("Белый локоть не подтвердил стартовую позицию")
        elbow_enabled = True
        bus.enable_torque([joint])
        if bus.read("Torque_Enable", joint) != 1:
            raise RuntimeError("Белый локоть не подтвердил включение тяги")

        command = white_origin
        started = monotonic()
        next_report = started
        white_min = white_max = white_origin
        black_min = black_max = black_origin
        print("Телеуправление локтем включено. Ctrl+C — остановить.", flush=True)
        try:
            while args.seconds is None or monotonic() - started < args.seconds:
                tick = monotonic()
                black = leader.bus.read("Present_Position", joint, num_retry=2)
                white = bus.read("Present_Position", joint, num_retry=2)
                black_min, black_max = min(black_min, black), max(black_max, black)
                white_min, white_max = min(white_min, white), max(white_max, white)
                wanted = white_origin + black - black_origin
                ramped = command + max(-1.5, min(1.5, wanted - command))
                command = white + max(-8.0, min(8.0, ramped - white))
                bus.sync_write("Goal_Position", {joint: command})
                if tick >= next_report:
                    print(f"Чёрный {black:6.1f}° · белый {white:6.1f}° · цель {command:6.1f}°", flush=True)
                    next_report = tick + 1.0
                sleep(max(0.0, 0.05 - (monotonic() - tick)))
        except KeyboardInterrupt:
            pass
        finally:
            print(f"Размах локтя: чёрный {black_max-black_min:.1f}° · белый {white_max-white_min:.1f}°")
    finally:
        try:
            try:
                if elbow_enabled:
                    bus.disable_torque([joint], num_retry=5)
            finally:
                bus.disconnect(disable_torque=False)
        finally:
            leader.bus.disconnect(disable_torque=False)


if __name__ == "__main__":
    main()
