# SideQuests

A collection of hardware reverse-engineering, self-hosting, and local-first side quests.

## Projects

- **[amcrest-ash21-local-control](./amcrest-ash21-local-control/README.md)** — Running an Amcrest SmartHome ASH21-B-V2 100% locally (cloud-free) by reverse-engineering its Dahua TCP `37777` (`0xf6` JSON-RPC) PTZ protocol. Includes both a **zero-dependency standalone local web viewer** (`local-viewer/`) and a **Dockerized ONVIF-to-DVRIP PTZ bridge + Frigate NVR stack for Unraid** (`frigate-unraid/`).
