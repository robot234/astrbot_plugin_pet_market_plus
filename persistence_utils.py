"""持久化边界工具：原子写入、备份轮转、损坏隔离与高速 JSON-subset YAML 序列化。"""
from dataclasses import dataclass
import json
from json import JSONDecodeError
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any, Callable, Optional, Union
import uuid

import yaml

try:
    from yaml import CSafeDumper as _YAML_DUMPER, CSafeLoader as _YAML_LOADER
except ImportError:
    from yaml import SafeDumper as _YAML_DUMPER, SafeLoader as _YAML_LOADER

PathLike = Union[Path, str]
LOAD_MISSING, LOAD_VALID, LOAD_RECOVERED, LOAD_UNRECOVERABLE = "missing", "valid", "recovered", "unrecoverable"


@dataclass(frozen=True)
class LoadResult:
    status: str
    value: Any
    path: Path
    error: Optional[BaseException] = None
    quarantined_path: Optional[Path] = None
    quarantine_failed: bool = False


def _as_path(path: PathLike) -> Path:
    return path if isinstance(path, Path) else Path(path)


def unique_backup_path(directory: PathLike, prefix: str, suffix: str) -> Path:
    return _as_path(directory) / f"{prefix}_{time.time_ns()}_{uuid.uuid4().hex}{suffix}"


def copy_to_unique_backup(path: PathLike, directory: PathLike, prefix: str, suffix: str = "") -> Optional[Path]:
    source = _as_path(path)
    if not source.exists():
        return None
    backup_dir = _as_path(directory)
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = unique_backup_path(backup_dir, prefix, suffix or source.suffix)
    shutil.copy2(source, target)
    return target


def _fsync_parent_dir(target: Path) -> None:
    try:
        dir_fd = os.open(str(target.parent), os.O_RDONLY)
    except OSError:
        return
    try:
        try:
            os.fsync(dir_fd)
        except OSError:
            return
    finally:
        os.close(dir_fd)


def _atomic_write(path: PathLike, writer: Callable[[Any], None]) -> None:
    target = _as_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            writer(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
        _fsync_parent_dir(target)
    except Exception:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def _has_non_str_dict_key(obj: Any) -> bool:
    t = type(obj)
    if t is dict:
        for k, v in obj.items():
            if type(k) is not str:
                return True
            vt = type(v)
            if (vt is dict or vt is list) and _has_non_str_dict_key(v):
                return True
        return False
    if t is list:
        return any((type(x) is dict or type(x) is list) and _has_non_str_dict_key(x) for x in obj)
    return False


def atomic_write_json(path: PathLike, data: Any) -> None:
    _atomic_write(path, lambda f: json.dump(data, f, ensure_ascii=False, indent=2))


def atomic_write_yaml(path: PathLike, data: Any) -> None:
    if not _has_non_str_dict_key(data):
        try:
            encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            _atomic_write(path, lambda f: f.write(encoded))
            return
        except (TypeError, ValueError):
            pass
    _atomic_write(path, lambda f: yaml.dump(data, f, Dumper=_YAML_DUMPER, allow_unicode=True, sort_keys=False))


def _sorted_backup_files(backup_dir: Path, pattern: str) -> list[tuple[int, str, Path]]:
    files = []
    for p in backup_dir.glob(pattern):
        try:
            if p.is_file():
                files.append((p.stat().st_mtime_ns, p.name, p))
        except OSError:
            continue
    files.sort(reverse=True)
    return files


def rotate_backups(directory: PathLike, pattern: str, keep: int) -> int:
    backup_dir = _as_path(directory)
    if not backup_dir.exists():
        return 0
    removed = 0
    for _, _, p in _sorted_backup_files(backup_dir, pattern)[max(1, int(keep)):]:
        try:
            p.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def safe_save_state(
    path: PathLike, data: Any, *, kind: str, backup_directory: Optional[PathLike] = None,
    backup_prefix: Optional[str] = None, keep: int = 20,
) -> Optional[Path]:
    if kind not in {"json", "yaml"}:
        raise ValueError(f"unsupported state kind: {kind}")
    target = _as_path(path)
    backup = None
    if target.exists():
        bdir = backup_directory if backup_directory is not None else target.parent
        prefix = backup_prefix or target.stem
        backup = copy_to_unique_backup(target, bdir, prefix, target.suffix)
        rotate_backups(bdir, f"{prefix}_*{target.suffix}", keep)
    (atomic_write_json if kind == "json" else atomic_write_yaml)(target, data)
    return backup


def quarantine_corrupt_file(path: PathLike):
    target = _as_path(path)
    if not target.exists():
        return None
    corrupt_path = target.with_name(f"{target.name}.corrupt.{time.time_ns()}-{uuid.uuid4().hex}")
    os.replace(target, corrupt_path)
    return corrupt_path


def _load_file(path: Path, loader: Callable[[Any], Any]) -> tuple[Any, Optional[BaseException]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            if loader is yaml.safe_load:
                text = f.read()
                if not text.strip():
                    return None, None
                if text.lstrip()[:1] in ("{", "["):
                    try:
                        return json.loads(text), None
                    except JSONDecodeError:
                        pass
                return yaml.load(text, Loader=_YAML_LOADER), None
            return loader(f), None
    except (JSONDecodeError, yaml.YAMLError, UnicodeDecodeError, ValueError, OSError) as exc:
        return None, exc


def _quarantine_on_failure(target: Path, error: Optional[BaseException], quarantine_on_error: bool) -> tuple[Optional[Path], bool, Optional[BaseException]]:
    quarantined, qfail = None, False
    if quarantine_on_error and not isinstance(error, OSError):
        try:
            quarantined = quarantine_corrupt_file(target)
            qfail = target.exists() and quarantined is None
        except Exception as qe:
            qfail = True
            error = RuntimeError(f"quarantine failed for {target}: {qe}")
    return quarantined, qfail, error


def load_state(path: PathLike, *, kind: str, default: Any, validator: Optional[Callable[[Any], bool]] = None, quarantine_on_error: bool = True) -> LoadResult:
    if kind not in {"json", "yaml"}:
        raise ValueError(f"unsupported state kind: {kind}")
    target = _as_path(path)
    if not target.exists():
        return LoadResult(LOAD_MISSING, default, target)
    value, error = _load_file(target, json.load if kind == "json" else yaml.safe_load)
    if error is None and validator is not None:
        try:
            if not bool(validator(value)):
                error = ValueError("state shape validation failed")
        except Exception as exc:
            error = exc
    if error is not None:
        qpath, qfail, error = _quarantine_on_failure(target, error, quarantine_on_error)
        return LoadResult(LOAD_UNRECOVERABLE, default, target, error, qpath, qfail)
    return LoadResult(LOAD_VALID, value, target)


def load_json_state(path: PathLike, default: Any, validator: Optional[Callable[[Any], bool]] = None) -> LoadResult:
    return load_state(path, kind="json", default=default, validator=validator)


def load_yaml_state(path: PathLike, default: Any, validator: Optional[Callable[[Any], bool]] = None) -> LoadResult:
    return load_state(path, kind="yaml", default=default, validator=validator)


def load_state_with_backups(
    path: PathLike, *, kind: str, default: Any, backup_directory: Optional[PathLike] = None,
    backup_pattern: Optional[str] = None, validator: Optional[Callable[[Any], bool]] = None,
) -> LoadResult:
    target = _as_path(path)
    primary = load_state(target, kind=kind, default=default, validator=validator)
    if primary.status == LOAD_VALID or primary.quarantine_failed:
        return primary
    bdir = _as_path(backup_directory) if backup_directory is not None else target.parent
    if not bdir.exists():
        return primary
    candidates = _sorted_backup_files(bdir, backup_pattern or f"{target.stem}_*{target.suffix}")
    for _, _, backup in candidates:
        res = load_state(backup, kind=kind, default=default, validator=validator)
        if res.quarantine_failed:
            return LoadResult(LOAD_UNRECOVERABLE, default, target, res.error, res.quarantined_path, True)
        if res.status == LOAD_VALID:
            return LoadResult(LOAD_RECOVERED, res.value, target, primary.error, primary.quarantined_path)
    if primary.status == LOAD_MISSING and candidates:
        return LoadResult(LOAD_UNRECOVERABLE, default, target, RuntimeError("all available backups are invalid or unreadable"))
    return primary


def _load_or_default(path: PathLike, kind: str, default: Any, quarantine_on_error: bool) -> Any:
    target = _as_path(path)
    if not target.exists():
        return default
    value, error = _load_file(target, json.load if kind == "json" else yaml.safe_load)
    if error is None:
        return value
    if not isinstance(error, OSError) and quarantine_on_error:
        try:
            quarantine_corrupt_file(target)
        except Exception:
            pass
    return default


def load_json_or_default(path: PathLike, default: Any, quarantine_on_error: bool = True) -> Any:
    return _load_or_default(path, "json", default, quarantine_on_error)


def load_yaml_or_default(path: PathLike, default: Any, quarantine_on_error: bool = True) -> Any:
    return _load_or_default(path, "yaml", default, quarantine_on_error)
