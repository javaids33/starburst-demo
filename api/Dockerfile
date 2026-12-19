FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first (cached layer): install the superset declared in pyproject.toml.
COPY pyproject.toml ./
RUN mkdir -p starkey_api && touch starkey_api/__init__.py \
    && pip install . \
    && pip uninstall -y starkey-api \
    && rm -rf starkey_api build *.egg-info

# Application code. Editable install keeps migrations/fixtures readable from the source tree.
COPY starkey_api ./starkey_api
RUN pip install --no-deps -e . \
    && for req in starkey_api/features/*/requirements.txt; do \
         if [ -f "$req" ]; then echo "installing $req" && pip install -r "$req"; fi; \
       done

EXPOSE 8700

# Single process on purpose: api_events' completed_seq writer requires exactly one writer.
CMD ["uvicorn", "starkey_api.main:app", "--host", "0.0.0.0", "--port", "8700", "--workers", "1", "--proxy-headers"]
