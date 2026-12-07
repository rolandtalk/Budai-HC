# Budai-HC

FastAPI hub for the Budai Human Count deployment. It receives authenticated reports and camera previews from ROPI + CCB3, ROPIONE + CCB2, and ROPITWO’s IMX708 CSI camera. It publishes the live dashboard and forwards crossing counts to Budai-Stat.

## Architecture

```text
CCB3 → ROPI Human Count II ──────┐
CCB2 → ROPIONE Human Count II ───┼→ ROPICOMM-NEW Budai-HC → cam.usdollar.win
IMX708 → ROPITWO Human Count II ─┘
```

## Runtime

| Component | Address or file |
| --- | --- |
| Hub | `ropicomm-new.tail0dcc57.ts.net:8300` |
| Hub service template | `deploy/budai-hc.service` |
| Live dashboard | <https://cam.usdollar.win/> |
| ROPITWO HC2 controls | <https://ropitwo.usdollar.win/> |
| Statistics service from the hub | `http://127.0.0.1:8310` |

The Cloudflare Tunnel routes `ropitwo.usdollar.win` to port 3004 on ROPITWO over Tailscale. The ROPITWO control page currently opens without a Cloudflare Access login. Cloudflare DNS, tunnel ingress, and Access policies are managed in the live deployment.

Supply production credentials and runtime paths outside the repository using `BUDAI_EDGE_KEYS_JSON`, `BUDAI_STAT_KEYS_JSON`, `BUDAI_HC_DB`, and `BUDAI_PREVIEW_DIR`.

## ROPITWO exporter

The exporter reads HC2 state and JPEG previews from the worker at `http://127.0.0.1:8102`. It queues reports locally when the hub is unreachable. Register `ropitwo` in Budai-Stat and use distinct keys for exporter uploads and statistics forwarding.

Install the exporter and user service on ROPITWO as `ropi`.

```bash
install -Dm755 deploy/budai-exporter ~/.local/bin/budai-exporter
install -Dm644 deploy/budai-exporter-ropitwo.service ~/.config/systemd/user/budai-exporter.service
install -dm700 ~/.config/budai
```

Set `BUDAI_SOURCE_ID=ropitwo`, `BUDAI_HC_URL=http://ropicomm-new.tail0dcc57.ts.net:8300`, and the matching `BUDAI_API_KEY` in `~/.config/budai/exporter.env`. Give the environment file mode `0600`.

```bash
systemctl --user daemon-reload
systemctl --user enable --now budai-exporter.service
```

## Development

Use Python 3.10 or newer.

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8300
```
