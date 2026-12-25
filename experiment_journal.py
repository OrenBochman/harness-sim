"""Segmented JSONL journals with compact Parquet history.

The active ``*.jsonl`` file is a small append window. Full segments are moved
to Parquet in batches; a manifest makes the move idempotent and crash-safe.
"""
from __future__ import annotations

from collections import deque
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Iterable, Iterator


ACTIVE_ROWS = 30
PART_ROWS = 1020
_SEGMENT_RE = re.compile(r"segment-(\d{8})\.jsonl$")


def _arrow():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("experiment journals require pyarrow; install requirements-lexicon.txt") from exc
    return pa, pq


def _store(path: Path) -> Path:
    return path.parent / f".{path.name}.journal"


def _manifest_path(path: Path) -> Path:
    return _store(path) / "manifest.json"


def _manifest(path: Path) -> dict[str, Any]:
    target = _manifest_path(path)
    if not target.is_file():
        return {"schema": 1, "parts": [], "compacted_through": 0, "next_segment": 1}
    value = json.loads(target.read_text(encoding="utf-8"))
    if value.get("schema") != 1 or not isinstance(value.get("parts"), list):
        raise ValueError(f"unsupported journal manifest: {target}")
    return value


def _write_manifest(path: Path, value: dict[str, Any]) -> None:
    target = _manifest_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n",
                    encoding="utf-8")
    with temp.open("rb") as stream:
        os.fsync(stream.fileno())
    os.replace(temp, target)


def _is_scored(row: dict[str, Any]) -> bool:
    return (isinstance(row.get("passed"), bool)
            or any(isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool)
                   for key in ("quality", "reward", "score", "exact_f1")))


def _payload_row(row: dict[str, Any]) -> dict[str, Any]:
    def number(key):
        value = row.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    passed = row.get("passed")
    return {
        "payload": json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        "scored": _is_scored(row),
        "attempt_id": str(row.get("id", row.get("attempt", ""))),
        "book": str(row.get("book", "")),
        "model": str(row.get("model", "")),
        "passed": passed if isinstance(passed, bool) else None,
        "quality": number("quality"),
        "reward": number("reward"),
        "score": number("score"),
        "stage": str(row.get("stage", "")),
        "event": str(row.get("event", row.get("kind", ""))),
        "status": str(row.get("status", "")),
    }


def _schema():
    pa, _ = _arrow()
    return pa.schema([
        ("payload", pa.string()), ("scored", pa.bool_()),
        ("attempt_id", pa.string()), ("book", pa.string()),
        ("model", pa.string()), ("passed", pa.bool_()),
        ("quality", pa.float64()), ("reward", pa.float64()),
        ("score", pa.float64()), ("stage", pa.string()),
        ("event", pa.string()), ("status", pa.string()),
    ])


def _write_part(folder: Path, name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    pa, pq = _arrow()
    target = folder / name
    temp = target.with_suffix(".parquet.tmp")
    table = pa.Table.from_pylist([_payload_row(row) for row in rows], schema=_schema())
    pq.write_table(table, temp, compression="zstd", use_dictionary=True)
    with temp.open("rb") as stream:
        os.fsync(stream.fileno())
    os.replace(temp, target)
    if pq.ParquetFile(target).metadata.num_rows != len(rows):
        raise IOError(f"Parquet verification failed for {target.name}")
    digest = sha256(target.read_bytes()).hexdigest()
    ids = [r.get("id", r.get("attempt")) for r in rows]
    numeric_ids = [v for v in ids if isinstance(v, int) and not isinstance(v, bool)]
    return {"file": name, "rows": len(rows), "scored_rows": sum(_is_scored(r) for r in rows),
            "first_id": numeric_ids[0] if numeric_ids else None,
            "last_id": numeric_ids[-1] if numeric_ids else None,
            "bytes": target.stat().st_size, "sha256": digest}


def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file() or path.is_symlink():
        return
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                yield row


def migrate_legacy(path: str | Path) -> dict[str, int]:
    """Convert a stopped, monolithic JSONL journal into Parquet parts."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError("journal path must not be a symlink")
    _recover(path)
    store = _store(path)
    staging = store.with_name(store.name + ".migrating")
    backup = path.with_name(path.name + ".legacy")

    # Finish the commit if a previous migration stopped after moving the source.
    if store.is_dir() and backup.exists():
        if not path.exists():
            path.touch()
        backup.unlink()
        return {"migrated": 0, "parts": len(_manifest(path).get("parts", [])), "recovered": 1}
    if _manifest_path(path).is_file():
        return {"migrated": 0, "parts": len(_manifest(path).get("parts", [])), "recovered": 0}
    if not path.is_file():
        if store.exists() and not _manifest_path(path).is_file():
            shutil.rmtree(store)
        store.mkdir(parents=True, exist_ok=True)
        _write_manifest(path, {"schema": 1, "parts": [], "compacted_through": 0,
                               "next_segment": 1})
        return {"migrated": 0, "parts": 0, "recovered": 0}

    if store.exists():
        shutil.rmtree(store)

    if staging.exists():
        shutil.rmtree(staging)
    parts_folder = staging / "parquet"
    parts_folder.mkdir(parents=True)
    batch: list[dict[str, Any]] = []
    parts = []
    total = 0
    for row in _read_jsonl(path):
        batch.append(row)
        total += 1
        if len(batch) >= PART_ROWS:
            name = f"part-{len(parts) + 1:06d}.parquet"
            parts.append(_write_part(parts_folder, name, batch))
            batch = []
    if batch:
        name = f"part-{len(parts) + 1:06d}.parquet"
        parts.append(_write_part(parts_folder, name, batch))
    manifest = {"schema": 1, "parts": parts, "compacted_through": 0,
                "next_segment": 1, "rows": total}
    target = staging / "manifest.json"
    target.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    with target.open("rb") as stream:
        os.fsync(stream.fileno())
    # Source remains intact until the complete Parquet store is ready.
    if backup.exists():
        raise FileExistsError(f"migration backup already exists: {backup}")
    os.replace(path, backup)
    os.replace(staging, store)
    path.touch()
    backup.unlink()
    return {"migrated": total, "parts": len(parts), "recovered": 0}


def _segment_rows(path: Path) -> int:
    return sum(1 for _ in _read_jsonl(path))


def compact(path: str | Path, *, force: bool = False,
            part_rows: int = PART_ROWS) -> int:
    """Compact pending immutable segments into one or more Parquet parts."""
    path = Path(path)
    store = _store(path)
    manifest = _manifest(path)
    segment_dir = store / "segments"
    segment_dir.mkdir(parents=True, exist_ok=True)
    floor = int(manifest.get("compacted_through", 0))
    candidates = []
    for segment in sorted(segment_dir.glob("segment-*.jsonl")):
        match = _SEGMENT_RE.search(segment.name)
        if match and int(match.group(1)) > floor:
            candidates.append((int(match.group(1)), segment))
    compacted = 0
    while candidates:
        selected = []
        count = 0
        for item in candidates:
            if selected and count >= part_rows:
                break
            selected.append(item)
            count += _segment_rows(item[1])
        if count < part_rows and not force:
            break
        rows = [row for _, file in selected for row in _read_jsonl(file)]
        if not rows:
            manifest["compacted_through"] = selected[-1][0]
            _write_manifest(path, manifest)
        else:
            parquet_dir = store / "parquet"
            parquet_dir.mkdir(parents=True, exist_ok=True)
            part_no = len(manifest.get("parts", [])) + 1
            name = f"part-{part_no:06d}.parquet"
            part = _write_part(parquet_dir, name, rows)
            part.update(first_segment=selected[0][0], last_segment=selected[-1][0])
            manifest.setdefault("parts", []).append(part)
            manifest["compacted_through"] = selected[-1][0]
            manifest["rows"] = int(manifest.get("rows", 0)) + len(rows)
            _write_manifest(path, manifest)
        for _, file in selected:
            file.unlink(missing_ok=True)
        compacted += len(rows)
        candidates = candidates[len(selected):]
    return compacted


def _recover(path: Path) -> None:
    store = _store(path)
    staging = store.with_name(store.name + ".migrating")
    backup = path.with_name(path.name + ".legacy")
    if store.is_dir() and backup.exists():
        if _manifest_path(path).is_file():
            if not path.exists():
                path.touch()
            backup.unlink()
        else:
            shutil.rmtree(store)
            if not path.exists():
                os.replace(backup, path)
            else:
                backup.unlink()
    elif not store.exists() and backup.exists() and staging.is_dir():
        if not path.exists():
            os.replace(backup, path)
        else:
            backup.unlink()


class JournalWriter:
    """Append JSONL while rotating immutable segments and compacting history."""
    def __init__(self, path: str | Path, *, active_rows: int = ACTIVE_ROWS,
                 part_rows: int = PART_ROWS, compact_on_close: bool = True,
                 async_compact: bool = True):
        self.path = Path(path)
        if self.path.is_symlink():
            raise ValueError("journal path must not be a symlink")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active_rows = max(1, int(active_rows))
        self.part_rows = max(1, int(part_rows))
        self.compact_on_close = compact_on_close
        self.async_compact = async_compact
        self._journal_lock = threading.RLock()
        self._compact_state_lock = threading.Lock()
        self._compact_thread = None
        self._compact_requested = False
        _recover(self.path)
        if not _manifest_path(self.path).is_file():
            if self.path.is_file() and self.path.stat().st_size > 65536:
                migrate_legacy(self.path)
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.touch(exist_ok=True)
                _store(self.path).mkdir(parents=True, exist_ok=True)
                _write_manifest(self.path, {"schema": 1, "parts": [],
                                            "compacted_through": 0, "next_segment": 1,
                                            "rows": 0})
        self._manifest = _manifest(self.path)
        self._segment_dir = _store(self.path) / "segments"
        self._segment_dir.mkdir(parents=True, exist_ok=True)
        if self.path.is_file() and self.path.stat().st_size:
            with self.path.open("rb+") as stream:
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    stream.seek(0, os.SEEK_END)
                    stream.write(b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
        self._active_count = sum(1 for _ in _read_jsonl(self.path))
        self._stream = self.path.open("a", encoding="utf-8", buffering=1)
        if self._active_count >= self.active_rows:
            self._rotate()
        elif any(self._segment_dir.glob("segment-*.jsonl")):
            self._schedule_compact()

    def write(self, value: str) -> int:
        if not isinstance(value, str):
            raise TypeError("journal write expects text")
        total = 0
        for line in value.splitlines(keepends=True):
            written = self._stream.write(line)
            total += written
            if line.endswith("\n"):
                self._active_count += 1
                if self._active_count >= self.active_rows:
                    self._rotate()
        return total

    def flush(self) -> None:
        self._stream.flush()
        os.fsync(self._stream.fileno())

    def _rotate(self) -> None:
        self.flush()
        self._stream.close()
        with self._journal_lock:
            manifest = _manifest(self.path)
            floor = int(manifest.get("compacted_through", 0))
            existing = []
            for part in manifest.get("parts", []):
                if isinstance(part.get("last_segment"), int):
                    existing.append(part["last_segment"])
            files = [int(m.group(1)) for p in self._segment_dir.glob("segment-*.jsonl")
                     if (m := _SEGMENT_RE.search(p.name))]
            seq = max([floor, *existing, *files, int(manifest.get("next_segment", 1)) - 1]) + 1
            segment = self._segment_dir / f"segment-{seq:08d}.jsonl"
            os.replace(self.path, segment)
            self.path.touch()
            self._active_count = 0
            self._stream = self.path.open("a", encoding="utf-8", buffering=1)
            manifest["next_segment"] = seq + 1
            _write_manifest(self.path, manifest)
        self._schedule_compact()

    def _schedule_compact(self) -> None:
        if not self.async_compact:
            with self._journal_lock:
                compact(self.path, force=False, part_rows=self.part_rows)
            return
        with self._compact_state_lock:
            if self._compact_thread is not None and self._compact_thread.is_alive():
                self._compact_requested = True
                return
            self._compact_requested = False
            self._compact_thread = threading.Thread(
                target=self._compact_worker, name="journal-parquet-compactor", daemon=True)
            self._compact_thread.start()

    def _compact_worker(self) -> None:
        while True:
            try:
                with self._journal_lock:
                    compact(self.path, force=False, part_rows=self.part_rows)
            except (OSError, ValueError, RuntimeError):
                # Immutable source segments stay available for the next retry.
                pass
            with self._compact_state_lock:
                if self._compact_requested:
                    self._compact_requested = False
                    continue
                self._compact_thread = None
                return

    def close(self) -> None:
        if self._stream.closed:
            return
        self.flush()
        self._stream.close()
        thread = self._compact_thread
        if thread is not None:
            thread.join()
        if self.compact_on_close:
            with self._journal_lock:
                compact(self.path, force=True, part_rows=self.part_rows)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def open_journal(path: str | Path, **kwargs: Any) -> JournalWriter:
    return JournalWriter(path, **kwargs)


def append_record(path: str | Path, row: dict[str, Any]) -> None:
    with JournalWriter(path, compact_on_close=False, async_compact=False) as journal:
        journal.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def iter_records(path: str | Path, *, limit: int | None = None,
                 newest_first: bool = False, scored_only: bool = False,
                 after_id: int | None = None) -> Iterator[dict[str, Any]]:
    if limit is not None and limit <= 0:
        return
    path = Path(path)
    if path.is_symlink():
        return
    store = _store(path)
    if not _manifest_path(path).is_file():
        if newest_first and limit is not None:
            rows = deque((row for row in _read_jsonl(path)
                          if not scored_only or _is_scored(row)),
                         maxlen=max(0, int(limit)))
            yield from reversed(rows)
        else:
            rows = _read_jsonl(path)
            count = 0
            for row in rows:
                row_id = row.get("id", row.get("attempt"))
                if after_id is not None and isinstance(row_id, int) and row_id <= after_id:
                    continue
                if scored_only and not _is_scored(row):
                    continue
                yield row
                count += 1
                if limit is not None and count >= limit:
                    return
        return

    manifest = _manifest(path)
    parquet_dir = store / "parquet"
    parts = list(manifest.get("parts", []))
    if newest_first:
        floor = int(manifest.get("compacted_through", 0))
        segments = [p for p in store.joinpath("segments").glob("segment-*.jsonl")
                    if (m := _SEGMENT_RE.search(p.name)) and int(m.group(1)) > floor]
        segments.sort(reverse=True)
        sources: list[tuple[str, Path]] = [("jsonl", p) for p in segments]
        sources += [("parquet", parquet_dir / part["file"]) for part in reversed(parts)]
        if path.is_file():
            sources.insert(0, ("jsonl", path))
        seen = 0
        for kind, source in sources:
            if kind == "jsonl":
                rows = list(_read_jsonl(source))
                rows.reverse()
            else:
                _, pq = _arrow()
                columns = ["payload", "scored"] if scored_only else ["payload"]
                table = pq.read_table(source, columns=columns)
                values = table.to_pylist()
                rows = [json.loads(v["payload"]) for v in reversed(values)
                        if not scored_only or v["scored"]]
            for row in rows:
                row_id = row.get("id", row.get("attempt"))
                if after_id is not None and isinstance(row_id, int) and row_id <= after_id:
                    continue
                if scored_only and not _is_scored(row):
                    continue
                yield row
                seen += 1
                if limit is not None and seen >= limit:
                    return
        return

    for part in parts:
        if after_id is not None and isinstance(part.get("last_id"), int) and part["last_id"] <= after_id:
            continue
        _, pq = _arrow()
        columns = ["payload", "scored"] if scored_only else ["payload"]
        for value in pq.read_table(parquet_dir / part["file"], columns=columns).to_pylist():
            row_id = value.get("attempt_id")
            if after_id is not None and row_id:
                try:
                    if int(row_id) <= after_id:
                        continue
                except ValueError:
                    pass
            if scored_only and not value["scored"]:
                continue
            yield json.loads(value["payload"])
    floor = int(manifest.get("compacted_through", 0))
    for segment in sorted(store.joinpath("segments").glob("segment-*.jsonl")):
        match = _SEGMENT_RE.search(segment.name)
        if match and int(match.group(1)) > floor:
            for row in _read_jsonl(segment):
                row_id = row.get("id", row.get("attempt"))
                if after_id is not None and isinstance(row_id, int) and row_id <= after_id:
                    continue
                if not scored_only or _is_scored(row):
                    yield row
    for row in _read_jsonl(path):
        row_id = row.get("id", row.get("attempt"))
        if after_id is not None and isinstance(row_id, int) and row_id <= after_id:
            continue
        if not scored_only or _is_scored(row):
            yield row


def signature(path: str | Path) -> tuple[Any, ...]:
    path = Path(path)
    values = []
    for target in (path, _manifest_path(path)):
        try:
            stat = target.stat()
            values.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            values.append(None)
    store = _store(path)
    manifest = _manifest(path) if _manifest_path(path).is_file() else {"parts": []}
    for part in manifest.get("parts", []):
        target = store / "parquet" / part.get("file", "")
        try:
            stat = target.stat()
            values.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            values.append(None)
    return tuple(values)


def has_journal(path: str | Path) -> bool:
    path = Path(path)
    return path.is_file() or _manifest_path(path).is_file()


def scored_count(path: str | Path) -> int:
    path = Path(path)
    if _manifest_path(path).is_file():
        manifest = _manifest(path)
        total = sum(int(part.get("scored_rows", 0)) for part in manifest.get("parts", []))
        floor = int(manifest.get("compacted_through", 0))
        store = _store(path)
        for segment in store.joinpath("segments").glob("segment-*.jsonl"):
            match = _SEGMENT_RE.search(segment.name)
            if match and int(match.group(1)) > floor:
                total += sum(_is_scored(row) for row in _read_jsonl(segment))
        total += sum(_is_scored(row) for row in _read_jsonl(path))
        return total
    return sum(_is_scored(row) for row in _read_jsonl(path))


def migrate_run(folder: str | Path, *, streams: Iterable[str] = (
        "scores.jsonl", "sim.jsonl", "runtime-events.jsonl",
        "coder-learning.jsonl", "harness-learning.jsonl")) -> dict[str, dict[str, int]]:
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("run folder must be a real directory")
    result = {}
    for name in streams:
        path = folder / name
        if _manifest_path(path).is_file():
            before_rows = int(_manifest(path).get("rows", 0))
            with JournalWriter(path, compact_on_close=True, async_compact=False):
                pass
            compacted = int(_manifest(path).get("rows", 0)) - before_rows
            result[name] = {"migrated": 0, "parts": len(_manifest(path).get("parts", [])),
                            "compacted_rows": compacted, "recovered": 0}
        else:
            result[name] = migrate_legacy(path)
    return result
