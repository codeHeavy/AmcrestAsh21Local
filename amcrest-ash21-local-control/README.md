# Amcrest ASH21-B-V2 — 100% Local Control, Viewer & Frigate PTZ Bridge

This project documents everything discovered, reverse-engineered, built, and deployed to take an **Amcrest SmartHome ASH21-B-V2** completely off Amcrest's cloud/app ecosystem — providing both:
- **[`local-viewer/`](./local-viewer/README.md):** A standalone, zero-dependency Python 3 + `go2rtc` local web dashboard (no Docker required) with low-latency H.265 video, 8-way PTZ D-pad, keyboard controls, and presets.
- **[`frigate-unraid/`](./frigate-unraid/UNRAID_SETUP.md):** A Dockerized **ONVIF-to-DVRIP PTZ bridge** + **Frigate NVR** stack for Unraid (or any Docker host) with 1080p recording, AI object detection, and native PTZ controls inside Frigate.

*(All personal identifiers — username paths, serial numbers, MAC addresses, device IDs, server hostnames, credentials, and specific LAN IPs — have been redacted so this report is safe to share.)*

---

## 1. Final System Architecture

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

- **Zero cloud connectivity:** Outbound internet services (DNS / HTTPS / WWW) are blocked at the router (with Pi-hole DNS blocking as an extra layer) and a DHCP reservation keeps the camera on a fixed local IP.
- **Zero external dependencies in custom code:** Every Python module uses **Python 3 standard library only** (`socket`, `struct`, `hashlib`, `json`, `http.server`, `xml.etree.ElementTree`).

---

## 2. Quick Start — Using This With Your Own Camera

### Prerequisites (One-Time Camera Setup)
1. **Initialize the camera once:** The Amcrest ASH21-B-V2 has no built-in web UI for initial Wi-Fi/password setup. Pair it once to your **2.4 GHz Wi-Fi** using the Amcrest Smart Home app (or Ethernet Only Setup → switch to Wi-Fi in app settings) and record the **local device password** you create.
2. **Find & pin its local IP:** Look up the camera's IP in your router (or use the UDP `37810` discovery snippet below) and create a **DHCP Reservation** in your router so its IP doesn't change.
3. **Clone this repo:**
   ```bash
   git clone git@github.com:codeHeavy/SideQuests.git
   cd SideQuests/amcrest-ash21-local-control
   ```

### Option A — Standalone Local Viewer (macOS / Linux, No Docker)
1. Download the `go2rtc` binary for your OS/CPU from [AlexxIT/go2rtc Releases](https://github.com/AlexxIT/go2rtc/releases) into `local-viewer/bin/go2rtc` and make it executable (`chmod +x local-viewer/bin/go2rtc`).
2. Start the local server:
   ```bash
   cd local-viewer
   ./start.sh
   ```
3. Open **http://localhost:8090** in your browser → click **Camera Settings** → click **Discover** (or type your camera's IP), enter username `admin` and your camera's local device password, and click **Save & Connect**.
   - Your credentials are saved only on your machine in `local-viewer/config.json` (`chmod 600`, gitignored).

### Option B — Frigate NVR + PTZ Bridge on Unraid / Docker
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

### Step 3 — Cut Off Cloud Access on Your Router
Once video and Pan/Tilt work locally:
1. Delete the Amcrest mobile app.
2. In your router's firewall/access control, block **outbound internet (WAN) services** (DNS, HTTPS, WWW) for `<YOUR_CAMERA_IP>` — avoid router "All services" IP rules that also block LAN-to-LAN traffic.
3. *(Optional)* If you run **Pi-hole** or **AdGuard Home**, add `<YOUR_CAMERA_IP>` to a blocked group with a wildcard deny rule (`.*`) as a second layer.

---

## 3. How We Figured Everything Out (With Exact Commands)

### A. Discovering the Camera on the LAN
Initial `arp -a` and fast TCP port scans missed the Wi-Fi camera because low-power Wi-Fi cameras can take >400 ms to answer TCP SYN packets. Since Amcrest is an OEM partner of **Dahua**, we broadcast a raw **Dahua `DHDiscover.search` UDP packet on port `37810`**:

```bash
python3 -c '
import json, socket
body = json.dumps({"method": "DHDiscover.search", "params": {"mac": "", "uni": 1}}).encode()
pkt = (
    b"\x20\x00\x00\x00DHIP\x00\x00\x00\x00\x00\x00\x00\x00"
    + len(body).to_bytes(4, "little") + b"\x00\x00\x00\x00"
    + len(body).to_bytes(4, "little") + b"\x00\x00\x00\x00"
    + body
)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
s.settimeout(3.0)
s.sendto(pkt, ("255.255.255.255", 37810))
s.sendto(pkt, ("239.255.255.251", 37810))
while True:
    try:
        data, addr = s.recvfrom(8192)
        print(addr, data[32:].decode(errors="ignore"))
    except socket.timeout:
        break
'
```

The camera replied immediately with `DeviceType: ASH21-B-V2`, firmware `2.680.00AC008.0.R`, `HttpPort: 80`, and `Port: 37777`. We then probed open TCP ports:

```bash
python3 -c '
import socket
for p in [80, 443, 554, 8080, 8899, 37777]:
    s = socket.socket(); s.settimeout(2)
    try:
        s.connect(("<CAMERA_IP>", p))
        print(p, "OPEN")
    except Exception as e:
        print(p, e)
    finally:
        s.close()
'
# Result: 80 OPEN, 554 OPEN, 37777 OPEN (443/8080/8899 refused)
```

---

### B. Solving the RTSP `403 Forbidden` Quirk
Standard Amcrest RTSP URLs (`/cam/realmonitor?channel=1&subtype=0`) caused `go2rtc` to fail with `streams: wrong response on DESCRIBE`:

```bash
curl -sS "http://127.0.0.1:1984/api/streams?src=amcrest_hd&video=all&audio=all"
# Result: streams: wrong response on DESCRIBE
```

We queried the camera's own ONVIF Media service (`trt:GetStreamUri`) using SOAP:

```xml
<trt:GetStreamUri>
  <trt:StreamSetup>
    <tt:Stream>RTP-Unicast</tt:Stream>
    <tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>
  </trt:StreamSetup>
  <trt:ProfileToken>Profile000</trt:ProfileToken>
</trt:GetStreamUri>
```

That returned the exact required URI suffix (`&unicast=true&proto=Onvif`):
```text
rtsp://<CAMERA_IP>:554/cam/realmonitor?channel=1&subtype=0&unicast=true&proto=Onvif
```

Testing RTSP `DESCRIBE` with Digest auth side-by-side confirmed the difference:
```bash
python3 -c '
import hashlib, re, socket
ip, user, pwd = "<CAMERA_IP>", "admin", "<PASS>"
for path in [
    "/cam/realmonitor?channel=1&subtype=0",
    "/cam/realmonitor?channel=1&subtype=0&unicast=true&proto=Onvif",
]:
    url = f"rtsp://{ip}:554{path}"
    s = socket.socket(); s.settimeout(3); s.connect((ip, 554))
    s.sendall(f"DESCRIBE {url} RTSP/1.0\r\nCSeq: 1\r\nAccept: application/sdp\r\n\r\n".encode())
    r1 = s.recv(2048).decode(errors="ignore")
    realm = re.search(r"realm=\"([^\"]+)\"", r1).group(1)
    nonce = re.search(r"nonce=\"([^\"]+)\"", r1).group(1)
    ha1 = hashlib.md5(f"{user}:{realm}:{pwd}".encode()).hexdigest()
    ha2 = hashlib.md5(f"DESCRIBE:{url}".encode()).hexdigest()
    resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
    auth = f"Digest username=\"{user}\", realm=\"{realm}\", nonce=\"{nonce}\", uri=\"{url}\", response=\"{resp}\""
    s.sendall(f"DESCRIBE {url} RTSP/1.0\r\nCSeq: 2\r\nAccept: application/sdp\r\nAuthorization: {auth}\r\n\r\n".encode())
    print(path, "->", s.recv(512).decode(errors="ignore").splitlines()[0])
    s.close()
'
# /cam/realmonitor?channel=1&subtype=0                          -> RTSP/1.0 403 Forbidden
# /cam/realmonitor?channel=1&subtype=0&unicast=true&proto=Onvif -> RTSP/1.0 200 OK
```

Verifying the active codecs via `go2rtc`:
```bash
curl -fsS "http://127.0.0.1:1984/api/streams?src=amcrest_hd&video=all&audio=all"
# Confirmed: video = 1920x1080 H.265 (HEVC) @ 30 fps, audio = AAC-LC 16 kHz mono
```

---

### C. Proving ONVIF PTZ & HTTP CGI Are Stripped
1. **ONVIF service enumeration** via `tds:GetServices` (`IncludeCapability=false`) returned only `device_service`, `imaging_service`, `media_service`, `media2_service`, `event_service`, and `deviceIO_service` — **no `ptz_service`**.
2. Sending `tptz:ContinuousMove` / `tptz:RelativeMove` / `tptz:Stop` to `/onvif/ptz_service` returned HTTP 200 with an embedded SOAP `<Fault>`:
   ```xml
   <s:Reason><s:Text xml:lang="en">This optional method is not implemented</s:Text></s:Reason>
   ```
3. Testing legacy Dahua/Amcrest HTTP CGI endpoints with Digest auth timed out:
   ```bash
   curl --digest -u "admin:<PASS>" --max-time 3 "http://<CAMERA_IP>/cgi-bin/ptz.cgi?action=getStatus&channel=1"
   # Result: timed out
   ```

---

### D. Cracking Local PTZ Over Dahua TCP Port `37777`
1. **Probing TCP `37777`** with a 32-byte `0xa0` login challenge packet immediately returned an `0xb0` challenge (`Realm:` + `Random:`):
   ```python
   # Stage 1 (Challenge Request): trailer 05 02 00 01 00 00 a1 aa
   hdr = bytearray(32)
   hdr[0], hdr[1], hdr[3] = 0xA0, 0x05, 0x60
   struct.pack_into("<I", hdr, 4, len(b"admin&&"))
   hdr[8:13] = b"admin"
   hdr[24:32] = b"\x05\x02\x00\x01\x00\x00\xa1\xaa"
   s.sendall(bytes(hdr) + b"admin&&")
   # Reply (0xb0): "Realm:Login to <DEVICE_ID>\r\nRandom:<nonce>d\r\n"
   ```
2. **Stage 2 Authentication** required concatenating **both** Dahua Gen2 double-MD5 and Gen1 compressed-MD5 hashes (`64` hex chars) with trailer `05 02 00 08 01 00 a1 aa`:
   ```python
   gen2_pwd = hashlib.md5(f"{user}:{realm}:{pwd}".encode("latin-1")).hexdigest().upper()
   gen2 = hashlib.md5(f"{user}:{rand}:{gen2_pwd}".encode("latin-1")).hexdigest().upper()
   gen1 = hashlib.md5(f"{user}:{rand}:{dahua_gen1_hash(pwd)}".encode("latin-1")).hexdigest().upper()
   payload = f"{user}&&{gen2}{gen1}".encode("latin-1")
   # Reply (0xb0): hdr[8] == 0x00 (LOGIN SUCCESS), session_id = struct.unpack_from("<I", r2, 16)[0]
   ```
3. **Driving the motors via `0xf6` binary-framed JSON-RPC:**
   Legacy `0x12` binary PTZ packets were ACKed by the socket (`12 00 00 78...`) without turning the motors. Switching to **`0xf6` JSON-RPC** over the same authenticated port `37777` socket physically moved the camera:
   ```python
   # 32-byte 0xf6 header:
   # [0]=0xf6, [4:8]=len(body), [8:12]=req_id, [16:20]=len(body), [24:28]=session_id
   rpc_f6("ptz.factory.instance", {"channel": 0})
   # -> {"result": 2, "params": None, "id": 2, "session": <id>}

   rpc_f6("ptz.start", {"code": "Right", "arg1": 0, "arg2": 4, "arg3": 0}, obj_id=2)
   # -> {"result": True, ...}  (camera physically pans right)

   rpc_f6("ptz.stop", {"code": "Right", "arg1": 0, "arg2": 4, "arg3": 0}, obj_id=2)
   # -> {"result": True, ...}  (camera stops)
   ```

---

### E. Deploying to Unraid & Debugging Frigate's ONVIF Handshake
1. **Unraid host & hardware inspection:**
   ```bash
   ssh -i ~/.ssh/id_ed25519 root@<UNRAID_IP> "
     uname -a
     docker --version && docker compose version
     ls -la /boot/config/plugins/compose.manager/projects
     ls -la /dev/dri 2>/dev/null || echo 'no /dev/dri'
     docker ps --format '{{.Names}}\t{{.Ports}}'
     ls /mnt/user/
   "
   ```
2. **Deploying & starting the stack:**
   ```bash
   cd /boot/config/plugins/compose.manager/projects/frigate
   docker compose up -d --build
   ```
3. **Debugging Frigate's ONVIF PTZ initialization:**
   Checking Frigate's logs and querying its PTZ endpoint revealed two missing ONVIF XML blocks:
   ```bash
   docker logs frigate 2>&1 | grep -i -E 'onvif|ptz|bridge' | tail -n 30
   curl -sS http://127.0.0.1:5000/api/living_room/ptz/info
   ```
   - First error: `No appropriate Onvif profiles found for camera: living_room` → Fixed by adding `<tt:VideoEncoderConfiguration>` to `GetProfiles` in `onvif_bridge.py`.
   - Second error: `Error during ONVIF initialization for living_room: 'video_source_token'` → Pinpointed by inspecting Frigate's own source inside the container:
     ```bash
     docker exec frigate grep -n -C 12 video_source_token /opt/frigate/frigate/ptz/onvif.py
     ```
     Fixed by adding a `GetVideoSources` SOAP handler returning `<trt:VideoSources token="VS000">`.
4. **Final live verification on Unraid:**
   ```bash
   curl -fsS http://127.0.0.1:5000/api/living_room/ptz/info
   # Result: {"name":"living_room","features":["pt"],"presets":[]}

   curl -sS http://127.0.0.1:5000/api/stats | python3 -c "import sys,json; print(json.dumps(json.load(sys.stdin)['cameras'], indent=2))"
   # Result: camera_fps: 5.1, connection_quality: "excellent", detection_enabled: true
   ```
5. **Clean rename & duplicate removal on Unraid:**
   ```bash
   cd /boot/config/plugins/compose.manager/projects/frigate-amcrest
   docker compose down --remove-orphans
   mv /mnt/user/appdata/frigate-stack/bridge /mnt/user/appdata/frigate/bridge
   rm -rf /mnt/user/appdata/frigate-stack /mnt/user/appdata/amcrest-ptz-bridge
   mv /boot/config/plugins/compose.manager/projects/frigate-amcrest /boot/config/plugins/compose.manager/projects/frigate
   printf 'frigate' > /boot/config/plugins/compose.manager/projects/frigate/name
   docker rmi frigate-amcrest-amcrest-ptz-bridge
   cd /boot/config/plugins/compose.manager/projects/frigate && docker compose up -d --build
   ```

---

## 4. What Each Piece of Code Does

### Unraid Production Stack (`frigate-unraid/`)

| File | Purpose |
| :--- | :--- |
| [`frigate-unraid/bridge/dvrip_ptz.py`](./frigate-unraid/bridge/dvrip_ptz.py) | Pure-Python TCP `37777` client. Implements Dahua `0xa0`/`0xb0` Gen2+Gen1 challenge-response auth, persistent socket reconnect, `0xf6` JSON-RPC framing, `ptz.factory.instance`, 8-way `ptz.start` / `ptz.stop` (speed `1–8`), and preset slots (`GotoPreset`, `SetPreset`, `ClearPreset`). |
| [`frigate-unraid/bridge/onvif_bridge.py`](./frigate-unraid/bridge/onvif_bridge.py) | Lightweight HTTP/SOAP server (port `8088`) implementing the exact ONVIF subset Frigate expects (`GetSystemDateAndTime`, `GetDeviceInformation`, `GetServices`, `GetCapabilities`, `GetVideoSources`, `GetProfiles`, `GetConfigurationOptions`, `ContinuousMove`, `Stop`, `GetPresets`, `GotoPreset`, `SetPreset`, `RemovePreset`). Translates incoming SOAP PTZ calls into `DvripPTZClient` calls on `<CAMERA_IP>:37777`. |
| [`frigate-unraid/bridge/Dockerfile`](./frigate-unraid/bridge/Dockerfile) | Packages `dvrip_ptz.py` and `onvif_bridge.py` on `python:3.12-alpine` (~15 MB image, zero pip installs). |
| [`frigate-unraid/docker-compose.yml`](./frigate-unraid/docker-compose.yml) | Runs `amcrest-ptz-bridge` and `ghcr.io/blakeblackshear/frigate:stable` on the same Docker network (`frigate_default`), mounts `/mnt/user/appdata/frigate/...` and `/mnt/user/data/frigate/media`, and sets Unraid WebUI labels. |
| [`frigate-unraid/frigate/config.yml`](./frigate-unraid/frigate/config.yml) | Configures Frigate's built-in `go2rtc` for `living_room` (1080p main stream) and `living_room_sub` (sub-stream for low-CPU detection), sets motion recording + snapshot retention, and points `onvif:` at `amcrest-ptz-bridge:8088`. |
| [`frigate-unraid/.env.example`](./frigate-unraid/.env.example) | Environment template for camera IP, credentials, and timezone. |
| [`frigate-unraid/deploy_to_unraid.sh`](./frigate-unraid/deploy_to_unraid.sh) | Automated SSH/SCP deployment script that copies the stack, registers it with Unraid's Docker Compose Manager, and starts the containers. |
| [`frigate-unraid/UNRAID_SETUP.md`](./frigate-unraid/UNRAID_SETUP.md) | Step-by-step Unraid deployment and router isolation guide. |

### Standalone Local Viewer (`local-viewer/`)

| File | Purpose |
| :--- | :--- |
| [`local-viewer/server.py`](./local-viewer/server.py) | Standalone Python HTTP server (`localhost:8090`) that manages a local `go2rtc` binary (`localhost:1984`), handles local `config.json` (`0600`), snapshots, LAN discovery, and PTZ REST endpoints. |
| [`local-viewer/dvrip_ptz.py`](./local-viewer/dvrip_ptz.py) | Native Dahua TCP `37777` (`0xf6` JSON-RPC) PTZ controller used by the local server. |
| [`local-viewer/onvif_ptz.py`](./local-viewer/onvif_ptz.py) | Pure-Python ONVIF client + Dahua UDP `37810` (`DHDiscover.search`) LAN camera discovery. |
| [`local-viewer/static/index.html`](./local-viewer/static/index.html) | Dark-mode local dashboard with MSE/WebRTC live player (muted by default with an audio toggle to prevent mic-to-speaker feedback), 8-way PTZ D-pad, WASD/Arrow key support, tap-to-nudge mode, and preset manager. |
| [`local-viewer/config.example.json`](./local-viewer/config.example.json) | Sanitized example configuration file. |
| [`local-viewer/start.sh`](./local-viewer/start.sh) / [`local-viewer/stop.sh`](./local-viewer/stop.sh) | Helper scripts to start/stop the standalone local viewer anytime. |
| [`local-viewer/README.md`](./local-viewer/README.md) | Quick-start instructions including downloading `go2rtc`. |

---

## 5. Reference Deployment Summary

- **Compose Manager Stack:** `/boot/config/plugins/compose.manager/projects/frigate` (`name: frigate`)
- **Appdata Directory:** `/mnt/user/appdata/frigate/` (`bridge/`, `config/`, `ptz-bridge/`)
- **Recordings Directory:** `/mnt/user/data/frigate/media/`
- **Frigate URLs:**
  - LAN HTTP: `http://<UNRAID_IP>:5000`
  - Authenticated HTTPS: `https://<UNRAID_IP>:8971`
- **Network Isolation:** Router **Service mode** outbound block (DNS / HTTPS / WWW) + DHCP reservation + Pi-hole DNS blocking, keeping local LAN traffic (`<CAMERA_IP>` ↔ `<UNRAID_IP>`) unrestricted while blocking cloud access.
