"""LLM gateway: Anthropic, Ollama (OpenAI-compatible) and stub providers behind one `llm` service."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import startup

FEATURE = Feature(
    id="llm_gateway",
    title="LLM gateway",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
)
