# Budai-HC

Central FastAPI hub for the Budai Human Count deployment. It receives authenticated reports and annotated previews from the ROPI + CCB3 and ROPIONE + CCB2 edge stations, serves the live dashboard at `cam.usdollar.win`, and forwards flow events to Budai-Stat.

## Architecture

```text
CCB3 → ROPI Human Count II ──────┐
                                 ├→ ROPICOMM Budai-HC → cam.usdollar.win
CCB2 → ROPIONE Human Count II ───┘
```

## Runtime

- Host: `ropicomm`
- Application port: `8300`
- Service template: `deploy/budai-hc.service`
- Public dashboard: <https://cam.usdollar.win>
- Statistics service: `http://127.0.0.1:8310`

Production credentials and runtime paths are supplied outside the repository through environment variables, including `BUDAI_EDGE_KEYS_JSON`, `BUDAI_STAT_KEYS_JSON`, `BUDAI_HC_DB`, and `BUDAI_PREVIEW_DIR`.

## Development

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8300
```

