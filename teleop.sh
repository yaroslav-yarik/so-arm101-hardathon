#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="$project_dir/.robot-env/venv/bin"
export HF_LEROBOT_HOME="$project_dir/.robot-env/data"
calibration_dir="$HF_LEROBOT_HOME/calibration"
leader_port=/dev/serial/by-id/usb-1a86_USB_Single_Serial_5B41532578-if00
follower_port=/dev/serial/by-id/usb-1a86_USB_Single_Serial_5B79081423-if00

leader_args=(
    --teleop.type=so101_leader
    --teleop.port="$leader_port"
    --teleop.id=black_leader
    --teleop.calibration_dir="$calibration_dir"
)
follower_args=(
    --robot.type=so101_follower
    --robot.port="$follower_port"
    --robot.id=white_follower
    --robot.calibration_dir="$calibration_dir"
)

require_port() {
    local role="$1" port="$2"
    if [[ ! -c "$port" ]]; then
        printf '%s: USB не подключён (%s)\n' "$role" "$port" >&2
        return 1
    fi
    if [[ ! -r "$port" || ! -w "$port" ]]; then
        printf '%s: нет доступа на чтение и запись (%s)\n' "$role" "$port" >&2
        return 1
    fi
}

calibrate_arm() {
    if [[ ! -t 0 ]]; then
        printf '%s\n' 'Калибровку нужно запустить в интерактивном терминале.' >&2
        return 1
    fi
    "$bin_dir/python" /dev/fd/3 "$1" "$2" "$calibration_dir" 3<<'PY'
from pathlib import Path
import sys

from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig

role, port, calibration_dir = sys.argv[1:]
config = {"port": port, "calibration_dir": Path(calibration_dir)}
if role == "leader":
    arm = SO101Leader(SO101LeaderConfig(id="black_leader", **config))
else:
    arm = SO101Follower(SO101FollowerConfig(id="white_follower", **config))

# Connect to the bus directly. The follower's normal connect enables torque.
arm.bus.connect()
try:
    arm.bus.disable_torque()
    previous = arm.bus.read_calibration()
    previous_file = arm.calibration_fpath.read_bytes() if arm.calibration_fpath.exists() else None
    try:
        arm.calibrate()
    except (Exception, KeyboardInterrupt):
        arm.bus.write_calibration(previous)
        if previous_file is None:
            arm.calibration_fpath.unlink(missing_ok=True)
        else:
            arm.calibration_fpath.write_bytes(previous_file)
        raise
finally:
    arm.bus.disconnect(disable_torque=False)
PY
}

case "${1:-}" in
    calibrate-leader)
        require_port 'Чёрная рука' "$leader_port"
        calibrate_arm leader "$leader_port"
        ;;
    calibrate-follower)
        require_port 'Белая рука' "$follower_port"
        calibrate_arm follower "$follower_port"
        ;;
    start-elbow)
        shift
        require_port 'Чёрная рука' "$leader_port"
        require_port 'Белая рука' "$follower_port"
        exec "$bin_dir/python" "$project_dir/teleop_elbow.py" "$leader_port" "$follower_port" "$calibration_dir" "$@"
        ;;
    start)
        shift
        require_port 'Чёрная рука' "$leader_port"
        require_port 'Белая рука' "$follower_port"
        if [[ ! -s "$calibration_dir/black_leader.json" || ! -s "$calibration_dir/white_follower.json" ]]; then
            printf '%s\n' 'Сначала выполни calibrate-leader и calibrate-follower.' >&2
            exit 1
        fi
        # LeRobot enables follower torque during connect. Replace stale goals first.
        "$bin_dir/python" - "$follower_port" "$calibration_dir" <<'PY'
from pathlib import Path
import sys

from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

port, calibration_dir = sys.argv[1:]
arm = SO101Follower(
    SO101FollowerConfig(port=port, id="white_follower", calibration_dir=Path(calibration_dir))
)
arm.bus.connect()
try:
    if not arm.is_calibrated:
        raise SystemExit("Калибровка белой руки не совпадает с настройками моторов.")
    positions = arm.bus.sync_read("Present_Position", normalize=False)
    arm.bus.sync_write("Goal_Position", positions, normalize=False)
    if arm.bus.sync_read("Goal_Position", normalize=False) != positions:
        raise SystemExit("Не удалось записать текущую позу как стартовую цель.")
finally:
    arm.bus.disconnect(disable_torque=False)
PY
        exec "$bin_dir/lerobot-teleoperate" "${leader_args[@]}" "${follower_args[@]}" \
            --fps=30 --robot.max_relative_target=2 "$@"
        ;;
    *)
        printf 'Использование: %s {calibrate-leader|calibrate-follower|start|start-elbow}\n' "$0" >&2
        exit 2
        ;;
esac
