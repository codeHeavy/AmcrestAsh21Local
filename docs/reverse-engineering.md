# Reverse-Engineering & Investigation Log — Amcrest ASH21-B-V2

This document records how the **Amcrest SmartHome ASH21-B-V2** (Firmware `2.680.00AC008.0.R`) was discovered, probed, and unlocked for 100% local RTSP streaming and Pan/Tilt control — including every command, SOAP payload, and binary packet used along the way.

*(All personal identifiers — usernames, serial numbers, MAC addresses, device IDs, hostnames, credentials, and specific LAN IPs — have been replaced with generic placeholders.)*

---

## 1. Discovering the Camera on the LAN
Initial `arp -a` and fast TCP port scans missed the Wi-Fi camera because low-power Wi-Fi cameras can take >400 ms to answer TCP SYN packets. Since Amcrest is an OEM partner of **Dahua**, broadcasting a raw **Dahua `DHDiscover.search` UDP packet on port `37810`** located it immediately:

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

The camera replied with `DeviceType: ASH21-B-V2`, firmware `2.680.00AC008.0.R`, `HttpPort: 80`, and `Port: 37777`. Probing open TCP ports:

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

## 2. Solving the RTSP `403 Forbidden` Quirk
Standard Amcrest RTSP URLs (`/cam/realmonitor?channel=1&subtype=0`) caused `go2rtc` to fail with `streams: wrong response on DESCRIBE`:

```bash
curl -sS "http://127.0.0.1:1984/api/streams?src=amcrest_hd&video=all&audio=all"
# Result: streams: wrong response on DESCRIBE
```

Querying the camera's own ONVIF Media service (`trt:GetStreamUri`) via SOAP:

```xml
<trt:GetStreamUri>
  <trt:StreamSetup>
    <tt:Stream>RTP-Unicast</tt:Stream>
    <tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>
  </trt:StreamSetup>
  <trt:ProfileToken>Profile000</trt:ProfileToken>
</trt:GetStreamUri>
```

That returned the required query suffix (`&unicast=true&proto=Onvif`):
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

## 3. Why Custom Firmware Was Not Used
- Hardware analysis showed the **ASH21-B-V2** uses a **SigmaStar ARM SoC** with 8 MB flash and a vendor-signed Dahua bootloader (Security Baseline 2.1).
- **Thingino** only supports Ingenic MIPS SoCs; **OpenIPC** would require physical disassembly and SPI/UART flash dumping with brick risk. Keeping stock firmware + blocking WAN access at the router/DNS layer achieves full local isolation with zero hardware risk.

---

## 4. Proving ONVIF PTZ & HTTP CGI Are Stripped
1. **ONVIF service enumeration** (`tds:GetServices` with `IncludeCapability=false`) listed only `device_service`, `imaging_service`, `media_service`, `media2_service`, `event_service`, and `deviceIO_service` — **no `ptz_service`**.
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

## 5. Cracking Local PTZ Over Dahua TCP Port `37777`
1. **Stage 1 Challenge (`0xa0` → `0xb0`):**
   ```python
   # Trailer 05 02 00 01 00 00 a1 aa requests Realm + Random challenge
   hdr = bytearray(32)
   hdr[0], hdr[1], hdr[3] = 0xA0, 0x05, 0x60
   struct.pack_into("<I", hdr, 4, len(b"admin&&"))
   hdr[8:13] = b"admin"
   hdr[24:32] = b"\x05\x02\x00\x01\x00\x00\xa1\xaa"
   s.sendall(bytes(hdr) + b"admin&&")
   # Reply (0xb0): "Realm:Login to <DEVICE_ID>\r\nRandom:<nonce>d\r\n"
   ```
2. **Stage 2 Authentication (`0xa0` with trailer `05 02 00 08 01 00 a1 aa`):**
   Required concatenating **both** Dahua Gen2 double-MD5 and Gen1 compressed-MD5 hashes (64 hex chars):
   ```python
   gen2_pwd = hashlib.md5(f"{user}:{realm}:{pwd}".encode("latin-1")).hexdigest().upper()
   gen2 = hashlib.md5(f"{user}:{rand}:{gen2_pwd}".encode("latin-1")).hexdigest().upper()
   gen1 = hashlib.md5(f"{user}:{rand}:{dahua_gen1_hash(pwd)}".encode("latin-1")).hexdigest().upper()
   payload = f"{user}&&{gen2}{gen1}".encode("latin-1")
   # Reply (0xb0): hdr[8] == 0x00 (LOGIN SUCCESS), session_id = struct.unpack_from("<I", r2, 16)[0]
   ```
3. **Driving the motors via `0xf6` binary-framed JSON-RPC:**
   Legacy `0x12` binary PTZ packets were ACKed by the socket (`12 00 00 78...`) without driving the stepper motors. Switching to **`0xf6` JSON-RPC** over the same authenticated port `37777` socket moved the camera:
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

## 6. Debugging Frigate's ONVIF PTZ Integration
During live deployment against Frigate on Unraid, checking Frigate's logs and querying its PTZ endpoint uncovered two strict ONVIF schema checks inside Frigate:

```bash
docker logs frigate 2>&1 | grep -i -E 'onvif|ptz|bridge' | tail -n 30
curl -sS http://127.0.0.1:5000/api/living_room/ptz/info
```

1. `No appropriate Onvif profiles found for camera: living_room` → Fixed by adding `<tt:VideoEncoderConfiguration>` inside `GetProfiles` in `onvif_bridge.py`.
2. `Error during ONVIF initialization for living_room: 'video_source_token'` → Pinpointed by inspecting Frigate's source inside the container:
   ```bash
   docker exec frigate grep -n -C 12 video_source_token /opt/frigate/frigate/ptz/onvif.py
   ```
   Fixed by implementing `GetVideoSources` returning `<trt:VideoSources token="VS000">`.

Final verification on Unraid:
```bash
curl -fsS http://127.0.0.1:5000/api/living_room/ptz/info
# Result: {"name":"living_room","features":["pt"],"presets":[]}

curl -sS http://127.0.0.1:5000/api/stats | python3 -c "import sys,json; print(json.dumps(json.load(sys.stdin)['cameras'], indent=2))"
# Result: camera_fps: 5.1, connection_quality: "excellent", detection_enabled: true
```
