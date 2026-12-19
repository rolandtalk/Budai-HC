# Budai Cam Project Summary 2026 Dec

**Event outcome.** The Budai project was completed successfully, as confirmed by the project owner. The exact event dates, final crossing totals, and recording coverage are not confirmed in the records used here.

This record uses the final topology documented in the Budai and HC2 repositories. The earlier handover describes a previous deployment in which ROPI handled CCB3 and ROPICOMM hosted the sites. [HC2 benchmarking handover](https://github.com/rolandtalk/HC2-benchmarking/blob/main/HANDOVER.md)

## Event system

| Station | Camera | Recognition and counting | Reporting ID |
|---|---|---|---|
| Front gate 前門 | CCB2, IMX708 carrier | HC2 on ROPIONE, Hailo‑8 | `ropione-ccb2` |
| Side gate 側門 | CCB3, IMX708 carrier | HC2 on ROPITWO, Hailo‑10H | `ropi-ccb3` |

```text
CCB2 → ROPIONE HC2  → front-gate exporter ─┐
                                          ├─ Tailscale → Budai-HC on ROPICOMM-NEW
CCB3 → ROPITWO HC2  → side-gate exporter ──┘                    │
                                                               ├─ cam.usdollar.win (previews and charts)
                                                               └─ local Budai-Stat → camstat.usdollar.win

Ropi Status Mac → SSH, ping and Tailscale status → ropistatus.usdollar.win
```

The CCBs serve MJPEG on TCP `8080`. Each edge Pi performs detection, tracking, and directional crossing counts locally. Its exporter reads the local HC2 worker on `127.0.0.1:8102` about every 20 seconds and delivers authenticated reports and JPEG previews to the hub. The SQLite outbox keeps reports queued when the hub is unreachable. Counting can continue locally while the worker and camera are available. Budai-HC forwards crossing deltas to Budai-Stat on the hub over loopback, and Budai-Stat charts 20-minute intervals.

The side gate retained `ropi-ccb3` to preserve continuity with earlier counts. Camstat also has a historical `ropitwo` series from a previous IMX708 feed. Keep one active exporter per reporting ID.

### Event dashboard snapshot

![Budai Human Counts dashboard showing both gates reporting, camera previews, and traffic charts](docs/budai-cam-event-dashboard.jpg)

Both gates were reporting when this screenshot was taken. The dashboard displayed **22,569 total crossings**, with 12,221 in the A → B direction and 10,348 in the B → A direction. These are the counts visible at capture time.

## Sites and data

| Site | Role | Origin and storage |
|---|---|---|
| [Ropi Status](https://ropistatus.usdollar.win/) | Device reachability, Wi-Fi SSID, Tailscale state and IPv4, network history, and CCB battery telemetry | Python app on a Mac at `127.0.0.1:8766`. HTTPS uses a secure session cookie and a local dashboard passkey. Network history is stored in `network-history.sqlite3`. |
| [Budai monitor and dashboard](https://cam.usdollar.win/) | Both gates’ previews, live status, traffic charts, and totals | Budai-HC on ROPICOMM-NEW at `:8300`, exposed through Cloudflare. Report storage is `~/Budai-HC/budai-hc.db` and current images are in `~/Budai-HC/previews/`, subject to deployment overrides. |
| [Camstat](https://camstat.usdollar.win/) | Standalone traffic charts and historical source series | Budai-Stat on ROPICOMM-NEW at `:8310`, exposed through Cloudflare. Database defaults to `~/Budai-Stat/budai-stat.db`. |
| [HC3 PWA](https://hc3.usdollar.win/) | Installable mobile app for exhibition sweeps | Hosted on a Mac behind a Cloudflare Tunnel, with auto-start via `win.usdollar.hc3.http.plist`, according to the Dec 13 development notes. |

Ropi Status polls every 30 seconds. Its inventory is in `pis.json`. It matches inventory names against the Mac’s Tailscale peer list and collects Wi-Fi status by noninteractive SSH as `ropi`. The CCB battery and journal reporter can use a dedicated SSH key restricted to the read-only reporter command. This site monitors device health independently of the Budai report pipeline.

The Budai dashboard has a public view and an owner sign-in at `/operator` for controls such as **Open HC2** and **Remark**. The hub uses `budai-hc.service` and `budai-stat.service` as systemd user units. Documented deployments use `~/.local/budai-runtime` on ROPICOMM-NEW.

## HC2 and HC3 application inventory

| Application or instance | Host and function | Deployment evidence |
|---|---|---|
| HC2 front gate | ROPIONE + CCB2, Hailo‑8, carrier mode `ea` | The final HC2 repository documents the pairing. The ingress template routes `hc2ropione.usdollar.win` to ROPIONE port `3004`. The front-gate exporter runs as `budai-exporter.service` with `~/.config/budai/exporter.env`. |
| HC2 side gate | ROPITWO + CCB3, Hailo‑10H, carrier mode `device1` | The worker reported YOLOv8m. The active user units observed were `budai-hc2.service`, `hc2-web.service`, and `budai-exporter-ccb3.service`. The latter reads `~/.config/budai/exporter-ccb3.env`. [Side-gate HC2 UI](https://hc2ropitwo.usdollar.win/) |
| HC2 earlier configuration | ROPI + CCB3, with ROPIHUNG used as a temporary replacement earlier in the project | Superseded by the final ROPITWO pairing. This explains the retained side-gate reporting ID. |
| HC3 PWA | Mobile exhibition sweeps. MediaPipe detects seated, standing, and walking people across the full frame. | Developed Dec 12–13, 2026 for Pixel 7 Pro. The Mac serves the PWA over HTTPS. Counting runs on the phone, without a crossing line, and stays local to the device. |
| HC3 Pixel 0.3 | Native Android preview app installed on Pixel 7 Pro. Tensor TPU inference and green detection boxes. | The Dec 13 development notes report the installation and controlled timing tests. Live timing and battery use remained to be verified. |

Both final HC2 stations are documented as using the head position for line-crossing counts. They preserve local state and export matched annotated previews when available. HC2 also supports local IMX708 CSI input and legacy USB/RTSP sources. [Ingress template](https://github.com/rolandtalk/Budai-HC/blob/main/deploy/cloudflared.example.yml)

### How HC3 works

- **Exhibition sweep.** Walk through the hall with the phone camera running. HC3 saves a snapshot for each counted entry, filters repeat sightings within 60 seconds, and provides a review screen after the sweep. Video recording is optional. HC3 does not send its counts to Budai-HC or Camstat. Event-day use at Budai is unconfirmed.
- **PWA development.** On Dec 12 the initial full-frame people counter became an exhibition-sweep app. On Dec 13 it was published over HTTPS, with fixes for Samsung camera access and slow detector loading. The first 30 seconds of the ISLE 2026 test clip yielded **22 counted, 2 skipped, and 11 held for review**. These are clip-test results.
- **Native Pixel build.** HC3 Pixel was built on Dec 13 to use the Pixel 7 Pro’s Tensor TPU. The development notes report about **2.1 ms per inference on TPU** and **15.2 ms on CPU**. Version 0.3 reduced the overlay update interval from roughly **83–100 ms to 52 ms** in controlled tests.
- **Project location.** The development Mac’s project folder is `/Users/rh/Documents/ChatGPT/Budai Cam/HC3`. The preview APK is `pixel-android/HC3-Pixel-preview.apk` within that folder. The workflow is recorded in the Codex chat **HC3 PWA for Pixel 7** (`01a26a75-d45c-7cd0-8438-904ce2af2df7`). These paths and results come from the supplied development notes.

## GitHub repositories

- Device reachability, SSH and Tailscale status, and camera battery monitoring. [ropistatus](https://github.com/rolandtalk/ropistatus)
- Event dashboard, report hub, and edge exporter. [Budai-HC](https://github.com/rolandtalk/Budai-HC)
- Camstat traffic charts and historical crossing data. [Budai-Stat](https://github.com/rolandtalk/Budai-Stat)
- HC2 recognition, crossing counts, and web UI for both gates. [Human-Count-II-for-Pi](https://github.com/rolandtalk/Human-Count-II-for-Pi)
- CCB2 and CCB3 camera streaming software. [Human-Count-Camera-Carrier](https://github.com/rolandtalk/Human-Count-Camera-Carrier)
- HC3 exhibition-sweep PWA and native HC3 Pixel Android source, including model files and build instructions. [HC3](https://github.com/rolandtalk/HC3)

## SSH and Tailscale connections

Tailscale (TS) provides stable names and addresses across site networks. SSH administration uses the `ropi` account and a separately managed SSH identity. Reachability in Tailscale and successful SSH login are separate checks.

| Machine | MagicDNS hostname | Tailscale IPv4 |
|---|---|---|
| ROPIONE | `ropione.tail0dcc57.ts.net` | `100.93.170.90` |
| ROPITWO | `ropitwo.tail0dcc57.ts.net` | `100.110.172.123` |
| ROPICOMM-NEW | `ropicomm-new.tail0dcc57.ts.net` | `100.106.124.81` |
| CCB2 | `ccb2.tail0dcc57.ts.net` | `100.97.180.126` |
| CCB3 | `ccb3.tail0dcc57.ts.net` | `100.68.7.109` |
| ROPI | `ropi.tail0dcc57.ts.net` | `100.92.77.2` |
| ROPIHUNG | `ropihung.tail0dcc57.ts.net` | `100.114.139.11` |
| LIGRO‑Mac‑Mini | `ligro-mac-mini.tail0dcc57.ts.net` | `100.110.180.91` |

```sh
tailscale status
tailscale ping ropitwo
ssh ropi@ropitwo.tail0dcc57.ts.net
ssh ropi@ropione.tail0dcc57.ts.net
ssh ropi@ropicomm-new.tail0dcc57.ts.net
```

The ROPITWO exporter was verified to target `http://ropicomm-new.tail0dcc57.ts.net:8300`. The ROPIONE template uses the same hub. The final hub and UI route mappings are documented in the ingress example. Older LAN addresses can change when moving between networks.

## LIGRO network and code publishing

- **LIGRO‑Mac‑Mini** is the development Mac where the HC3 PWA and Pixel Android source were found. SSH over Tailscale uses the macOS account `rh`: `ssh rh@ligro-mac-mini.tail0dcc57.ts.net`.
- **LIGRO router** is the Mac’s local internet gateway. The Mac’s default route showed `192.168.31.1` on `en1` during verification. Use the Mac’s MagicDNS name for remote SSH if the LAN addressing changes.

1. **Edit and publish source.** SSH to LIGRO‑Mac‑Mini, edit in a checkout of the relevant GitHub repo, test, then commit and push. Use `rolandtalk/Budai-HC` for the dashboard and `rolandtalk/HC3` for the mobile app.
2. **Deploy the dashboard.** Update the Budai-HC checkout on ROPICOMM‑NEW from the selected commit, restart the `budai-hc.service` user service, and verify `cam.usdollar.win`. For Camstat changes, update Budai-Stat and restart `budai-stat.service`.
3. **Deploy the HC3 PWA.** Copy the tested web build to LIGRO‑Mac‑Mini’s `~/Library/Application Support/HC3/site`, keep the service-worker cache version in sync with the released assets, and verify `hc3.usdollar.win`. The production path is the Mac’s local web service behind Cloudflare.

## Post-event verification

- Tailscale listed all seven devices above. ROPITWO and ROPIHUNG were online and answered SSH. ROPIONE and ROPICOMM-NEW timed out over SSH.
- ROPITWO’s side-gate UI returned HTTP 200. Its worker reported `waiting_for_camera` at 0 FPS, and CCB3 was offline in Tailscale during the check.
- The public Budai dashboard and Camstat timed out from this Mac. Ropi Status returned HTTP 530. These checks describe the system after the event.
- Preserve the paired hub and statistics SQLite databases, preview directory, edge outboxes, and saved HC2 line/rotation configurations when archiving the deployment. Store production environment files and access credentials separately.
