#!/usr/bin/env python3
"""
Local Amcrest ASH21-B-V2 Viewer & ONVIF PTZ Control Server.
100% local — no cloud logins, no external CDNs, no telemetry.
"""

import argparse
import atexit
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dvrip_ptz import DvripPTZClient
from onvif_ptz import OnvifPTZClient, discover_amcrest_cameras

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_PATH = BASE_DIR / "config.json"
GO2RTC_BIN = BASE_DIR / "bin" / "go2rtc"
GO2RTC_CONFIG = BASE_DIR / "go2rtc.yaml"
GO2RTC_API_PORT = 1984
GO2RTC_RTSP_PORT = 8554

DEFAULT_CONFIG = {
    "ip": "192.168.1.100",
    "username": "admin",
    "password": "",
    "rtsp_port": 554,
    "onvif_port": 80,
    "camera_name": "Living Room (ASH21-B-V2)",
}

STATE_LOCK = threading.Lock()
GO2RTC_PROC: subprocess.Popen | None = None
PTZ_CLIENT: DvripPTZClient | None = None
ONVIF_CLIENT: OnvifPTZClient | None = None
PRESETS_PATH = BASE_DIR / "presets.json"


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def build_rtsp_url(cfg: dict, subtype: int = 0) -> str:
    user = urllib.parse.quote(cfg.get("username", "admin"), safe="")
    pwd = urllib.parse.quote(cfg.get("password", ""), safe="")
    ip = cfg.get("ip", "").strip()
    port = int(cfg.get("rtsp_port", 554))
    return f"rtsp://{user}:{pwd}@{ip}:{port}/cam/realmonitor?channel=1&subtype={subtype}&unicast=true&proto=Onvif"


def write_go2rtc_yaml(cfg: dict) -> None:
    ip = cfg.get("ip", "").strip()
    pwd = cfg.get("password", "")
    lines = [
        "api:",
        f"  listen: 127.0.0.1:{GO2RTC_API_PORT}",
        '  origin: "*"',
        "rtsp:",
        f"  listen: 127.0.0.1:{GO2RTC_RTSP_PORT}",
        "webrtc:",
        "  listen: :8555",
        "streams:",
    ]
    if ip and pwd:
        hd_url = build_rtsp_url(cfg, subtype=0)
        sd_url = build_rtsp_url(cfg, subtype=1)
        lines.append(f'  amcrest_hd: "{hd_url}"')
        lines.append(f'  amcrest_sd: "{sd_url}"')
    else:
        lines.append("  {}")
    GO2RTC_CONFIG.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(GO2RTC_CONFIG, 0o600)
    except OSError:
        pass


def stop_go2rtc() -> None:
    global GO2RTC_PROC
    if GO2RTC_PROC is not None:
        try:
            GO2RTC_PROC.terminate()
            GO2RTC_PROC.wait(timeout=3)
        except Exception:
            try:
                GO2RTC_PROC.kill()
            except Exception:
                pass
        GO2RTC_PROC = None


def restart_go2rtc(cfg: dict) -> None:
    global GO2RTC_PROC, PTZ_CLIENT, ONVIF_CLIENT
    with STATE_LOCK:
        stop_go2rtc()
        if PTZ_CLIENT is not None:
            PTZ_CLIENT.close()
        PTZ_CLIENT = None
        ONVIF_CLIENT = None
        write_go2rtc_yaml(cfg)
        if not GO2RTC_BIN.exists():
            print(f"[WARN] go2rtc binary not found at {GO2RTC_BIN}", file=sys.stderr)
            return
        GO2RTC_PROC = subprocess.Popen(
            [str(GO2RTC_BIN), "-config", str(GO2RTC_CONFIG)],
            cwd=str(BASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        # Brief wait for go2rtc HTTP API to bind
        for _ in range(20):
            if GO2RTC_PROC.poll() is not None:
                break
            try:
                with socket.create_connection(("127.0.0.1", GO2RTC_API_PORT), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)


def get_ptz_client() -> DvripPTZClient:
    global PTZ_CLIENT
    with STATE_LOCK:
        if PTZ_CLIENT is None:
            cfg = load_config()
            if not cfg.get("ip") or not cfg.get("password"):
                raise RuntimeError("Camera IP and password must be configured first.")
            PTZ_CLIENT = DvripPTZClient(
                ip=cfg["ip"],
                username=cfg.get("username", "admin"),
                password=cfg["password"],
                port=int(cfg.get("dvrip_port", 37777)),
                presets_file=PRESETS_PATH,
            )
        return PTZ_CLIENT


def get_onvif_client() -> OnvifPTZClient:
    global ONVIF_CLIENT
    with STATE_LOCK:
        if ONVIF_CLIENT is None:
            cfg = load_config()
            if not cfg.get("ip") or not cfg.get("password"):
                raise RuntimeError("Camera IP and password must be configured first.")
            ONVIF_CLIENT = OnvifPTZClient(
                ip=cfg["ip"],
                username=cfg.get("username", "admin"),
                password=cfg["password"],
                port=int(cfg.get("onvif_port", 80)),
            )
        return ONVIF_CLIENT


def check_port(ip: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


class CamHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        # Keep logs concise
        sys.stderr.write(f"[web] {self.address_string()} - {format % args}\n")

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/config":
            cfg = load_config()
            self._send_json(
                {
                    "ip": cfg.get("ip", ""),
                    "username": cfg.get("username", "admin"),
                    "has_password": bool(cfg.get("password")),
                    "rtsp_port": cfg.get("rtsp_port", 554),
                    "onvif_port": cfg.get("onvif_port", 80),
                    "camera_name": cfg.get("camera_name", "Amcrest ASH21-B-V2"),
                    "go2rtc_port": GO2RTC_API_PORT,
                }
            )
            return

        if path == "/api/status":
            cfg = load_config()
            ip = cfg.get("ip", "")
            go2rtc_up = check_port("127.0.0.1", GO2RTC_API_PORT, timeout=0.4)
            cam_rtsp = check_port(ip, int(cfg.get("rtsp_port", 554)), timeout=0.8) if ip else False
            cam_onvif = check_port(ip, int(cfg.get("onvif_port", 80)), timeout=0.8) if ip else False
            self._send_json(
                {
                    "ip": ip,
                    "has_password": bool(cfg.get("password")),
                    "go2rtc_running": go2rtc_up,
                    "camera_rtsp_reachable": cam_rtsp,
                    "camera_onvif_reachable": cam_onvif,
                    "go2rtc_port": GO2RTC_API_PORT,
                }
            )
            return

        if path == "/api/discover":
            try:
                cams = discover_amcrest_cameras(timeout=2.5)
                self._send_json({"ok": True, "cameras": cams})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=500)
            return

        if path == "/api/ptz/presets":
            try:
                presets = get_ptz_client().get_presets()
                self._send_json({"ok": True, "presets": presets})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/snapshot":
            stream = qs.get("stream", ["amcrest_hd"])[0]
            if stream not in ("amcrest_hd", "amcrest_sd"):
                stream = "amcrest_hd"
            url = f"http://127.0.0.1:{GO2RTC_API_PORT}/api/frame.jpeg?src={stream}"
            try:
                with urllib.request.urlopen(url, timeout=6) as resp:
                    img = resp.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="amcrest_{int(time.time())}.jpg"',
                )
                self.send_header("Content-Length", str(len(img)))
                self.end_headers()
                self.wfile.write(img)
            except Exception as e:
                self._send_json({"ok": False, "error": f"Snapshot failed: {e}"}, status=502)
            return

        if path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json()
        except Exception as e:
            self._send_json({"ok": False, "error": f"Invalid JSON: {e}"}, status=400)
            return

        if path == "/api/config":
            cfg = load_config()
            if "ip" in body and str(body["ip"]).strip():
                cfg["ip"] = str(body["ip"]).strip()
            if "username" in body and str(body["username"]).strip():
                cfg["username"] = str(body["username"]).strip()
            if "password" in body and str(body["password"]) != "":
                cfg["password"] = str(body["password"])
            if "rtsp_port" in body:
                cfg["rtsp_port"] = int(body["rtsp_port"])
            if "onvif_port" in body:
                cfg["onvif_port"] = int(body["onvif_port"])
            if "camera_name" in body and str(body["camera_name"]).strip():
                cfg["camera_name"] = str(body["camera_name"]).strip()

            save_config(cfg)
            restart_go2rtc(cfg)

            onvif_info = None
            onvif_error = None
            if cfg.get("password"):
                try:
                    onvif_info = get_onvif_client().initialize()
                except Exception as e:
                    onvif_error = str(e)

            self._send_json(
                {
                    "ok": True,
                    "has_password": bool(cfg.get("password")),
                    "onvif_info": onvif_info,
                    "onvif_error": onvif_error,
                }
            )
            return

        if path == "/api/test":
            try:
                info = get_onvif_client().initialize()
                self._send_json({"ok": True, "info": info})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/ptz/move":
            try:
                pan = float(body.get("pan", 0.0))
                tilt = float(body.get("tilt", 0.0))
                zoom = float(body.get("zoom", 0.0))
                get_ptz_client().continuous_move(pan, tilt, zoom)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/ptz/stop":
            try:
                get_ptz_client().stop()
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/ptz/home":
            try:
                get_ptz_client().goto_home()
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/ptz/presets/goto":
            try:
                token = str(body.get("token", "")).strip()
                if not token:
                    raise ValueError("Missing preset token")
                get_ptz_client().goto_preset(token)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/ptz/presets/set":
            try:
                name = str(body.get("name", "")).strip() or "Preset"
                token = get_ptz_client().set_preset(name)
                self._send_json({"ok": True, "token": token})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/ptz/presets/remove":
            try:
                token = str(body.get("token", "")).strip()
                if not token:
                    raise ValueError("Missing preset token")
                get_ptz_client().remove_preset(token)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local Amcrest Camera Viewer & PTZ Server")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8090, help="Port to bind (default: 8090)")
    args = parser.parse_args()

    cfg = load_config()
    if not CONFIG_PATH.exists():
        save_config(cfg)

    atexit.register(stop_go2rtc)

    def handle_sig(signum, frame):
        stop_go2rtc()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    restart_go2rtc(cfg)

    httpd = ThreadingHTTPServer((args.host, args.port), CamHandler)
    print(f"Amcrest Local Viewer running at http://{args.host}:{args.port}", flush=True)
    print(f"go2rtc local streaming API at http://127.0.0.1:{GO2RTC_API_PORT}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
