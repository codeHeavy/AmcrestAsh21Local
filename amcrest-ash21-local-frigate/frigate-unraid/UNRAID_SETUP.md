# Hosting Amcrest ASH21-B-V2 on Unraid with Frigate + PTZ Bridge

This bundle runs two lightweight containers on your Unraid server:
1. **`amcrest-ptz-bridge`** (~15 MB Python Alpine container): Exposes a standard ONVIF PTZ endpoint on port `8088` and translates Frigate's Pan/Tilt/Preset commands into the ASH21-B-V2's native Dahua `0xf6` JSON-RPC protocol over TCP port `37777`.
2. **`frigate`**: Pulls your camera's 1080p main stream + sub-stream over local RTSP (`&unicast=true&proto=Onvif`), runs local object detection & recording, and connects its native PTZ UI to `amcrest-ptz-bridge`.

## Step 1: Copy This Folder to Unraid
Copy the `frigate-unraid/` folder to your Unraid server (via SMB or `scp`), for example into:
```text
/mnt/user/appdata/frigate/
```
And copy `frigate/config.yml` to:
```text
/mnt/user/appdata/frigate/config/config.yml
```
(Create `/mnt/user/frigate/media` as a share or folder for recordings.)

Example `scp` from this Mac:
```bash
scp -r ./frigate-unraid root@<UNRAID_IP>:/mnt/user/appdata/frigate
```

## Step 2: Set Your Camera Password in `.env`
On Unraid (Terminal / SSH):
```bash
cd /mnt/user/appdata/frigate
mkdir -p /mnt/user/appdata/frigate/config /mnt/user/frigate/media /mnt/user/appdata/frigate/ptz-bridge
cp frigate/config.yml /mnt/user/appdata/frigate/config/config.yml
cp .env.example .env
nano .env   # Set CAM_PASS to your camera's local device password
chmod 600 .env
```

## Step 3: Start the Stack on Unraid
- **Option A (Unraid Terminal / SSH):**
  ```bash
  cd /mnt/user/appdata/frigate
  docker compose up -d --build
  ```
- **Option B (Unraid Docker Compose Manager plugin):**
  1. Install **Docker Compose Manager** from Community Applications if you don't already have it.
  2. Click **Add New Stack**, point it to `/mnt/user/appdata/frigate`, and click **Compose Up**.

## Step 4: Open Frigate
- Open **`http://<UNRAID_IP>:5000`** (or `https://<UNRAID_IP>:8971`) in your browser.
- Click your `living_room` camera — you'll see the live 1080p feed AND working **Pan / Tilt / Preset** buttons inside Frigate's UI!

## Step 5: Air-Gap the Camera on Your Router
1. Open your router admin panel (`http://192.168.1.1`).
2. Add a **DHCP Reservation** pinning Wi-Fi MAC `XX:XX:XX:XX:XX:XX` to `192.168.1.100`.
3. Add a **Firewall / Parental Control rule** blocking WAN (internet) access for `192.168.1.100`.

## Notes
- **Hardware acceleration on Unraid:** If your Unraid server has an Intel iGPU (QuickSync) or a Google Coral TPU, uncomment the `devices:` block in `docker-compose.yml` and enable `hwaccel_args: preset-vaapi` in `config.yml`.
- **Special characters in password:** If your camera password contains `@`, `#`, `:`, or `/`, URL-encode those characters in `FRIGATE_CAM_PASS` inside `config.yml`'s RTSP URL (keep the raw password in `CAM_PASS` for `amcrest-ptz-bridge`).
