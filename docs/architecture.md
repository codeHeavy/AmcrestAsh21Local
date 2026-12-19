# Architecture — Amcrest ASH21-B-V2 Local Control & Frigate PTZ Bridge

```mermaid
flowchart LR
    CAM["Amcrest ASH21-B-V2<br/>&lt;CAMERA_IP&gt;<br/>(WAN Blocked)"]
    BRIDGE["amcrest-ptz-bridge<br/>(Python 3.12 Alpine)<br/>Port 8088"]
    FRIGATE["Frigate NVR + go2rtc<br/>&lt;UNRAID_IP&gt;<br/>Ports 5000 / 8971"]
    BROWSER["Browser / Local Clients<br/>http://&lt;UNRAID_IP&gt;:5000"]

    CAM -- "RTSP Port 554 (H.265 1080p + Sub)<br/>&unicast=true&proto=Onvif" --> FRIGATE
    FRIGATE -- "ONVIF SOAP PTZ<br/>ContinuousMove / Stop / Presets" --> BRIDGE
    BRIDGE -- "Dahua DVRIP 0xa0/0xb0 Auth<br/>+ 0xf6 JSON-RPC ptz.start/stop<br/>TCP Port 37777" --> CAM
    FRIGATE -- "MSE / WebRTC Live View,<br/>Recordings & PTZ UI" --> BROWSER
```

## Component Summary
- **Camera (`<CAMERA_IP>`):** Amcrest ASH21-B-V2 isolated from outbound internet (router WAN Service-mode block + DHCP reservation + optional Pi-hole wildcard deny). Exposes local RTSP (`554`) and Dahua DVRIP (`37777`).
- **`amcrest-ptz-bridge` (Port `8088`):** Zero-dependency Python 3 Alpine container (~15 MB) exposing a minimal ONVIF SOAP endpoint (`device_service`, `media_service`, `ptz_service`) and translating Frigate's `ContinuousMove` / `Stop` / `Presets` calls into Dahua `0xf6` JSON-RPC commands over TCP `37777`.
- **Frigate NVR + `go2rtc` (Ports `5000` / `8971`):** Pulls the 1080p H.265 main stream (`subtype=0`) for recording and live view, plus the sub-stream (`subtype=1`) for low-CPU object detection, while using `amcrest-ptz-bridge:8088` for native PTZ buttons in the Frigate UI.
- **Standalone Alternative (`local-viewer/`):** Runs a local `go2rtc` binary (`1984`) and pure-Python web server (`8090`) directly on macOS/Linux without Docker.
