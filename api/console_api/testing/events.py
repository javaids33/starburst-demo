"""Test kit for Trino HTTP event-listener payloads (real shape, verified on Trino 484)."""
from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(__file__).parent / "fixtures"
FIXTURE_NAMES = (
    "created_select",
    "completed_select",
    "completed_insert",
    "completed_failed_analysis",
    "completed_failed_runtime",
    "completed_meta_read",
)


def load_fixture(name: str) -> dict[str, Any]:
    """A payload captured live from Trino 484 (see scripts/dev/capture_events.sh)."""
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _iso(d: datetime) -> str:
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") + "000Z"


def _split(fqn: str) -> tuple[str, str, str]:
    c, s, t = fqn.split(".", 2)
    return c, s, t


def make_trino_event(
    kind: str = "completed",
    query_id: str = "20260101_000000_00001_testx",
    sql: str = "SELECT 1",
    user: str = "alice",
    source: str | None = "console-test",
    client_tags: Sequence[str] = (),
    query_type: str | None = "SELECT",
    state: str | None = None,
    inputs: Sequence[tuple[str, Sequence[str], int | None]] = (),
    output: tuple[str, Sequence[tuple[str, Sequence[tuple[str, str]]]]] | None = None,
    failure: tuple[str, str, str] | None = None,
    wall_s: float = 0.5,
    cpu_s: float = 0.2,
    end_time: datetime | None = None,
    environment: str = "console_dev",
    catalog: str | None = "iceberg",
    schema: str | None = "demo",
    groups: Sequence[str] = (),
    tables: Sequence[str] | None = None,
    plan: str | None = "Fragment 0 [SINGLE]\n    Output[columnNames = [x]]",
    json_plan: str | None = None,
    **stats: Any,
) -> dict[str, Any]:
    """Build a created (`kind='created'`) or completed payload.

    inputs: [(fqn, columns, snapshot_id)] where fqn may carry a `$suffix` (metadata-table read);
    output: (fqn, [(column, [(source_fqn, source_column)])]); failure: (error_name, error_type, message);
    tables: raw metadata.tables names (default derived from inputs); extra kwargs override statistics.
    """
    completed = kind == "completed"
    end = end_time or datetime.now(UTC)
    create = end - timedelta(seconds=wall_s)
    state = state or ("FAILED" if failure else "FINISHED") if completed else (state or "QUEUED")
    ctx = {
        "user": user, "originalUser": user, "originalRoles": [], "principal": user, "enabledRoles": [],
        "groups": list(groups), "remoteClientAddress": "127.0.0.1", "userAgent": "console-tests",
        "clientTags": list(client_tags), "clientCapabilities": [], "source": source, "timezone": "UTC",
        "resourceGroupId": ["global"], "sessionProperties": {}, "resourceEstimates": {},
        "serverAddress": "127.0.0.1", "serverVersion": "484", "environment": environment,
        "queryType": query_type, "retryPolicy": "NONE",
    }
    if catalog:
        ctx["catalog"] = catalog
    if schema:
        ctx["schema"] = schema
    table_names = list(tables) if tables is not None else [i[0] for i in inputs]
    md_tables = []
    for name in table_names:
        c, s, t = _split(name)
        md_tables.append({
            "catalog": c, "schema": s, "table": t, "authorization": user, "filters": [],
            "columns": [], "directlyReferenced": True, "referenceChain": [],
        })
    md: dict[str, Any] = {
        "queryId": query_id, "transactionId": "00000000-0000-0000-0000-000000000000", "query": sql,
        "queryState": state, "tables": md_tables, "routines": [],
        "uri": f"http://localhost:8080/v1/query/{query_id}",
    }
    if query_type and query_type != "SELECT":
        md["updateType"] = query_type
    body: dict[str, Any] = {"metadata": md, "context": ctx, "createTime": _iso(create)}
    if not completed:
        return body

    md["plan"] = plan
    if json_plan:
        md["jsonPlan"] = json_plan
    io_inputs = []
    for fqn, cols, snap in inputs:
        c, s, t = _split(fqn)
        item: dict[str, Any] = {
            "connectorName": c, "catalogName": c, "catalogVersion": "v", "schema": s, "table": t,
            "columns": [{"name": n, "type": "varchar"} for n in cols], "connectorMetrics": {},
            "physicalInputBytes": 10, "physicalInputRows": 1,
        }
        if snap is not None:
            item["connectorInfo"] = {"snapshotId": snap, "totalRecords": "1"}
        io_inputs.append(item)
    io: dict[str, Any] = {"inputs": io_inputs}
    if output:
        c, s, t = _split(output[0])
        io["output"] = {
            "catalogName": c, "catalogVersion": "v", "schema": s, "table": t,
            "columns": [
                {
                    "columnName": col, "columnType": "varchar",
                    "sourceColumns": [
                        {"catalog": _split(sf)[0], "schema": _split(sf)[1], "table": _split(sf)[2], "columnName": sc}
                        for sf, sc in srcs
                    ],
                }
                for col, srcs in output[1]
            ],
            "jsonLengthLimitExceeded": False,
        }
    statistics: dict[str, Any] = {
        "cpuTime": cpu_s, "wallTime": wall_s, "queuedTime": 0.001, "scheduledTime": cpu_s,
        "analysisTime": 0.01, "planningTime": 0.01, "executionTime": max(wall_s - 0.02, 0.0),
        "peakUserMemoryBytes": 1024, "peakTaskTotalMemory": 2048, "physicalInputBytes": 10,
        "physicalInputRows": 1, "processedInputBytes": 10, "processedInputRows": 1, "outputBytes": 9,
        "outputRows": 1, "writtenBytes": 0, "writtenRows": 0, "spilledBytes": 0, "cumulativeMemory": 1.0,
        "completedSplits": 1, "complete": True, "operatorSummaries": [],
    }
    statistics.update(stats)
    body.update(
        statistics=statistics, ioMetadata=io, warnings=[],
        executionStartTime=_iso(create + timedelta(seconds=0.02)), endTime=_iso(end),
    )
    if failure:
        name, typ, msg = failure
        body["failureInfo"] = {
            "errorCode": {"code": 1, "name": name, "type": typ, "fatal": True},
            "failureType": "io.trino.spi.TrinoException", "failureMessage": msg, "failuresJson": "{}",
        }
    return body
