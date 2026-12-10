"""Dual-stack imports, C-speed cloning, and transparent proxies for test monkeypatching."""
import asyncio as _real_asyncio
import copy
import importlib
import marshal
import pickle
import sys
from typing import Any

from astrbot.core.utils.session_lock import session_lock_manager as _real_session_lock_manager

_ATOMICS = {str, int, float, bool, type(None)}
_deepcopy = copy.deepcopy


def _clone_dict(d: dict, _atomics=_ATOMICS, _dict=dict, _list=list, _type=type, _dc=_deepcopy) -> dict:
    if not d:
        return {}
    out = d.copy()
    for k, v in out.items():
        vt = _type(v)
        if vt in _atomics:
            continue
        if vt is _dict:
            out[k] = _clone_dict(v) if v else {}
        elif vt is _list:
            out[k] = _clone_list(v) if v else []
        else:
            out[k] = _dc(v)
    return out


def _clone_list(lst: list, _atomics=_ATOMICS, _dict=dict, _list=list, _type=type, _dc=_deepcopy) -> list:
    if not lst:
        return []
    out = lst.copy()
    for i, x in enumerate(out):
        xt = _type(x)
        if xt in _atomics:
            continue
        if xt is _dict:
            if not x:
                out[i] = {}
            else:
                sub = x.copy()
                for sk, sv in sub.items():
                    svt = _type(sv)
                    if svt not in _atomics:
                        sub[sk] = _clone_dict(sv) if svt is _dict else (_clone_list(sv) if svt is _list else _dc(sv))
                out[i] = sub
        elif xt is _list:
            out[i] = _clone_list(x) if x else []
        else:
            out[i] = _dc(x)
    return out


def fast_clone(obj: Any, _atomics=_ATOMICS, _dict=dict, _list=list, _type=type, _dc=_deepcopy) -> Any:
    """Fast deep copy for JSON/YAML-like pure data structures."""
    t = _type(obj)
    if t is _dict:
        return _clone_dict(obj)
    if t is _list:
        return _clone_list(obj)
    return obj if t in _atomics else _dc(obj)


def fast_clone_tree(obj: Any) -> Any:
    """C-accelerated deep copy via marshal v4 (deduplicates shared refs in C); falls back to pickle/fast_clone."""
    try:
        return marshal.loads(marshal.dumps(obj, 4))
    except Exception:
        try:
            return pickle.loads(pickle.dumps(obj, -1))
        except Exception:
            return fast_clone(obj)


def _import_root_mod(name: str):
    pkg = __package__.rsplit(".", 1)[0] if __package__ and "." in __package__ else ""
    if pkg:
        try:
            return importlib.import_module(f"{pkg}.{name}")
        except ImportError:
            pass
    return importlib.import_module(name)


_pu = _import_root_mod("persistence_utils")
_us = _import_root_mod("user_schema")
_gr = _import_root_mod("gameplay_rules")

LOAD_MISSING, LOAD_RECOVERED, LOAD_UNRECOVERABLE, LOAD_VALID = _pu.LOAD_MISSING, _pu.LOAD_RECOVERED, _pu.LOAD_UNRECOVERABLE, _pu.LOAD_VALID
_real_atomic_write_json, _real_atomic_write_yaml = _pu.atomic_write_json, _pu.atomic_write_yaml
_real_quarantine_corrupt_file = _pu.quarantine_corrupt_file
copy_to_unique_backup, rotate_backups = _pu.copy_to_unique_backup, _pu.rotate_backups
load_json_or_default, load_json_state = _pu.load_json_or_default, _pu.load_json_state
load_yaml_or_default, load_yaml_state, load_state_with_backups = _pu.load_yaml_or_default, _pu.load_yaml_state, _pu.load_state_with_backups
USER_SCHEMA_VERSION, migrate_user_data_schema, normalize_user_containers = _us.USER_SCHEMA_VERSION, _us.migrate_user_data_schema, _us.normalize_user_containers
bounded_additive_multiplier, bounded_probability, calculate_release_refund = _gr.bounded_additive_multiplier, _gr.bounded_probability, _gr.calculate_release_refund
calculate_idle_income, idle_window = _gr.calculate_idle_income, _gr.idle_window

_MAIN_MODULE_NAME: str | None = None


def bind_main_module(module_name: str) -> None:
    global _MAIN_MODULE_NAME
    _MAIN_MODULE_NAME = module_name


def get_main_module():
    return sys.modules.get(_MAIN_MODULE_NAME) if _MAIN_MODULE_NAME and _MAIN_MODULE_NAME in sys.modules else sys.modules.get("main")


def main_attr(name: str, default: Any = None) -> Any:
    mod = get_main_module()
    return getattr(mod, name) if mod is not None and hasattr(mod, name) else default


def set_main_attr(name: str, value: Any) -> None:
    mod = get_main_module()
    if mod is not None:
        setattr(mod, name, value)


class _SessionLockProxy:
    def acquire_lock(self, key):
        return main_attr("session_lock_manager", _real_session_lock_manager).acquire_lock(key)

    def __getattr__(self, item):
        return getattr(main_attr("session_lock_manager", _real_session_lock_manager), item)


class _PathProxy:
    def __init__(self, attr_name: str):
        self._attr_name = attr_name

    def _resolve(self):
        return main_attr(self._attr_name)

    def __fspath__(self): return self._resolve().__fspath__()
    def __truediv__(self, other): return self._resolve() / other
    def __str__(self): return str(self._resolve())
    def __repr__(self): return repr(self._resolve())
    def __bool__(self): return bool(self._resolve())
    def __eq__(self, other): return self._resolve() == other
    def __getattr__(self, item): return getattr(self._resolve(), item)


session_lock_manager = _SessionLockProxy()
DATA_DIR, DATA_FILE, BACKUP_DIR = _PathProxy("DATA_DIR"), _PathProxy("DATA_FILE"), _PathProxy("BACKUP_DIR")


def atomic_write_yaml(*args, **kwargs):
    return main_attr("atomic_write_yaml", _real_atomic_write_yaml)(*args, **kwargs)


def atomic_write_json(*args, **kwargs):
    return main_attr("atomic_write_json", _real_atomic_write_json)(*args, **kwargs)


def quarantine_corrupt_file(*args, **kwargs):
    return main_attr("quarantine_corrupt_file", _real_quarantine_corrupt_file)(*args, **kwargs)


async def bridge_sleep(seconds: float):
    return await main_attr("asyncio", _real_asyncio).sleep(seconds)


class PersistenceUnavailableError(RuntimeError):
    """Raised when a command cannot safely read or mutate primary state."""
