# Budai-HC

**ROPICOMM-NEW hosts the Budai dashboard at cam.usdollar.win.** It serves public camera previews and traffic charts, receives authenticated reports over Tailscale, and forwards crossing deltas to Budai-Stat on the same machine. [Budai dashboard](https://cam.usdollar.win/) · [Camstat](https://camstat.usdollar.win/)

| Dashboard station | Recognition host | Camera | Reporting source ID |
| --- | --- | --- | --- |
| 側門 ROPITWO+CCB3 | ROPITWO | CCB3 IMX708 camera carrier | `ropi-ccb3` |
| 前門 ROPIONE+CCB2 | ROPIONE | CCB2 IMX708 camera carrier | `ropione-ccb2` |

ROPITWO uses `ropi-ccb3` for continuity with its existing crossing history. Budai charts and totals show the two stations above. The historical `ropitwo` source is available in standalone Camstat.

## Hub deployment

| Component | Location on ROPICOMM-NEW |
| --- | --- |
| Budai-HC HTTP origin | `http://ropicomm-new:8300` on the tailnet |
| Budai-Stat from Budai-HC | `http://127.0.0.1:8310` |
| Service template | `deploy/budai-hc.service` |
| Reports and preview metadata | `~/Budai-HC/budai-hc.db` |
| Latest camera previews | `~/Budai-HC/previews/` |
| Traffic buckets and ingest history | `~/Budai-Stat/budai-stat.db` |

Install Budai-HC and [Budai-Stat](https://github.com/rolandtalk/Budai-Stat) on ROPICOMM-NEW. Use the same absolute origins in every Cloudflare connector so either replica serves the same dashboard. Validate the routing template with `cloudflared tunnel ingress validate` before reloading a connector. [Ingress example](deploy/cloudflared.example.yml)

The hub service template uses the shared Python environment at `~/.local/budai-runtime`.

```bash
python3 -m venv ~/.local/budai-runtime
~/.local/budai-runtime/bin/python -m pip install -r ~/Budai-HC/requirements.txt -r ~/Budai-Stat/requirements.txt
install -Dm644 deploy/budai-hc.service ~/.config/systemd/user/budai-hc.service
```

Keep production credentials in `~/.config/budai/budai-hc.env` with mode `0600`. Set `BUDAI_EDGE_KEYS_JSON` to the exporter keys by source ID and `BUDAI_STAT_KEYS_JSON` to the paired Camstat keys. Set `BUDAI_HC_DB` or `BUDAI_PREVIEW_DIR` there when the installations use custom paths.

### Owner controls

The public dashboard opens without a Google prompt. The verified owner opens [the private sign-in route](https://cam.usdollar.win/operator) to establish a 30-minute browser session. Budai reads that session on return visits and displays **Open HC2** and **Remark** to the owner.

Configure a Google web client with `https://cam.usdollar.win` as an authorized JavaScript origin. Save these values in `~/.config/budai/google-owner.env` with mode `0600`.

| Variable | Value |
| --- | --- |
| `BUDAI_GOOGLE_CLIENT_ID` | The Google web client ID |
| `BUDAI_OWNER_EMAIL` | The single authorized Gmail address |
| `BUDAI_SESSION_KEY` | A private signing key generated with `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'` |

Reload the systemd user units after installing the service template. Restart `budai-hc.service` after replacing its source or updating the environment. The private Google configuration stays on the hub.

Take paired SQLite backups of Budai-HC and Budai-Stat and retain the matching preview directory. For a host move, pause the exporters, let forwarding drain, and back up both SQLite databases with their writers stopped. Merge reports and ingest records by event ID and map Camstat’s numeric source IDs by source name before combining buckets. Move the exporters and ingress after verifying both services and then resume reporting.

## Recognition hosts

Each HC2 worker keeps its session and interval counts locally. The exporter reads the HC2 worker at `http://127.0.0.1:8102` about every 20 seconds and queues reports in SQLite. Counting continues during an internet outage while the worker and its camera are available. Reports replay after reconnecting, and the next live snapshot updates the preview.

Install the exporter on each Pi and use its service template. The ROPITWO template uses the existing `budai-exporter-ccb3.service` and outbox for continuity.

```bash
install -Dm755 deploy/budai-exporter ~/.local/bin/budai-exporter
install -dm700 ~/.config/budai
```

| Host | Service template | Installed unit name | Environment file |
| --- | --- | --- | --- |
| ROPIONE | `deploy/budai-exporter-ropione.service` | `budai-exporter.service` | `~/.config/budai/exporter.env` |
| ROPITWO | `deploy/budai-exporter-ropitwo.service` | `budai-exporter-ccb3.service` | `~/.config/budai/exporter-ccb3.env` |

Set `BUDAI_SOURCE_ID` to the host’s reporting ID above, `BUDAI_HC_URL=http://ropicomm-new:8300`, and `BUDAI_API_KEY` to its matching key. Give the environment file mode `0600`, then reload systemd and enable the installed unit. The templates use the current on-disk outbox paths. If a station uses a custom path, carry it over with `BUDAI_EXPORT_DB`.

The dashboard applies HC2’s saved preview angle to the corresponding camera card. The exporter uses the matched worker JPEG with recognition boxes when available. It reads each station’s rotation setting by default. Set `HC2_PREVIEW_ROTATION_FILE` when HC2 saves its preference elsewhere.

## Development

Use Python 3.10 or newer.

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt httpx
venv/bin/python -m unittest discover -s tests
venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8300
```
