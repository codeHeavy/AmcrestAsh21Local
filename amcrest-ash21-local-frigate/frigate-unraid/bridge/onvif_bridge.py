#!/usr/bin/env python3
"""
ONVIF-to-DVRIP PTZ Bridge for Frigate + Amcrest ASH21-B-V2.
Exposes a standard ONVIF PTZ SOAP endpoint that Frigate connects to natively,
and translates ContinuousMove / Stop / Presets into Dahua 0xf6 JSON-RPC
commands over TCP port 37777.

Zero external dependencies (Python 3 stdlib only).
"""

import datetime
import os
import re
import sys
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dvrip_ptz import DvripPTZClient

CAM_IP = os.environ.get("CAM_IP", "192.168.1.100")
CAM_USER = os.environ.get("CAM_USER", "admin")
CAM_PASS = os.environ.get("CAM_PASS", "")
CAM_PORT = int(os.environ.get("CAM_DVRIP_PORT", "37777"))
BRIDGE_HOST = os.environ.get("BRIDGE_HOST", "0.0.0.0")
BRIDGE_PORT = int(os.environ.get("BRIDGE_PORT", "8088"))
PRESETS_FILE = Path(os.environ.get("PRESETS_FILE", "/data/presets.json"))

PTZ = DvripPTZClient(
    ip=CAM_IP,
    username=CAM_USER,
    password=CAM_PASS,
    port=CAM_PORT,
    presets_file=PRESETS_FILE,
)

SOAP_ENV_START = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
    'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
    'xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" '
    'xmlns:tt="http://www.onvif.org/ver10/schema">'
    "<s:Body>"
)
SOAP_ENV_END = "</s:Body></s:Envelope>"


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _action_name(xml_bytes: bytes) -> tuple[str, ET.Element | None]:
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return "", None
    for el in root:
        if el.tag.endswith("}Body") or el.tag == "Body":
            for child in el:
                return child.tag.split("}")[-1], child
    return "", None


def _base_url(host_header: str) -> str:
    host = host_header.strip() if host_header else f"127.0.0.1:{BRIDGE_PORT}"
    return f"http://{host}"


class OnvifBridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write(f"[onvif-bridge] {self.address_string()} - {fmt % args}\n")

    def _send_soap(self, inner_xml: str, status: int = 200) -> None:
        body = (SOAP_ENV_START + inner_xml + SOAP_ENV_END).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            msg = b'{"ok":true,"cam_ip":"' + CAM_IP.encode() + b'"}\n'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ONVIF-to-DVRIP PTZ Bridge running")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b""
        action, node = _action_name(raw)
        base = _base_url(self.headers.get("Host", ""))

        if action == "GetSystemDateAndTime":
            now = datetime.datetime.now(datetime.timezone.utc)
            self._send_soap(
                "<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>"
                "<tt:DateTimeType>NTP</tt:DateTimeType>"
                "<tt:DaylightSavings>false</tt:DaylightSavings>"
                "<tt:UTCDateTime>"
                f"<tt:Time><tt:Hour>{now.hour}</tt:Hour><tt:Minute>{now.minute}</tt:Minute><tt:Second>{now.second}</tt:Second></tt:Time>"
                f"<tt:Date><tt:Year>{now.year}</tt:Year><tt:Month>{now.month}</tt:Month><tt:Day>{now.day}</tt:Day></tt:Date>"
                "</tt:UTCDateTime>"
                "</tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>"
            )
            return

        if action == "GetDeviceInformation":
            self._send_soap(
                "<tds:GetDeviceInformationResponse>"
                "<tds:Manufacturer>Amcrest</tds:Manufacturer>"
                "<tds:Model>ASH21-B-V2 (DVRIP Bridge)</tds:Model>"
                "<tds:FirmwareVersion>2.680.00AC008.0.R</tds:FirmwareVersion>"
                "<tds:SerialNumber>ASH21-BRIDGE</tds:SerialNumber>"
                "<tds:HardwareId>ASH21-B-V2</tds:HardwareId>"
                "</tds:GetDeviceInformationResponse>"
            )
            return

        if action == "GetServices":
            self._send_soap(
                "<tds:GetServicesResponse>"
                "<tds:Service>"
                "<tds:Namespace>http://www.onvif.org/ver10/device/wsdl</tds:Namespace>"
                f"<tds:XAddr>{base}/onvif/device_service</tds:XAddr>"
                "<tds:Version><tt:Major>2</tt:Major><tt:Minor>40</tt:Minor></tds:Version>"
                "</tds:Service>"
                "<tds:Service>"
                "<tds:Namespace>http://www.onvif.org/ver10/media/wsdl</tds:Namespace>"
                f"<tds:XAddr>{base}/onvif/media_service</tds:XAddr>"
                "<tds:Version><tt:Major>2</tt:Major><tt:Minor>40</tt:Minor></tds:Version>"
                "</tds:Service>"
                "<tds:Service>"
                "<tds:Namespace>http://www.onvif.org/ver20/ptz/wsdl</tds:Namespace>"
                f"<tds:XAddr>{base}/onvif/ptz_service</tds:XAddr>"
                "<tds:Version><tt:Major>2</tt:Major><tt:Minor>40</tt:Minor></tds:Version>"
                "</tds:Service>"
                "</tds:GetServicesResponse>"
            )
            return

        if action == "GetCapabilities":
            self._send_soap(
                "<tds:GetCapabilitiesResponse><tds:Capabilities>"
                f"<tt:Device><tt:XAddr>{base}/onvif/device_service</tt:XAddr></tt:Device>"
                f"<tt:Media><tt:XAddr>{base}/onvif/media_service</tt:XAddr></tt:Media>"
                f"<tt:PTZ><tt:XAddr>{base}/onvif/ptz_service</tt:XAddr></tt:PTZ>"
                "</tds:Capabilities></tds:GetCapabilitiesResponse>"
            )
            return

        if action == "GetVideoSources":
            self._send_soap(
                "<trt:GetVideoSourcesResponse>"
                '<trt:VideoSources token="VS000">'
                "<tt:Framerate>30.0</tt:Framerate>"
                "<tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>"
                "</trt:VideoSources>"
                "</trt:GetVideoSourcesResponse>"
            )
            return

        if action == "GetProfiles":
            self._send_soap(
                "<trt:GetProfilesResponse>"
                '<trt:Profiles token="Profile000" fixed="true">'
                "<tt:Name>MainProfile</tt:Name>"
                '<tt:VideoSourceConfiguration token="VSC000">'
                "<tt:Name>VideoSource0</tt:Name><tt:UseCount>1</tt:UseCount>"
                "<tt:SourceToken>VS000</tt:SourceToken>"
                '<tt:Bounds x="0" y="0" width="1920" height="1080"/>'
                "</tt:VideoSourceConfiguration>"
                '<tt:VideoEncoderConfiguration token="VEC000">'
                "<tt:Name>MainEncoder</tt:Name><tt:UseCount>1</tt:UseCount>"
                "<tt:Encoding>H264</tt:Encoding>"
                "<tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>"
                "<tt:Quality>5</tt:Quality>"
                "<tt:RateControl><tt:FrameRateLimit>30</tt:FrameRateLimit><tt:EncodingInterval>1</tt:EncodingInterval><tt:BitrateLimit>4096</tt:BitrateLimit></tt:RateControl>"
                "<tt:SessionTimeout>PT60S</tt:SessionTimeout>"
                "</tt:VideoEncoderConfiguration>"
                '<tt:PTZConfiguration token="PTZCfg000">'
                "<tt:Name>PTZConfig</tt:Name><tt:UseCount>1</tt:UseCount>"
                "<tt:NodeToken>PTZNode000</tt:NodeToken>"
                "<tt:DefaultContinuousPanTiltVelocitySpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:DefaultContinuousPanTiltVelocitySpace>"
                "<tt:DefaultPTZSpeed><tt:PanTilt x=\"0.5\" y=\"0.5\" space=\"http://www.onvif.org/ver10/tptz/PanTiltSpaces/GenericSpeedSpace\"/></tt:DefaultPTZSpeed>"
                "<tt:DefaultPTZTimeout>PT10S</tt:DefaultPTZTimeout>"
                "</tt:PTZConfiguration>"
                "</trt:Profiles>"
                "</trt:GetProfilesResponse>"
            )
            return

        if action == "GetServiceCapabilities":
            self._send_soap(
                '<tptz:GetServiceCapabilitiesResponse>'
                '<tptz:Capabilities EFlip="false" Reverse="false" GetCompatibleConfigurations="true" MoveStatus="false" StatusPosition="false"/>'
                "</tptz:GetServiceCapabilitiesResponse>"
            )
            return

        if action in ("GetConfigurations", "GetConfiguration"):
            cfg_xml = (
                '<tt:Name>PTZConfig</tt:Name><tt:UseCount>1</tt:UseCount>'
                "<tt:NodeToken>PTZNode000</tt:NodeToken>"
                "<tt:DefaultContinuousPanTiltVelocitySpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:DefaultContinuousPanTiltVelocitySpace>"
                '<tt:DefaultPTZSpeed><tt:PanTilt x="0.5" y="0.5" space="http://www.onvif.org/ver10/tptz/PanTiltSpaces/GenericSpeedSpace"/></tt:DefaultPTZSpeed>'
                "<tt:DefaultPTZTimeout>PT10S</tt:DefaultPTZTimeout>"
            )
            if action == "GetConfigurations":
                self._send_soap(
                    f'<tptz:GetConfigurationsResponse><tptz:PTZConfiguration token="PTZCfg000">{cfg_xml}</tptz:PTZConfiguration></tptz:GetConfigurationsResponse>'
                )
            else:
                self._send_soap(
                    f'<tptz:GetConfigurationResponse><tptz:PTZConfiguration token="PTZCfg000">{cfg_xml}</tptz:PTZConfiguration></tptz:GetConfigurationResponse>'
                )
            return

        if action == "GetConfigurationOptions":
            self._send_soap(
                "<tptz:GetConfigurationOptionsResponse><tptz:PTZConfigurationOptions>"
                "<tt:Spaces>"
                "<tt:ContinuousPanTiltVelocitySpace>"
                "<tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:URI>"
                "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
                "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange>"
                "</tt:ContinuousPanTiltVelocitySpace>"
                "<tt:PanTiltSpeedSpace>"
                "<tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/GenericSpeedSpace</tt:URI>"
                "<tt:XRange><tt:Min>0.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
                "<tt:YRange><tt:Min>0.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange>"
                "</tt:PanTiltSpeedSpace>"
                "</tt:Spaces>"
                "<tt:PTZTimeout><tt:Min>PT1S</tt:Min><tt:Max>PT60S</tt:Max></tt:PTZTimeout>"
                "</tptz:PTZConfigurationOptions></tptz:GetConfigurationOptionsResponse>"
            )
            return

        if action == "GetStatus":
            self._send_soap(
                "<tptz:GetStatusResponse><tptz:PTZStatus>"
                '<tt:Position><tt:PanTilt x="0.0" y="0.0" space="http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace"/></tt:Position>'
                "<tt:MoveStatus><tt:PanTilt>IDLE</tt:PanTilt></tt:MoveStatus>"
                "</tptz:PTZStatus></tptz:GetStatusResponse>"
            )
            return

        if action == "ContinuousMove":
            pan = tilt = 0.0
            if node is not None:
                for el in node.iter():
                    if el.tag.endswith("}PanTilt") or el.tag == "PanTilt":
                        pan = float(el.attrib.get("x", "0"))
                        tilt = float(el.attrib.get("y", "0"))
            try:
                PTZ.continuous_move(pan, tilt)
                self._send_soap("<tptz:ContinuousMoveResponse/>")
            except Exception as e:
                self._send_soap(f"<s:Fault><s:Reason><s:Text>{_xml_escape(str(e))}</s:Text></s:Reason></s:Fault>", 500)
            return

        if action == "Stop":
            try:
                PTZ.stop()
                self._send_soap("<tptz:StopResponse/>")
            except Exception as e:
                self._send_soap(f"<s:Fault><s:Reason><s:Text>{_xml_escape(str(e))}</s:Text></s:Reason></s:Fault>", 500)
            return

        if action == "GetPresets":
            items = []
            for p in PTZ.get_presets():
                tok = _xml_escape(str(p["token"]))
                name = _xml_escape(str(p["name"]))
                items.append(f'<tptz:Preset token="{tok}"><tt:Name>{name}</tt:Name></tptz:Preset>')
            self._send_soap("<tptz:GetPresetsResponse>" + "".join(items) + "</tptz:GetPresetsResponse>")
            return

        if action == "GotoPreset":
            tok = ""
            if node is not None:
                for el in node.iter():
                    if el.tag.endswith("}PresetToken") and el.text:
                        tok = el.text.strip()
            if tok:
                PTZ.goto_preset(tok)
            self._send_soap("<tptz:GotoPresetResponse/>")
            return

        if action == "SetPreset":
            name = "Preset"
            tok = None
            if node is not None:
                for el in node.iter():
                    if el.tag.endswith("}PresetName") and el.text:
                        name = el.text.strip()
                    elif el.tag.endswith("}PresetToken") and el.text:
                        tok = el.text.strip()
            new_tok = PTZ.set_preset(name, tok)
            self._send_soap(f"<tptz:SetPresetResponse><tptz:PresetToken>{_xml_escape(new_tok)}</tptz:PresetToken></tptz:SetPresetResponse>")
            return

        if action == "RemovePreset":
            tok = ""
            if node is not None:
                for el in node.iter():
                    if el.tag.endswith("}PresetToken") and el.text:
                        tok = el.text.strip()
            if tok:
                PTZ.remove_preset(tok)
            self._send_soap("<tptz:RemovePresetResponse/>")
            return

        # Generic empty OK for any optional ONVIF queries
        self._send_soap(f"<tds:{re.sub(r'[^A-Za-z0-9_]', '', action) or 'Unknown'}Response/>")


def main() -> None:
    if not CAM_PASS:
        print("[WARN] CAM_PASS is empty — set CAM_PASS env var!", file=sys.stderr)
    PRESETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer((BRIDGE_HOST, BRIDGE_PORT), OnvifBridgeHandler)
    print(f"ONVIF-to-DVRIP PTZ Bridge listening on http://{BRIDGE_HOST}:{BRIDGE_PORT} -> {CAM_IP}:{CAM_PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
