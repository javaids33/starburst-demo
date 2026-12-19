"""
FastAPI application — lifespan startup/shutdown sequence.
Wires all components together in dependency order.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from starkey.config import settings

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("starkey.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup/shutdown sequence — initialize all components in dependency order."""
    logger.info("starkey starting: mode=%s tenant=%s", settings.mode, settings.tenant_id)

    # 1. DuckDB engine
    from starkey.engine.duckdb_engine import DuckDBEngine

    duckdb_engine = DuckDBEngine()
    conn = duckdb_engine.startup()

    # 2. S3 source (configures httpfs on DuckDB connection)
    from starkey.sources.s3 import S3Source

    s3_source = S3Source(conn=conn)
    await s3_source.connect()

    # 3. JWT manager
    from starkey.auth.jwt_manager import JWTManager

    jwt_mgr = JWTManager()
    jwt_mgr.load()
    await jwt_mgr.start_refresh_loop()

    # 4. Connection registry
    from starkey.connections.registry import ConnectionRegistry

    registry = ConnectionRegistry()
    registry.register(s3_source)

    # 5. Starburst source (attached as DuckDB Trino catalog)
    starburst_source = None
    if settings.starburst_enabled and settings.starburst_host:
        from starkey.sources.starburst import StarburstSource

        starburst_source = StarburstSource(duckdb_engine=duckdb_engine)
        jwt_mgr.on_refresh(starburst_source.refresh_jwt)
        registry.register(starburst_source)

    # 5b. Additional DuckDB-native datasource attachments
    if settings.postgres_enabled and settings.postgres_dsn:
        duckdb_engine.attach_datasource("postgres", settings.postgres_dsn, "POSTGRES")
    if settings.mysql_enabled and settings.mysql_dsn:
        duckdb_engine.attach_datasource("mysql", settings.mysql_dsn, "MYSQL")

    # 6. HMS source
    hms_source = None
    if settings.hms_enabled:
        from starkey.sources.hms import HMSSource

        hms_source = HMSSource()
        registry.register(hms_source)

    # 7. Start all connections
    await registry.startup()

    # 8. Query router and cache
    from starkey.engine.cache import QueryCache
    from starkey.engine.query_router import QueryRouter

    query_router = QueryRouter()
    query_cache = QueryCache()

    # 9. Iceberg manager
    iceberg_mgr = None
    iceberg_maintenance = None
    iceberg_health = None
    if settings.iceberg_enabled:
        from starkey.iceberg.health import IcebergHealth
        from starkey.iceberg.maintenance import IcebergMaintenance
        from starkey.iceberg.manager import IcebergManager

        iceberg_mgr = IcebergManager()
        iceberg_mgr.set_hms(hms_source)
        iceberg_maintenance = IcebergMaintenance()
        iceberg_maintenance.start()
        iceberg_health = IcebergHealth(hms_source=hms_source, duckdb_engine=duckdb_engine)

    # 10. Streaming ingest
    from starkey.streaming.ingest import IngestManager

    ingest_mgr = IngestManager(duckdb_engine=duckdb_engine, iceberg_manager=iceberg_mgr)

    # 11. Kafka bridge
    from starkey.streaming.kafka_bridge import KafkaBridge

    kafka_bridge = KafkaBridge(iceberg_manager=iceberg_mgr)
    await kafka_bridge.start()

    # 12. Wire API modules
    from starkey.api import catalog, health, iceberg, push, query, sources, stream

    health.init(registry, duckdb_engine)
    query.init(duckdb_engine, query_router, query_cache)
    push.init(iceberg_mgr, duckdb_engine)
    stream.init(ingest_mgr)
    catalog.init(registry, duckdb_engine)
    sources.init(registry)
    iceberg.init(iceberg_health, iceberg_maintenance)

    # 13. Arrow Flight server
    from starkey.flight.server import start_flight_server

    flight_server = start_flight_server(
        duckdb_engine=duckdb_engine,
        query_router=query_router,
        iceberg_manager=iceberg_mgr,
    )

    # 13b. Policy-governed table load (STARKEY_POLICY_TABLES, or the console's compiled policies when
    # STARKEY_CONSOLE_URL is set and no tables are configured). select/filter run before data enters DuckDB.
    state_provider = None
    if iceberg_mgr is not None and (settings.table_policies or os.environ.get("STARKEY_CONSOLE_URL")):
        import asyncio

        from starkey.iceberg.reader import IcebergReader

        loaded = await asyncio.to_thread(
            iceberg_mgr.load_policy_tables, IcebergReader(), duckdb_engine.create_table_from_arrow
        )
        logger.info("policy tables loaded: %s", [(t["schema"], t["table"], t["loaded_rows"]) for t in loaded])
        state_provider = iceberg_mgr.policy_state

    # 14. Trino Console registration + heartbeats (opt-in: no-op unless STARKEY_CONSOLE_URL is set)
    from starkey.console_reporter import start_from_env

    console_reporter = start_from_env(tenant=settings.tenant_id, version="0.1.0", state_provider=state_provider)

    logger.info("starkey ready: rest=%d flight=%d metrics=%d", settings.rest_port, settings.flight_port, settings.metrics_port)

    yield

    # Shutdown
    logger.info("starkey shutting down")
    await kafka_bridge.stop()
    if iceberg_maintenance:
        iceberg_maintenance.stop()
    flight_server.shutdown()
    await console_reporter.stop()
    await jwt_mgr.stop()
    await registry.shutdown()
    duckdb_engine.shutdown()
    logger.info("starkey stopped")


# Create FastAPI app
app = FastAPI(
    title="starkey",
    description="Data Lake as a Service sidecar",
    version="0.1.0",
    lifespan=lifespan,
)

# Register routers
from starkey.api.catalog import router as catalog_router
from starkey.api.health import router as health_router
from starkey.api.iceberg import router as iceberg_router
from starkey.api.metrics import router as metrics_router
from starkey.api.push import router as push_router
from starkey.api.query import router as query_router
from starkey.api.sources import router as sources_router
from starkey.api.stream import router as stream_router
from starkey.api.healthcheck import router as healthcheck_router

app.include_router(health_router)
app.include_router(query_router)
app.include_router(push_router)
app.include_router(stream_router)
app.include_router(catalog_router)
app.include_router(sources_router)
app.include_router(iceberg_router)
app.include_router(metrics_router)
app.include_router(healthcheck_router)


# Onboarding API endpoints (dev mode)
if settings.ui_enabled:
    from starkey.onboarding.egress_generator import generate_egress_rules, generate_network_policy_yaml
    from starkey.onboarding.promoter import classify_vars, get_config_dict, validate_promotion
    from starkey.onboarding.validator import validate_all

    @app.get("/api/onboarding/config")
    async def onboarding_config():
        return get_config_dict()

    @app.get("/api/onboarding/classify")
    async def onboarding_classify():
        return classify_vars()

    @app.get("/api/onboarding/egress")
    async def onboarding_egress():
        return {"rules": generate_egress_rules()}

    @app.get("/api/onboarding/egress/yaml")
    async def onboarding_egress_yaml():
        return {"yaml": generate_network_policy_yaml()}

    @app.post("/api/onboarding/validate")
    async def onboarding_validate():
        results = await validate_all(settings)
        return results

    @app.post("/api/onboarding/promote/validate")
    async def onboarding_promote_validate(body: dict):
        return {"issues": validate_promotion(body)}

    @app.post("/api/onboarding/explain")
    async def onboarding_explain(body: dict):
        from starkey.engine.query_router import QueryRouter
        router = QueryRouter()
        plan = router.route(body.get("sql", ""))
        return {
            "engine": plan.engine.value,
            "routing_reason": ",".join(r.value for r in plan.reasons),
            "tables_owned": plan.tables_owned,
            "tables_unowned": plan.tables_unowned,
            "join_strategy": plan.join_strategy.value,
        }

    # Streamlit UI is launched separately:
    #   streamlit run src/starkey/onboarding/ui.py --server.port 3000


def main():
    """Entry point for running the sidecar."""
    # If UI is enabled, launch Streamlit in a background thread
    if settings.ui_enabled:
        import subprocess
        import threading
        import os

        ui_path = os.path.join(os.path.dirname(__file__), "onboarding", "ui.py")

        def run_streamlit():
            subprocess.run(
                ["streamlit", "run", ui_path,
                 "--server.port", str(settings.onboarding_ui_port),
                 "--server.headless", "true",
                 "--browser.gatherUsageStats", "false"],
                cwd=os.path.dirname(ui_path),
            )

        thread = threading.Thread(target=run_streamlit, daemon=True)
        thread.start()
        logger.info("Streamlit UI started on port %d", settings.onboarding_ui_port)

    uvicorn.run(
        "starkey.main:app",
        host="0.0.0.0",
        port=settings.rest_port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
