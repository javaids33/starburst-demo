"""The application container. It knows nothing about Iceberg, S3 or Trino —
it only queries the sidecar on localhost, like a container in the same pod.

Optional: when STARKEY_API_URL is set, this container also registers the pod
with Starkey and heartbeats its served tables (see the pod_registry contract).
The image ships no dlsidecar package, so the small reporter below mirrors
dlsidecar/starkey_reporter.py instead of importing it.
"""

import os
import threading
import time
from datetime import UTC, datetime

import httpx

URL = os.environ.get("SIDECAR_URL", "http://localhost:8080")
SQL = "SELECT count(*) AS trips, max(batch) AS latest_batch, sum(fare_cents) / 100.0 AS revenue FROM trips"
STARKEY_API_URL = os.environ.get("STARKEY_API_URL", "").strip().rstrip("/")
POD_NAME = os.environ.get("STARKEY_POD_NAME", "iceberg-sidecar-example")
HEARTBEAT_S = 15
MAX_BACKOFF_S = 120


def pod_state(sidecar: httpx.Client) -> tuple[str, list[dict]]:
    """Read tenant and served tables from the sidecar's /version endpoint."""
    body = sidecar.get("/version").raise_for_status().json()
    now = time.time()
    tables = []
    for alias, t in body["tables"].items():
        schema, _, table = t["source"].partition(".")
        age = t["data_age_seconds"]
        tables.append(
            {
                "schema": schema,
                "table": table,
                "alias": alias,
                "served_snapshot_id": t["snapshot_id"],
                "loaded_rows": t["rows"],
                "loaded_at": datetime.fromtimestamp(now - age, tz=UTC).isoformat() if age is not None else None,
            }
        )
    return body.get("tenant") or "default", tables


def starkey_reporter() -> None:
    """Register once, then heartbeat. Backs off on failure; never exits."""
    sidecar = httpx.Client(base_url=URL, timeout=5)
    api = httpx.Client(base_url=STARKEY_API_URL, timeout=5)
    pod_id = token = None
    failures, error = 0, None
    while True:
        try:
            if token is None:
                tenant, _ = pod_state(sidecar)
                r = api.post(
                    "/api/v1/pod_registry/register",
                    json={
                        "tenant": tenant,
                        "name": POD_NAME,
                        "version": "example",
                        "endpoint": URL,
                        "heartbeat_interval_s": HEARTBEAT_S,
                    },
                )
                r.raise_for_status()
                pod_id, token = r.json()["pod_id"], r.json()["token"]
                print(f"[starkey] registered pod {pod_id}", flush=True)
            _, tables = pod_state(sidecar)
            r = api.post(
                f"/api/v1/pod_registry/{pod_id}/heartbeat",
                json={"tables": tables, "swap_count": 0, "error": error},
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 401:
                pod_id = token = None
                raise RuntimeError("starkey rejected the pod token; re-registering")
            r.raise_for_status()
            failures, error, delay = 0, None, HEARTBEAT_S
        except Exception as exc:  # noqa: BLE001 - keep retrying; never exit
            failures += 1
            error = str(exc)[:300]
            delay = min(MAX_BACKOFF_S, HEARTBEAT_S * 2 ** min(failures, 4))
            print(f"[starkey] ERROR {error}; retry in {delay}s", flush=True)
        time.sleep(delay)


if STARKEY_API_URL:
    threading.Thread(target=starkey_reporter, daemon=True).start()

client = httpx.Client(base_url=URL, timeout=5)
last_snapshot = None
while True:
    try:
        r = client.post("/query", json={"sql": SQL})
        r.raise_for_status()
        body = r.json()
        trips, batch, revenue = body["rows"][0]
        snap = body["snapshots"]["trips"]
        marker = "  <-- new snapshot" if last_snapshot and snap != last_snapshot else ""
        print(
            f"[app] trips={trips:>6,}  latest_batch={batch:>3}  revenue=${revenue:>12,.2f}  "
            f"snapshot={snap}  {body['elapsed_ms']:>5.1f} ms{marker}",
            flush=True,
        )
        last_snapshot = snap
    except Exception as exc:  # noqa: BLE001
        print(f"[app] ERROR {exc}", flush=True)
    time.sleep(2)
