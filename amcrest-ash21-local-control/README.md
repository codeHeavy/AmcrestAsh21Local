# Amcrest ASH21-B-V2 — 100% Local Control, Viewer & Frigate PTZ Bridge

Run an **Amcrest SmartHome ASH21-B-V2** completely off Amcrest's cloud and mobile app with 100% local RTSP video and Pan/Tilt control.

Includes two ready-to-use setups:
- **[`local-viewer/`](./local-viewer/README.md):** Standalone, zero-dependency Python 3 + `go2rtc` local web dashboard (no Docker required) with low-latency H.265 video, 8-way PTZ D-pad, keyboard controls, and presets.
- **[`frigate-unraid/`](./frigate-unraid/UNRAID_SETUP.md):** Dockerized **ONVIF-to-DVRIP PTZ bridge** + **Frigate NVR** stack for Unraid (or any Docker host) with 1080p recording, AI object detection, and native PTZ controls inside Frigate.

> Want the full protocol deep-dive (UDP `37810` discovery, RTSP `&unicast=true&proto=Onvif`, Dahua `0xa0`/`0xb0` + `0xf6` TCP `37777` PTZ reverse-engineering, and Frigate ONVIF debugging commands)? See **[`docs/reverse-engineering.md`](./docs/reverse-engineering.md)**.

---

## Architecture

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

---

## Quick Start — Using This With Your Own Camera

### 1. Prerequisites (One-Time Camera Setup)
1. **Initialize the camera once:** The Amcrest ASH21-B-V2 has no built-in web UI for initial Wi-Fi/password setup. Pair it once to your **2.4 GHz Wi-Fi** using the Amcrest Smart Home app (or Ethernet Only Setup → switch to Wi-Fi in app settings) and record the **local device password** you create.
2. **Find & pin its local IP:** Look up the camera's IP in your router (or use the `Discover` button in `local-viewer`) and create a **DHCP Reservation** in your router so its IP doesn't change.
3. **Clone this repo:**
   ```bash
   git clone git@github.com:codeHeavy/SideQuests.git
   cd SideQuests/amcrest-ash21-local-control
   ```

### 2. Option A — Standalone Local Viewer (macOS / Linux, No Docker)
1. Download the `go2rtc` binary for your OS/CPU from [AlexxIT/go2rtc Releases](https://github.com/AlexxIT/go2rtc/releases) into `local-viewer/bin/go2rtc` and make it executable (`chmod +x local-viewer/bin/go2rtc`).
2. Start the local server:
   ```bash
   cd local-viewer
   ./start.sh
   ```
3. Open **http://localhost:8090** → click **Camera Settings** → click **Discover** (or type your camera's IP), enter username `admin` and your camera's local device password, and click **Save & Connect**.
   - Credentials are stored only on your machine in `local-viewer/config.json` (`chmod 600`, gitignored).

### 3. Option B — Frigate NVR + PTZ Bridge on Unraid / Docker
1. Copy the example environment file and fill in your own camera details:
   ```bash
   cd frigate-unraid
   cp .env.example .env
   chmod 600 .env
   ```
   Edit `.env`:
   ```dotenv
   CAM_IP=192.168.1.100                  # Your camera's local IP
   CAM_USER=admin                        # Usually admin
   CAM_PASS=YourDevicePassword           # Raw local device password (used by PTZ bridge)
   RTSP_PASS=YourDevicePassword          # URL-encode special chars (@, #, :, /) if any
   TZ=America/Los_Angeles                # Your timezone
   ```
2. **On any Docker host:**
   - Adjust the volume paths in `docker-compose.yml` if you are not on Unraid (defaults use `/mnt/user/appdata/frigate/...` and `/mnt/user/data/frigate/media`).
   - Copy `frigate/config.yml` into your Frigate config directory and start both containers:
     ```bash
     docker compose up -d --build
     ```
3. **On Unraid (automated):**
   - Run the deploy script with your Unraid server's IP (automatically registers the `frigate` stack in Unraid's Docker Compose Manager if installed):
     ```bash
     ./deploy_to_unraid.sh <YOUR_UNRAID_IP>
     ```
4. Open **`http://<YOUR_SERVER_IP>:5000`** (or `https://<YOUR_SERVER_IP>:8971`) — your `living_room` camera will stream 1080p video with working Pan/Tilt buttons inside Frigate.

### 4. Cut Off Cloud Access on Your Router
Once video and Pan/Tilt work locally:
1. Delete the Amcrest mobile app.
2. In your router's firewall/access control, block **outbound internet (WAN) services** (DNS, HTTPS, WWW) for `<YOUR_CAMERA_IP>` — avoid router "All services" IP rules that also block LAN-to-LAN traffic.
3. *(Optional)* If you run **Pi-hole** or **AdGuard Home**, add `<YOUR_CAMERA_IP>` to a blocked group with a wildcard deny rule (`.*`) as a second layer.

---

## Project Files

### Frigate + ONVIF-to-DVRIP PTZ Bridge (`frigate-unraid/`)

| File | Purpose |
| :--- | :--- |
| [`frigate-unraid/bridge/dvrip_ptz.py`](./frigate-unraid/bridge/dvrip_ptz.py) | Pure-Python TCP `37777` client (Dahua `0xa0`/`0xb0` Gen2+Gen1 auth, persistent socket, `0xf6` JSON-RPC `ptz.start`/`ptz.stop`/presets). |
| [`frigate-unraid/bridge/onvif_bridge.py`](./frigate-unraid/bridge/onvif_bridge.py) | Lightweight ONVIF SOAP server (port `8088`) translating Frigate's ONVIF PTZ calls into `DvripPTZClient` commands on `<CAMERA_IP>:37777`. |
| [`frigate-unraid/bridge/Dockerfile`](./frigate-unraid/bridge/Dockerfile) | Packages the PTZ bridge on `python:3.12-alpine` (~15 MB image, zero pip installs). |
| [`frigate-unraid/docker-compose.yml`](./frigate-unraid/docker-compose.yml) | Runs `amcrest-ptz-bridge` and `frigate:stable` together on Unraid/Docker. |
| [`frigate-unraid/frigate/config.yml`](./frigate-unraid/frigate/config.yml) | Frigate config with `go2rtc` 1080p/sub-stream URLs (`&unicast=true&proto=Onvif`), motion recording, detection, and ONVIF bridge config. |
| [`frigate-unraid/.env.example`](./frigate-unraid/.env.example) | Template for camera IP, credentials, and timezone. |
| [`frigate-unraid/deploy_to_unraid.sh`](./frigate-unraid/deploy_to_unraid.sh) | One-command SSH/SCP deployment script for Unraid + Docker Compose Manager. |
| [`frigate-unraid/UNRAID_SETUP.md`](./frigate-unraid/UNRAID_SETUP.md) | Unraid-specific deployment and router isolation guide. |

### Standalone Local Viewer (`local-viewer/`)

| File | Purpose |
| :--- | :--- |
| [`local-viewer/server.py`](./local-viewer/server.py) | Pure-Python HTTP server (`localhost:8090`) managing `go2rtc`, local `config.json` (`0600`), snapshots, LAN discovery, and PTZ APIs. |
| [`local-viewer/dvrip_ptz.py`](./local-viewer/dvrip_ptz.py) | Native Dahua TCP `37777` (`0xf6` JSON-RPC) PTZ controller. |
| [`local-viewer/onvif_ptz.py`](./local-viewer/onvif_ptz.py) | Pure-Python ONVIF client + Dahua UDP `37810` LAN discovery. |
| [`local-viewer/static/index.html`](./local-viewer/static/index.html) | Dark-mode local dashboard (MSE/WebRTC player muted by default with audio toggle, 8-way PTZ D-pad, WASD/Arrow keys, nudge mode, presets). |
| [`local-viewer/config.example.json`](./local-viewer/config.example.json) | Example local configuration file. |
| [`local-viewer/start.sh`](./local-viewer/start.sh) / [`local-viewer/stop.sh`](./local-viewer/stop.sh) | Start/stop helper scripts. |
| [`local-viewer/README.md`](./local-viewer/README.md) | Local viewer quick-start guide. |

### Documentation (`docs/`)

| File | Purpose |
| :--- | :--- |
| [`docs/reverse-engineering.md`](./docs/reverse-engineering.md) | Full investigation log with exact discovery, RTSP, ONVIF, Dahua `37777`, and Frigate debugging commands. |
