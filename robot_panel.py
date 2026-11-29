"""Local browser dashboard for the SO-101 pair. Run with the project's LeRobot Python."""

import argparse
import json
import math
import os
import signal
import stat
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
CALIBRATION = ROOT / ".robot-env/data/calibration"
USB = "/dev/serial/by-id/usb-1a86_USB_Single_Serial_{}-if00"
ARMS = {
    "black": ("black_leader", USB.format("5B41532578")),
    "white": ("white_follower", USB.format("5B79081423")),
}
JOINTS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll")
DIRECTIONS = {"black-white": ("black", "white"), "white-black": ("white", "black")}
PERIOD = 0.05
HEARTBEAT_TIMEOUT = 4.0


def available(port):
    try:
        return stat.S_ISCHR(Path(port).stat().st_mode) and os.access(port, os.R_OK | os.W_OK)
    except OSError:
        return False


def make_arm(color, role):
    arm_id, port = ARMS[color]
    if role == "leader":
        from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig

        return SO101Leader(SO101LeaderConfig(port=port, id=arm_id, calibration_dir=CALIBRATION))
    from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

    return SO101Follower(SO101FollowerConfig(port=port, id=arm_id, calibration_dir=CALIBRATION))


def clamp(value, size):
    return max(-size, min(size, value))


class Controller:
    def __init__(self, hardware_allowed=True):
        self.hardware_allowed = hardware_allowed
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.worker = None
        self.state = "idle"
        self.mode = self.direction = self.owner = None
        self.message = None
        self.heartbeat = 0.0
        self.run_id = 0
        self.sequence = 0
        self.samples = deque(maxlen=250)

    def start(self, mode, direction, client):
        if mode not in ("demo", "hardware") or direction not in DIRECTIONS:
            raise ValueError("Выбери режим и направление.")
        if mode == "hardware":
            if not self.hardware_allowed:
                raise ValueError("Панель запущена в режиме демо.")
            unavailable = [color for color, (_, port) in ARMS.items() if not available(port)]
            if unavailable:
                names = ["чёрной" if color == "black" else "белой" for color in unavailable]
                raise ValueError(f"Нет доступа к USB {' и '.join(names)} руки.")
            if any(not (CALIBRATION / f"{arm_id}.json").is_file() for arm_id, _ in ARMS.values()):
                raise ValueError("Отсутствуют файлы калибровки.")
        with self.lock:
            if self.state in ("starting", "running", "stopping"):
                raise RuntimeError("Останови текущий сеанс перед новым запуском.")
            self.mode, self.direction, self.owner = mode, direction, client
            self.heartbeat = monotonic()
            self.state = "starting"
            self.message = None
            self.run_id += 1
            self.samples.clear()
            self.stop_event.clear()
            self.worker = threading.Thread(target=self.run, args=(mode, direction), daemon=True)
            self.worker.start()

    def stop(self):
        with self.lock:
            if self.state in ("starting", "running"):
                self.state = "stopping"
                self.stop_event.set()

    def snapshot(self, client, after):
        with self.lock:
            if self.owner and client == self.owner:
                self.heartbeat = monotonic()
            state = {
                "state": self.state, "mode": self.mode, "direction": self.direction,
                "message": self.message, "run": self.run_id, "sequence": self.sequence,
                "samples": [sample for sample in self.samples if sample["id"] > after],
            }
        state["ports"] = {
            color: self.hardware_allowed and available(port)
            for color, (_, port) in ARMS.items()
        }
        return state

    def append(self, elapsed, lead, follow, target=None):
        def rounded(values):
            return {joint: round(value, 1) for joint, value in values.items()}

        with self.lock:
            self.sequence += 1
            sample = {"id": self.sequence, "t": round(elapsed, 3),
                      "leader": rounded(lead), "follower": rounded(follow)}
            if target is not None:
                sample["target"] = rounded(target)
            self.samples.append(sample)

    def mark_running(self):
        with self.lock:
            if not self.stop_event.is_set():
                self.state = "running"

    def run(self, mode, direction):
        try:
            message = self.demo() if mode == "demo" else self.hardware(direction)
        except Exception as error:
            with self.lock:
                self.state = "error"
                self.message = str(error)
        else:
            with self.lock:
                self.state = "idle"
                self.message = message

    def demo(self):
        self.mark_running()
        started = monotonic()
        while not self.stop_event.is_set():
            elapsed = monotonic() - started
            lead, follow = {}, {}
            for index, joint in enumerate(JOINTS):
                amplitude = (24, 36, 51, 28, 32)[index]
                rate = 0.96 + index * 0.13
                lead[joint] = amplitude * math.sin(elapsed * rate)
                follow[joint] = 0.94 * amplitude * math.sin(max(0.0, elapsed - 0.19) * rate)
            self.append(elapsed, lead, follow)
            self.stop_event.wait(0.1)
        return "Демонстрация остановлена."

    def hardware(self, direction):
        leader_color, follower_color = DIRECTIONS[direction]
        joints = ["elbow_flex"] if direction == "black-white" else list(JOINTS)
        lead = make_arm(leader_color, "leader")
        follow = make_arm(follower_color, "follower")
        bus = follow.bus
        energized = False
        stop_reason = "Телеоперация остановлена. Тяга выключена."
        try:
            lead.bus.connect()
            bus.connect()
            if not lead.is_calibrated or not follow.is_calibrated:
                raise RuntimeError("Калибровка расходится с настройками моторов.")
            if any(lead.bus.sync_read("Torque_Enable", normalize=False).values()):
                raise RuntimeError("На ведущей руке уже включена тяга.")
            if any(bus.sync_read("Torque_Enable", normalize=False).values()):
                raise RuntimeError("На ведомой руке уже включена тяга.")
            if any(bus.sync_read("Operating_Mode", joints, normalize=False).values()):
                raise RuntimeError("Ведомые моторы должны быть в режиме позиции.")
            if self.stop_event.is_set():
                return "Запуск отменён."

            raw_pose = bus.sync_read("Present_Position", joints, normalize=False)
            bus.sync_write("Goal_Position", raw_pose, normalize=False)
            if bus.sync_read("Goal_Position", joints, normalize=False) != raw_pose:
                raise RuntimeError("Ведомая рука не подтвердила стартовую позу.")
            if self.stop_event.is_set():
                return "Запуск отменён."
            energized = True
            bus.enable_torque(joints)
            torque = bus.sync_read("Torque_Enable", normalize=False)
            if not all(torque[joint] == int(joint in joints) for joint in torque):
                raise RuntimeError("Контроллер ведомой руки не подтвердил состояние тяги.")

            lead_origin = lead.bus.sync_read("Present_Position", joints)
            follow_origin = bus.sync_read("Present_Position", joints)
            command = follow_origin.copy()
            previous_roll = lead_origin.get("wrist_roll")
            roll_delta = 0.0
            started = monotonic()
            self.mark_running()
            while not self.stop_event.is_set():
                tick = monotonic()
                with self.lock:
                    lost_connection = tick - self.heartbeat > HEARTBEAT_TIMEOUT
                if lost_connection:
                    stop_reason = "Связь с управляющей вкладкой потеряна. Тяга выключена."
                    break
                moved = lead.bus.sync_read("Present_Position", joints, num_retry=2)
                measured = bus.sync_read("Present_Position", joints, num_retry=2)
                delta = {joint: moved[joint] - lead_origin[joint] for joint in joints}
                if previous_roll is not None:
                    roll = moved["wrist_roll"]
                    roll_delta += (roll - previous_roll + 180.0) % 360.0 - 180.0
                    previous_roll = roll
                    delta["wrist_roll"] = roll_delta
                for joint in joints:
                    goal = follow_origin[joint] + delta[joint]
                    ramped = command[joint] + clamp(goal - command[joint], 1.5)
                    command[joint] = measured[joint] + clamp(ramped - measured[joint], 8.0)
                if self.stop_event.is_set():
                    break
                bus.sync_write("Goal_Position", command)
                self.append(tick - started, delta, {
                    j: measured[j] - follow_origin[j] for j in joints
                }, {j: command[j] - follow_origin[j] for j in joints})
                self.stop_event.wait(max(0.0, PERIOD - (monotonic() - tick)))
        finally:
            try:
                if energized:
                    try:
                        bus.disable_torque(joints, num_retry=5)
                        if any(bus.sync_read("Torque_Enable", joints, normalize=False).values()):
                            raise RuntimeError("Контроллер сообщает, что тяга ещё включена.")
                    except Exception as error:
                        raise RuntimeError(
                            f"Не удалось подтвердить отключение тяги. Отключи питание ведомой руки. {error}"
                        ) from error
            finally:
                try:
                    bus.disconnect(disable_torque=False)
                finally:
                    lead.bus.disconnect(disable_torque=False)
        return stop_reason


class PanelServer(ThreadingHTTPServer):
    def __init__(self, port, hardware_allowed):
        super().__init__(("127.0.0.1", port), PanelHandler)
        self.controller = Controller(hardware_allowed)


class PanelHandler(BaseHTTPRequestHandler):
    assets = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/style.css": ("style.css", "text/css; charset=utf-8"),
        "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    }

    def log_message(self, *_):
        pass

    def send_data(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def reply(self, status, payload):
        self.send_data(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def check_host(self):
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin in {f"http://{host}" for host in hosts}
        )

    def do_GET(self):
        if not self.check_host():
            return self.reply(403, {"error": "Панель доступна только на этом компьютере."})
        url = urlsplit(self.path)
        if url.path == "/api/status":
            try:
                after = int(parse_qs(url.query).get("after", ["0"])[0])
            except ValueError:
                return self.reply(400, {"error": "Некорректный номер измерения."})
            return self.reply(200, self.server.controller.snapshot(self.headers.get("X-Robot-Client"), after))
        if url.path in self.assets:
            filename, content_type = self.assets[url.path]
            return self.send_data(200, (ROOT / "web" / filename).read_bytes(), content_type)
        return self.reply(404, {"error": "Страница не найдена."})

    def do_POST(self):
        client = self.headers.get("X-Robot-Client")
        if not self.check_host() or not client or len(client) > 100:
            return self.reply(403, {"error": "Запрос отклонён."})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "Ожидается JSON."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024:
                raise ValueError("Некорректный размер запроса.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Некорректный запрос.")
            if self.path == "/api/start":
                self.server.controller.start(data.get("mode"), data.get("direction"), client)
            elif self.path == "/api/stop":
                self.server.controller.stop()
            else:
                return self.reply(404, {"error": "Команда не найдена."})
        except (ValueError, TypeError) as error:
            return self.reply(400, {"error": str(error)})
        except RuntimeError as error:
            return self.reply(409, {"error": str(error)})
        return self.reply(202, {"ok": True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo-only", action="store_true")
    args = parser.parse_args()
    with PanelServer(args.port, not args.demo_only) as server:
        def interrupt(*_):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, interrupt)
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.controller.stop()
            if server.controller.worker:
                server.controller.worker.join()


if __name__ == "__main__":
    main()
