# Standalone Local Viewer & PTZ Server (No Docker Required)

A zero-dependency Python 3 + `go2rtc` local web dashboard for viewing and controlling an **Amcrest ASH21-B-V2** directly over your LAN.

## Setup
1. Download the `go2rtc` binary for your platform from [AlexxIT/go2rtc Releases](https://github.com/AlexxIT/go2rtc/releases) and place it at `bin/go2rtc` (`chmod +x bin/go2rtc`).
   - Example (macOS Apple Silicon):
     ```bash
     mkdir -p bin
     curl -fL https://github.com/AlexxIT/go2rtc/releases/download/v1.11.0/go2rtc_darwin_arm64.tar.gz -o bin/go2rtc.tar.gz
     tar -xzf bin/go2rtc.tar.gz -C bin && mv bin/go2rtc_darwin_arm64 bin/go2rtc && rm bin/go2rtc.tar.gz
     chmod +x bin/go2rtc
     ```
2. Start the local server:
   ```bash
   ./start.sh
   ```
3. Open **http://localhost:8090** in your browser, click **Camera Settings**, click **Discover** (or enter your camera's local IP), enter username `admin` and your camera's local device password, and click **Save & Connect**.
4. Stop anytime with:
   ```bash
   ./stop.sh
   ```
