# syntax=docker/dockerfile:1
# Dockerfile for starkey
# Single-stage Python build — no Node needed (Streamlit replaces React)

FROM python:3.12-slim AS runtime

# System deps for DuckDB, Arrow, Thrift
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ libffi-dev libssl-dev curl \
    && rm -rf /var/lib/apt/lists/*

# Install uv for fast package management
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Copy project files
COPY pyproject.toml README.md ./
COPY src/ ./src/

# Install Python dependencies (includes streamlit)
RUN uv pip install --system -e ".[all]"

# Create non-root user (before the extension pre-install so extensions land in its home)
RUN useradd -m -s /bin/bash starkey
USER starkey

# Data directory for persistent DuckDB mode
RUN mkdir -p /home/starkey/data

# Pre-install DuckDB extensions at build time into ~starkey/.duckdb (the runtime user's
# extension directory). json/parquet are built in on recent DuckDB; a failure is non-fatal.
RUN python - <<'PY'
import duckdb

conn = duckdb.connect(":memory:")
for ext in ("httpfs", "iceberg", "json", "parquet"):
    try:
        conn.execute(f"INSTALL {ext}")
        print(f"Installed {ext}")
    except Exception as exc:  # noqa: BLE001
        print(f"Skipped {ext}: {exc}")
conn.close()
PY

# Expose ports: REST, Flight, Metrics, Streamlit UI
EXPOSE 8765 8766 9090 3000

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8765/healthz || exit 1

# Default command
CMD ["python", "-m", "starkey.main"]
