#!/usr/bin/env python3
"""
Pure-stdlib Dahua/Amcrest DVRIP + 0xf6 JSON-RPC (TCP port 37777) PTZ controller.
Works on Amcrest ASH21-B-V2 where ONVIF PTZ is not implemented.
Zero external dependencies, 100% local LAN.
"""

import hashlib
import json
import socket
import struct
import threading
import time
from pathlib import Path


def _dahua_gen1_hash(password: str) -> str:
    s = hashlib.md5(password.encode("latin-1")).digest()
    out = []
    for i in range(0, len(s), 2):
        v = (s[i] + s[i + 1]) % 62
        if v < 10:
            v += 48
        elif v < 36:
            v += 55
        else:
            v += 61
        out.append(chr(v))
    return "".join(out)


def _dahua_dvrip_hash(username: str, password: str, realm: str, rand: str) -> str:
    gen2_pwd = hashlib.md5(f"{username}:{realm}:{password}".encode("latin-1")).hexdigest().upper()
    gen2 = hashlib.md5(f"{username}:{rand}:{gen2_pwd}".encode("latin-1")).hexdigest().upper()
    gen1_pwd = _dahua_gen1_hash(password)
    gen1 = hashlib.md5(f"{username}:{rand}:{gen1_pwd}".encode("latin-1")).hexdigest().upper()
    return f"{username}&&{gen2}{gen1}"


class DvripPTZClient:
    """Thread-safe persistent Dahua TCP 37777 (0xf6 JSON-RPC) PTZ client."""

    def __init__(
        self,
        ip: str,
        username: str,
        password: str,
        port: int = 37777,
        presets_file: Path | None = None,
    ):
        self.ip = ip
        self.username = username
        self.password = password
        self.port = port
        self.presets_file = presets_file
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._session_id: int = 0
        self._ptz_obj: int = 0
        self._req_id: int = 0
        self._last_code: str = "Right"
        self._last_args: tuple[int, int, int] = (0, 4, 0)
        self._last_activity = 0.0

    def _mk_login_pkt(self, payload: bytes, b24: bytes, put_user: bool = False) -> bytes:
        hdr = bytearray(32)
        hdr[0] = 0xA0
        hdr[1] = 0x05
        hdr[3] = 0x60
        struct.pack_into("<I", hdr, 4, len(payload))
        if put_user:
            u = self.username.encode("latin-1")[:8]
            hdr[8 : 8 + len(u)] = u
        hdr[24:32] = b24
        return bytes(hdr) + payload

    def close(self) -> None:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None
                self._session_id = 0
                self._ptz_obj = 0

    def _connect_and_login(self) -> None:
        self.close()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(4.0)
        s.connect((self.ip, self.port))

        # Step 1: Challenge
        s.sendall(
            self._mk_login_pkt(
                f"{self.username}&&".encode("latin-1"),
                b"\x05\x02\x00\x01\x00\x00\xa1\xaa",
                put_user=True,
            )
        )
        r1 = s.recv(4096)
        if len(r1) < 32 or r1[0] != 0xB0:
            s.close()
            raise RuntimeError("Unexpected DVRIP challenge response")

        realm = rand = ""
        for line in r1[32:].decode("latin-1", errors="ignore").splitlines():
            if line.startswith("Realm:"):
                realm = line.split(":", 1)[1].strip()
            elif line.startswith("Random:"):
                rand = line.split(":", 1)[1].strip()

        if not realm or not rand:
            s.close()
            raise RuntimeError("Camera did not return Realm/Random challenge")

        # Step 2: Authenticated Gen2+Gen1 MD5 hash
        p2 = _dahua_dvrip_hash(self.username, self.password, realm, rand).encode("latin-1")
        s.sendall(
            self._mk_login_pkt(
                p2,
                b"\x05\x02\x00\x08\x01\x00\xa1\xaa",
                put_user=False,
            )
        )
        r2 = s.recv(4096)
        if len(r2) < 32 or r2[0] != 0xB0 or r2[8] != 0:
            err_body = r2[32:].decode("latin-1", errors="ignore").strip() if len(r2) > 32 else ""
            s.close()
            raise RuntimeError(
                f"DVRIP login failed (code={r2[9] if len(r2) > 9 else '?'} {err_body})"
            )

        self._sock = s
        self._session_id = struct.unpack_from("<I", r2, 16)[0]
        self._req_id = 0
        self._last_activity = time.monotonic()

        # Acquire PTZ factory object handle
        inst = self._rpc_f6_raw("ptz.factory.instance", {"channel": 0})
        obj = inst.get("result")
        if not obj:
            raise RuntimeError(f"ptz.factory.instance failed: {inst}")
        self._ptz_obj = int(obj)

    def _rpc_f6_raw(self, method: str, params=None, obj_id: int | None = None) -> dict:
        assert self._sock is not None
        self._req_id += 1
        msg: dict = {
            "method": method,
            "params": params,
            "id": self._req_id,
            "session": self._session_id,
        }
        if obj_id is not None:
            msg["object"] = obj_id
        body = (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")
        hdr = bytearray(32)
        hdr[0] = 0xF6
        struct.pack_into("<I", hdr, 4, len(body))
        struct.pack_into("<I", hdr, 8, self._req_id)
        struct.pack_into("<I", hdr, 16, len(body))
        struct.pack_into("<I", hdr, 24, self._session_id)
        self._sock.sendall(bytes(hdr) + body)
        self._sock.settimeout(3.0)
        resp = self._sock.recv(8192)
        if not resp:
            raise ConnectionResetError("Peer closed DVRIP socket")
        self._last_activity = time.monotonic()
        if len(resp) < 32:
            return {"raw": resp.hex()}
        txt = resp[32:].decode("utf-8", errors="ignore").strip("\x00 \r\n")
        try:
            return json.loads(txt)
        except Exception:
            return {"raw_hdr": resp[:32].hex(), "raw_body": txt}

    def rpc_ptz(self, method: str, params: dict) -> dict:
        with self._lock:
            if self._sock is None or not self._ptz_obj or (time.monotonic() - self._last_activity) > 25.0:
                self._connect_and_login()
            for attempt in range(2):
                try:
                    return self._rpc_f6_raw(method, params, obj_id=self._ptz_obj)
                except Exception:
                    if attempt == 0:
                        self._connect_and_login()
                    else:
                        raise
        return {}

    def continuous_move(self, pan: float, tilt: float, zoom: float = 0.0) -> dict:
        pan = float(pan)
        tilt = float(tilt)
        h_spd = max(1, min(8, int(round(abs(pan) * 8)))) if abs(pan) > 0.01 else 0
        v_spd = max(1, min(8, int(round(abs(tilt) * 8)))) if abs(tilt) > 0.01 else 0

        if pan < -0.01 and tilt > 0.01:
            code, arg1, arg2 = "LeftUp", v_spd, h_spd
        elif pan > 0.01 and tilt > 0.01:
            code, arg1, arg2 = "RightUp", v_spd, h_spd
        elif pan < -0.01 and tilt < -0.01:
            code, arg1, arg2 = "LeftDown", v_spd, h_spd
        elif pan > 0.01 and tilt < -0.01:
            code, arg1, arg2 = "RightDown", v_spd, h_spd
        elif pan < -0.01:
            code, arg1, arg2 = "Left", 0, h_spd
        elif pan > 0.01:
            code, arg1, arg2 = "Right", 0, h_spd
        elif tilt > 0.01:
            code, arg1, arg2 = "Up", 0, v_spd
        elif tilt < -0.01:
            code, arg1, arg2 = "Down", 0, v_spd
        else:
            return self.stop()

        self._last_code = code
        self._last_args = (arg1, arg2, 0)
        return self.rpc_ptz("ptz.start", {"code": code, "arg1": arg1, "arg2": arg2, "arg3": 0})

    def stop(self) -> dict:
        arg1, arg2, arg3 = self._last_args
        return self.rpc_ptz("ptz.stop", {"code": self._last_code, "arg1": arg1, "arg2": arg2, "arg3": arg3})

    def debug_test(self, mode: str) -> dict:
        """Run a targeted 0.6s PTZ test variant so the user can report which moves the motors."""
        if mode == "f6_start_right":
            r1 = self.rpc_ptz("ptz.start", {"code": "Right", "arg1": 0, "arg2": 5, "arg3": 0})
            time.sleep(0.6)
            r2 = self.rpc_ptz("ptz.stop", {"code": "Right", "arg1": 0, "arg2": 5, "arg3": 0})
            return {"mode": mode, "start": r1, "stop": r2}
        if mode == "f6_start_up":
            r1 = self.rpc_ptz("ptz.start", {"code": "Up", "arg1": 0, "arg2": 5, "arg3": 0})
            time.sleep(0.6)
            r2 = self.rpc_ptz("ptz.stop", {"code": "Up", "arg1": 0, "arg2": 5, "arg3": 0})
            return {"mode": mode, "start": r1, "stop": r2}
        if mode == "f6_move_continuously":
            r1 = self.rpc_ptz("ptz.moveContinuously", {"x": 0.5, "y": 0.0, "z": 0.0})
            time.sleep(0.6)
            r2 = self.rpc_ptz("ptz.moveContinuously", {"x": 0.0, "y": 0.0, "z": 0.0})
            return {"mode": mode, "start": r1, "stop": r2}
        if mode == "f6_move_relatively":
            r1 = self.rpc_ptz("ptz.moveRelatively", {"x": 30.0, "y": 0.0, "z": 0.0})
            return {"mode": mode, "resp": r1}
        if mode == "f6_move_directly":
            r1 = self.rpc_ptz("ptz.moveDirectly", {"startPoint": [4000, 4000], "endPoint": [6000, 4000], "speed": 5})
            return {"mode": mode, "resp": r1}
        raise ValueError(f"Unknown debug mode: {mode}")

    def _load_presets_map(self) -> dict[str, str]:
        if self.presets_file and self.presets_file.exists():
            try:
                data = json.loads(self.presets_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
            except Exception:
                pass
        return {}

    def _save_presets_map(self, data: dict[str, str]) -> None:
        if self.presets_file:
            self.presets_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_presets(self) -> list[dict]:
        pmap = self._load_presets_map()
        return [{"token": tok, "name": name} for tok, name in sorted(pmap.items(), key=lambda kv: int(kv[0]))]

    def goto_preset(self, preset_token: str) -> None:
        slot = int(preset_token)
        self.rpc_ptz("ptz.start", {"code": "GotoPreset", "arg1": 0, "arg2": slot, "arg3": 0})

    def set_preset(self, name: str, preset_token: str | None = None) -> str:
        pmap = self._load_presets_map()
        if preset_token:
            slot = int(preset_token)
        else:
            used = {int(k) for k in pmap}
            slot = next((i for i in range(1, 33) if i not in used), 1)
        self.rpc_ptz("ptz.start", {"code": "SetPreset", "arg1": 0, "arg2": slot, "arg3": 0})
        pmap[str(slot)] = name
        self._save_presets_map(pmap)
        return str(slot)

    def remove_preset(self, preset_token: str) -> None:
        slot = int(preset_token)
        self.rpc_ptz("ptz.start", {"code": "ClearPreset", "arg1": 0, "arg2": slot, "arg3": 0})
        pmap = self._load_presets_map()
        pmap.pop(str(slot), None)
        self._save_presets_map(pmap)

    def goto_home(self) -> None:
        self.rpc_ptz("ptz.start", {"code": "GotoPreset", "arg1": 0, "arg2": 1, "arg3": 0})
