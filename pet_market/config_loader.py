"""Cached default configuration loader backed by _conf_schema.json."""
import json
from pathlib import Path
from typing import Any, Dict

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = PLUGIN_ROOT / "_conf_schema.json"

_SCHEMA_DEFAULTS_CACHE: Dict[str, Any] | None = None


def get_schema_defaults() -> Dict[str, Any]:
    """Load and cache all default values declared in _conf_schema.json."""
    global _SCHEMA_DEFAULTS_CACHE
    if _SCHEMA_DEFAULTS_CACHE is None:
        defaults: Dict[str, Any] = {}
        if SCHEMA_PATH.exists():
            raw = json.loads(SCHEMA_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                for key, meta in raw.items():
                    if isinstance(meta, dict) and "default" in meta:
                        defaults[key] = meta["default"]
        _SCHEMA_DEFAULTS_CACHE = defaults
    return _SCHEMA_DEFAULTS_CACHE


def get_config_default(key: str, fallback: Any = None) -> Any:
    return get_schema_defaults().get(key, fallback)
