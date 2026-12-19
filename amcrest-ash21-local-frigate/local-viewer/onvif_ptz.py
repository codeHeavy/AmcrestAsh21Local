#!/usr/bin/env python3
"""
Pure-stdlib ONVIF PTZ client & Dahua/Amcrest LAN discovery for Amcrest ASH21-B-V2.
Zero external dependencies, zero cloud calls.
"""

import base64
import datetime
import hashlib
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


def discover_amcrest_cameras(timeout: float = 2.5) -> list[dict]:
    """Broadcast Dahua/Amcrest DHDiscover (UDP 37810) on the local LAN."""
    body = json.dumps(
        {"method": "DHDiscover.search", "params": {"mac": "", "uni": 1}}
    ).encode("utf-8")
    pkt = (
        b"\x20\x00\x00\x00DHIP\x00\x00\x00\x00\x00\x00\x00\x00"
        + len(body).to_bytes(4, "little")
        + b"\x00\x00\x00\x00"
        + len(body).to_bytes(4, "little")
        + b"\x00\x00\x00\x00"
        + body
    )
    found: dict[str, dict] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(timeout)
    try:
        sock.sendto(pkt, ("255.255.255.255", 37810))
        sock.sendto(pkt, ("239.255.255.251", 37810))
        while True:
            try:
                data, addr = sock.recvfrom(8192)
                if len(data) <= 32:
                    continue
                raw = data[32:].decode("utf-8", errors="ignore").strip("\x00 \r\n")
                info = json.loads(raw)
                dev = info.get("params", {}).get("deviceInfo", {})
                ipv4 = dev.get("IPv4Address", {})
                ip = ipv4.get("IPAddress") or addr[0]
                found[ip] = {
                    "ip": ip,
                    "mac": info.get("mac", ""),
                    "model": dev.get("DeviceType", "Unknown"),
                    "name": dev.get("MachineName", ""),
                    "http_port": dev.get("HttpPort", 80),
                    "rtsp_port": 554,
                }
            except socket.timeout:
                break
            except Exception:
                continue
    finally:
        sock.close()
    return list(found.values())


class OnvifPTZClient:
    """Minimal ONVIF client with WS-UsernameToken + HTTP Digest auth."""

    def __init__(self, ip: str, username: str, password: str, port: int = 80):
        self.ip = ip
        self.username = username
        self.password = password
        self.port = port
        self.device_url = f"http://{ip}:{port}/onvif/device_service"
        self.media_url = f"http://{ip}:{port}/onvif/media_service"
        self.ptz_url = f"http://{ip}:{port}/onvif/ptz_service"
        self.profile_token: str | None = None
        self.time_offset_sec: float = 0.0

    def _wsse_header(self) -> str:
        if not self.username:
            return ""
        nonce_bytes = os.urandom(16)
        now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            seconds=self.time_offset_sec
        )
        created = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        sha1 = hashlib.sha1()
        sha1.update(nonce_bytes)
        sha1.update(created.encode("utf-8"))
        sha1.update(self.password.encode("utf-8"))
        digest_b64 = base64.b64encode(sha1.digest()).decode("ascii")
        nonce_b64 = base64.b64encode(nonce_bytes).decode("ascii")
        return (
            '<s:Header>'
            '<Security s:mustUnderstand="1" '
            'xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd">'
            '<UsernameToken>'
            f'<Username>{self._xml_escape(self.username)}</Username>'
            '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
            f'{digest_b64}</Password>'
            '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
            f'{nonce_b64}</Nonce>'
            '<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">'
            f'{created}</Created>'
            '</UsernameToken>'
            '</Security>'
            '</s:Header>'
        )

    @staticmethod
    def _xml_escape(text: str) -> str:
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&apos;")
        )

    def _soap_call(
        self, url: str, body_xml: str, auth: bool = True, timeout: float = 4.0
    ) -> ET.Element:
        header = self._wsse_header() if auth else ""
        envelope = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
            'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
            'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
            'xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" '
            'xmlns:tt="http://www.onvif.org/ver10/schema">'
            f"{header}"
            f"<s:Body>{body_xml}</s:Body>"
            "</s:Envelope>"
        ).encode("utf-8")

        pwd_mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        pwd_mgr.add_password(None, url, self.username, self.password)
        opener = urllib.request.build_opener(
            urllib.request.HTTPDigestAuthHandler(pwd_mgr),
            urllib.request.HTTPBasicAuthHandler(pwd_mgr),
        )
        req = urllib.request.Request(
            url,
            data=envelope,
            headers={"Content-Type": "application/soap+xml; charset=utf-8"},
            method="POST",
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"ONVIF HTTP {e.code}: {err_body[:300]}") from e
        except Exception as e:
            raise RuntimeError(f"ONVIF request failed: {e}") from e

        return ET.fromstring(raw)

    @staticmethod
    def _find_text(root: ET.Element, local_name: str) -> str:
        for el in root.iter():
            if el.tag.endswith("}" + local_name) or el.tag == local_name:
                if el.text and el.text.strip():
                    return el.text.strip()
        return ""

    def sync_time(self) -> None:
        """Align WS-Security timestamp with camera clock (no auth needed)."""
        try:
            root = self._soap_call(
                self.device_url, "<tds:GetSystemDateAndTime/>", auth=False, timeout=2.5
            )
            utc_el = None
            for el in root.iter():
                if el.tag.endswith("}UTCDateTime"):
                    utc_el = el
                    break
            if utc_el is not None:
                year = int(self._find_text(utc_el, "Year"))
                month = int(self._find_text(utc_el, "Month"))
                day = int(self._find_text(utc_el, "Day"))
                hour = int(self._find_text(utc_el, "Hour"))
                minute = int(self._find_text(utc_el, "Minute"))
                second = int(self._find_text(utc_el, "Second"))
                cam_dt = datetime.datetime(
                    year, month, day, hour, minute, second, tzinfo=datetime.timezone.utc
                )
                local_dt = datetime.datetime.now(datetime.timezone.utc)
                self.time_offset_sec = (cam_dt - local_dt).total_seconds()
        except Exception:
            self.time_offset_sec = 0.0

    def initialize(self) -> dict:
        """Sync clock, discover Media/PTZ XAddrs, fetch device info & profile token."""
        self.sync_time()

        # 1. GetCapabilities to locate exact media & ptz URLs
        try:
            caps = self._soap_call(
                self.device_url,
                "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>",
            )
            for el in caps.iter():
                if el.tag.endswith("}Media"):
                    xaddr = self._find_text(el, "XAddr")
                    if xaddr:
                        self.media_url = xaddr
                elif el.tag.endswith("}PTZ"):
                    xaddr = self._find_text(el, "XAddr")
                    if xaddr:
                        self.ptz_url = xaddr
        except Exception:
            pass

        # 2. GetDeviceInformation (verifies credentials)
        dev_info = self._soap_call(
            self.device_url, "<tds:GetDeviceInformation/>"
        )
        info = {
            "manufacturer": self._find_text(dev_info, "Manufacturer"),
            "model": self._find_text(dev_info, "Model"),
            "firmware": self._find_text(dev_info, "FirmwareVersion"),
            "serial": self._find_text(dev_info, "SerialNumber"),
        }

        # 3. GetProfiles to get the active PTZ profile token
        profiles_xml = self._soap_call(self.media_url, "<trt:GetProfiles/>")
        for el in profiles_xml.iter():
            if el.tag.endswith("}Profiles") and "token" in el.attrib:
                self.profile_token = el.attrib["token"]
                break
        if not self.profile_token:
            self.profile_token = "MediaProfile000"

        info["profile_token"] = self.profile_token
        info["ptz_url"] = self.ptz_url
        return info

    def _ensure_profile(self) -> str:
        if not self.profile_token:
            self.initialize()
        return self.profile_token or "MediaProfile000"

    def continuous_move(self, pan: float, tilt: float, zoom: float = 0.0) -> None:
        token = self._ensure_profile()
        pan = max(-1.0, min(1.0, float(pan)))
        tilt = max(-1.0, min(1.0, float(tilt)))
        zoom = max(-1.0, min(1.0, float(zoom)))
        body = (
            "<tptz:ContinuousMove>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            "<tptz:Velocity>"
            f'<tt:PanTilt x="{pan:.2f}" y="{tilt:.2f}"/>'
            f'<tt:Zoom x="{zoom:.2f}"/>'
            "</tptz:Velocity>"
            "</tptz:ContinuousMove>"
        )
        self._soap_call(self.ptz_url, body)

    def stop(self) -> None:
        token = self._ensure_profile()
        body = (
            "<tptz:Stop>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            "<tptz:PanTilt>true</tptz:PanTilt>"
            "<tptz:Zoom>true</tptz:Zoom>"
            "</tptz:Stop>"
        )
        self._soap_call(self.ptz_url, body)

    def goto_home(self) -> None:
        token = self._ensure_profile()
        body = (
            "<tptz:GotoHomePosition>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            "</tptz:GotoHomePosition>"
        )
        self._soap_call(self.ptz_url, body)

    def get_presets(self) -> list[dict]:
        token = self._ensure_profile()
        body = (
            "<tptz:GetPresets>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            "</tptz:GetPresets>"
        )
        root = self._soap_call(self.ptz_url, body)
        presets = []
        for el in root.iter():
            if el.tag.endswith("}Preset") and "token" in el.attrib:
                name = self._find_text(el, "Name") or f"Preset {el.attrib['token']}"
                presets.append({"token": el.attrib["token"], "name": name})
        return presets

    def goto_preset(self, preset_token: str) -> None:
        token = self._ensure_profile()
        body = (
            "<tptz:GotoPreset>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            f"<tptz:PresetToken>{self._xml_escape(preset_token)}</tptz:PresetToken>"
            "</tptz:GotoPreset>"
        )
        self._soap_call(self.ptz_url, body)

    def set_preset(self, name: str, preset_token: str | None = None) -> str:
        token = self._ensure_profile()
        token_xml = (
            f"<tptz:PresetToken>{self._xml_escape(preset_token)}</tptz:PresetToken>"
            if preset_token
            else ""
        )
        body = (
            "<tptz:SetPreset>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            f"<tptz:PresetName>{self._xml_escape(name)}</tptz:PresetName>"
            f"{token_xml}"
            "</tptz:SetPreset>"
        )
        root = self._soap_call(self.ptz_url, body)
        return self._find_text(root, "PresetToken")

    def remove_preset(self, preset_token: str) -> None:
        token = self._ensure_profile()
        body = (
            "<tptz:RemovePreset>"
            f"<tptz:ProfileToken>{self._xml_escape(token)}</tptz:ProfileToken>"
            f"<tptz:PresetToken>{self._xml_escape(preset_token)}</tptz:PresetToken>"
            "</tptz:RemovePreset>"
        )
        self._soap_call(self.ptz_url, body)
