"""Worker threads for the RAR Incremental Updater — append-only history."""
from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QThread, Signal


DEFAULT_BACKUP_DIR = os.path.expanduser(
    "~/swerve_drive_jazzy/backups_rar")


# ---------------------------------------------------------------------------
def _append_log(log_path: str, level: str, line: str):
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {level}: {line}\n")
    except OSError:
        pass


def _sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _hash_file_worker(path: str) -> str:
    try:
        return _sha256_file(path)
    except OSError:
        return ""


def _load_manifest(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_manifest(path: str, data: dict):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


def _dated_suffix() -> str:
    return datetime.now().strftime("%d_%b_%Y_%H_%M").lower()


def _cpu_threads() -> int:
    return max(1, os.cpu_count() or 1)


def prepared_backup_path(output_dir: str | None = None) -> str:
    if output_dir is None:
        output_dir = DEFAULT_BACKUP_DIR
    return os.path.abspath(os.path.join(output_dir, "prepared_backup.rar"))


def _dictionary_switch(level: int) -> str:
    if level <= 1:
        return "-md16m"
    if level == 2:
        return "-md32m"
    return "-md64m"


def _repair_archive(archive_path: str, log_fn=None) -> bool:
    """Attempt `rar r -y` to rebuild a corrupt header.

    Refuses to run if the archive was modified in the last few seconds —
    it is almost certainly mid-append by another process, and repairing
    a live writer is what corrupts it again.

    Returns True if the archive is usable afterwards (rc in 0/1 and a
    follow-up `rar lb` succeeds), False otherwise.
    """
    try:
        age = time.time() - os.path.getmtime(archive_path)
    except OSError:
        age = 999.0
    if age < 5.0:
        if log_fn:
            log_fn(
                f"Archive was modified {age:.1f}s ago — looks like it is "
                f"still being written; skipping repair.", "WARN")
        return False

    if log_fn:
        log_fn("Attempting archive repair with `rar r -y`…", "WARN")
    try:
        rep = subprocess.run(
            ["rar", "r", "-y", archive_path],
            capture_output=True, text=True, timeout=1800)
    except FileNotFoundError:
        return False
    except Exception as e:
        if log_fn:
            log_fn(f"rar r failed to start: {e}", "ERROR")
        return False

    if rep.stdout and log_fn:
        for ln in rep.stdout.splitlines():
            log_fn(ln, "INFO")

    if rep.returncode not in (0, 1):
        if log_fn:
            log_fn(
                f"rar r failed (rc={rep.returncode}): "
                f"{rep.stderr.strip()}", "ERROR")
        return False

    # Verify the archive is listable now.
    try:
        chk = subprocess.run(
            ["rar", "lb", archive_path],
            capture_output=True, text=True, timeout=300)
    except Exception:
        return False
    return chk.returncode in (0, 1)


def _archive_listing_rows(stdout: str) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for line in stdout.splitlines():
        fields = line.split(None, 4)
        if len(fields) != 5:
            continue
        attributes, date, clock, name = (
            fields[0], fields[2], fields[3], fields[4])
        if (re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) is None
                or re.fullmatch(r"\d{2}:\d{2}", clock) is None):
            continue
        rows.append((attributes, name))
    return rows


def _build_tree_from_l_v(stdout: str) -> tuple[dict, int]:
    tree: dict = {}
    line_count = 0
    for attributes, entry in _archive_listing_rows(stdout):
        parts = entry.rstrip("/").split("/")
        node = tree
        for part in parts[:-1]:
            existing = node.get(part)
            if not isinstance(existing, dict):
                node[part] = {}
            node = node[part]
        name = parts[-1]
        if attributes.lower().startswith("d"):
            if not isinstance(node.get(name), dict):
                node[name] = {}
        elif not isinstance(node.get(name), dict):
            node[name] = None
        line_count += 1
    return tree, line_count


_DATED_ENTRY_PATTERN = re.compile(
    r"(?P<stem>.+)_(?P<timestamp>\d{2}_[a-z]{3}_\d{4}_\d{2}_\d{2})"
    r"(?P<ext>\.[^/]*)?$",
    re.IGNORECASE,
)


def _dated_entry_info(entry: str) -> tuple[str, str] | None:
    """Return an original archive path and timestamp for a dated entry."""
    path = PurePosixPath(entry)
    match = _DATED_ENTRY_PATTERN.fullmatch(path.name)
    if match is None:
        return None
    timestamp = match.group("timestamp").lower()
    try:
        datetime.strptime(timestamp, "%d_%b_%Y_%H_%M")
    except ValueError:
        return None
    original_name = (
        f"{match.group('stem')}{match.group('ext') or ''}")
    parent = str(path.parent)
    original_path = (
        f"{parent}/{original_name}" if parent != "." else original_name)
    return original_path, timestamp


def _archive_file_entries_from_l(stdout: str) -> list[str]:
    return [
        entry for attributes, entry in _archive_listing_rows(stdout)
        if not attributes.lower().startswith("d")
    ]


def _safe_archive_entry(entry: str) -> bool:
    path = PurePosixPath(entry)
    return not (
        path.is_absolute() or not path.parts
        or ".." in path.parts
        or path.parts[0].endswith(":")
        or "\n" in entry or "\r" in entry
    )


def _backup_dates(entries: list[str]) -> list[tuple[str, str]]:
    timestamps = {
        info[1] for entry in entries
        if (info := _dated_entry_info(entry)) is not None
    }
    return [
        (stamp, datetime.strptime(stamp, "%d_%b_%Y_%H_%M").strftime(
            "%d %b %Y %H:%M"))
        for stamp in sorted(
            timestamps,
            key=lambda value: datetime.strptime(
                value, "%d_%b_%Y_%H_%M"))
    ]


# ---------------------------------------------------------------------------
def _estimate_remaining_seconds(elapsed: float, progress: float) -> float:
    if elapsed <= 0 or progress <= 0:
        return -1.0
    if progress >= 1:
        return 0.0
    return elapsed * (1.0 - progress) / progress


class _TotalEtaThread(QThread):
    eta = Signal(float)

    def __init__(self):
        super().__init__()
        self._progress = 0.0
        self._progress_lock = threading.Lock()
        self._stop_event = threading.Event()

    def set_progress(self, percent: float):
        progress = max(0.0, min(1.0, percent / 100.0))
        with self._progress_lock:
            self._progress = max(self._progress, progress)

    def stop(self):
        self._stop_event.set()

    def run(self):
        started = time.monotonic()
        self.eta.emit(-1.0)
        while not self._stop_event.wait(1.0):
            with self._progress_lock:
                progress = self._progress
            seconds = _estimate_remaining_seconds(
                time.monotonic() - started, progress)
            self.eta.emit(seconds)
            if progress >= 1.0:
                return


class _WorkTracker:
    """Track completed count- or byte-based work for phase progress."""

    def __init__(self, total_work: float):
        self.total_work = max(1.0, float(total_work))
        self.done_work = 0.0

    def add(self, work: float = 1.0):
        self.done_work += work

    def fraction(self) -> float:
        return min(1.0, self.done_work / self.total_work)


# ---------------------------------------------------------------------------
class RarUpdateWorker(QThread):
    progress = Signal(int, str)
    eta = Signal(float)
    log = Signal(str, str)
    finished_update = Signal(bool, str)
    error = Signal(str)

    def __init__(self, source_dir: str, archive_path: str,
                 compression_level: int = 3, sync_deletes: bool = True):
        super().__init__()
        self.source_dir = os.path.abspath(source_dir)
        self.archive_path = os.path.abspath(archive_path)
        self.level = compression_level
        self.sync_deletes = sync_deletes
        self._cancel = False
        arch_dir = os.path.dirname(self.archive_path) or "."
        self.log_path = os.path.join(arch_dir, "log.txt")
        self.manifest_path = os.path.join(arch_dir, "manifest.json")
        self._t0 = 0.0
        self._eta_thread: _TotalEtaThread | None = None
        self._hash_progress_end = 25
        self._delete_progress_range = (25, 99)
        self._add_progress_range = (25, 99)
        self._initial_import_progress_range = (25, 99)

    def cancel(self):
        self._cancel = True

    def _emit(self, line: str, level: str = "INFO"):
        self.log.emit(line, level)
        _append_log(self.log_path, level, line)

    def _tick(self, pct: int, msg: str):
        """Publish overall progress to the UI and total-ETA worker."""
        if self._eta_thread is not None:
            self._eta_thread.set_progress(pct)
        self.progress.emit(pct, msg)

    # ------------------------------------------------------------------
    def run(self):
        self._t0 = time.time()

        # Serialize updates: refuse to start if another rar process is
        # already writing this archive. `rar` itself does not lock the
        # file, so two concurrent `rar a` processes will corrupt the
        # header. A lock file in the archive directory prevents that.
        lock_path = self.archive_path + ".lock"
        try:
            os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, f"{os.getpid()} {time.time():.0f}\n".encode())
            finally:
                os.close(fd)
        except FileExistsError:
            msg = (
                "Another update is already running for this archive "
                f"({lock_path}). If this is stale (e.g. from a crash), "
                "delete the lock file and retry.")
            self._emit(msg, "ERROR")
            self.error.emit(msg)
            return
        except OSError as e:
            msg = f"Could not create archive lock file {lock_path}: {e}"
            self._emit(msg, "ERROR")
            self.error.emit(msg)
            return

        self._eta_thread = _TotalEtaThread()
        self._eta_thread.eta.connect(self.eta)
        self._eta_thread.start()
        try:
            self._run_locked()
        finally:
            self._eta_thread.stop()
            self._eta_thread.wait()
            self._eta_thread = None
            try:
                os.unlink(lock_path)
            except OSError:
                pass

    def _run_locked(self):
        threads = _cpu_threads()
        self._emit("=== RAR update started ===")
        self._emit(f"Source : {self.source_dir}")
        self._emit(f"Archive: {self.archive_path}")
        self._emit(
            f"CPU threads: {threads}, dictionary: "
            f"{_dictionary_switch(self.level)}, compression: -m{self.level}, "
            f"sync_deletes: {self.sync_deletes}", "DEBUG")

        if self.archive_path.startswith(self.source_dir + os.sep):
            msg = ("Archive path must be OUTSIDE the source folder.\n"
                   f"Source:  {self.source_dir}\n"
                   f"Archive: {self.archive_path}")
            self._emit(msg, "ERROR")
            self.error.emit(msg)
            return

        if not os.path.isdir(self.source_dir):
            msg = f"Source folder does not exist:\n{self.source_dir}"
            self._emit(msg, "ERROR")
            self.error.emit(msg)
            return

        has_files = any(files for _r, _d, files in os.walk(self.source_dir))
        if not has_files:
            msg = f"No files found in source folder:\n{self.source_dir}"
            self._emit(msg, "ERROR")
            self.error.emit(msg)
            return

        os.makedirs(os.path.dirname(self.archive_path), exist_ok=True)
        archive_existed = os.path.isfile(self.archive_path)
        self._emit(f"Archive exists: {archive_existed}", "DEBUG")

        # If the archive exists but is corrupt, try repairing before
        # touching it further.
        if archive_existed:
            try:
                chk = subprocess.run(
                    ["rar", "lb", self.archive_path],
                    capture_output=True, text=True, timeout=300)
                if chk.returncode == 3:
                    self._emit(
                        "Existing archive reports corrupt header (rc=3) — "
                        "repairing before update.", "WARN")
                    if not _repair_archive(self.archive_path, self._emit):
                        msg = (
                            "The existing archive is corrupt and could not "
                            "be repaired with `rar r`. Restore from backup "
                            "or delete it to start fresh.")
                        self._emit(msg, "ERROR")
                        self.error.emit(msg)
                        return
            except Exception as e:
                self._emit(f"Pre-flight archive check failed: {e}", "DEBUG")

        previous = _load_manifest(self.manifest_path)
        self._emit(f"Manifest entries loaded: {len(previous)}", "DEBUG")
        changed_files, current_manifest, first_run = \
            self._detect_changed(previous)

        # ---- First run ----
        if not archive_existed:
            self._emit(
                "Archive does not exist yet — creating initial import with "
                "original file names.")
            try:
                ok = self._initial_import()
                if not ok:
                    return
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"
                self._emit(msg, "ERROR")
                self.error.emit(msg)
                return

            _save_manifest(self.manifest_path, current_manifest)
            self._emit(f"Manifest saved: {self.manifest_path}", "DEBUG")
            self._emit(
                f"Initial import complete ({len(current_manifest)} files).")
            self._tick(100, "Initial import complete.")
            self.finished_update.emit(
                True, "Archive created (initial import).")
            self._emit(f"Total time: {time.time() - self._t0:.1f}s", "DEBUG")
            self._emit("=== RAR update finished ===")
            return

        # ---- Detect deletions ----
        current_set = set(current_manifest.keys())
        previous_set = set(previous.keys())
        deleted_rel = previous_set - current_set
        self._emit(
            f"Change summary: {len(changed_files)} changed, "
            f"{len(deleted_rel)} deleted", "DEBUG")
        if deleted_rel:
            self._emit(
                f"Deleted files ({len(deleted_rel)}): "
                f"{list(deleted_rel)[:10]}", "DEBUG")

        if self.sync_deletes and deleted_rel:
            if changed_files:
                self._delete_progress_range = (25, 35)
                self._add_progress_range = (35, 99)
            else:
                self._delete_progress_range = (25, 99)
        elif changed_files:
            self._add_progress_range = (25, 99)

        # ---- Nothing to do ----
        if not changed_files and not deleted_rel:
            self._emit("No files changed or deleted — archive not modified.")
            self._tick(100, "Nothing changed.")
            self.finished_update.emit(True, "No changes.")
            self._emit(f"Total time: {time.time() - self._t0:.1f}s", "DEBUG")
            self._emit("=== RAR update finished ===")
            return

        # ---- Remove only original entries whose source files were deleted. ----
        if self.sync_deletes and deleted_rel:
            self._emit(
                f"Removing deleted source entries "
                f"({len(deleted_rel)} file(s) removed from source)…")
            if not self._sync_deletes(deleted_rel):
                msg = (
                    "Could not remove deleted source entries from the "
                    "archive; the manifest was not updated. See the log "
                    "and retry.")
                self._emit(msg, "ERROR")
                self.error.emit(msg)
                return
            _save_manifest(self.manifest_path, current_manifest)
            self._emit(f"Manifest saved after sync: "
                       f"{self.manifest_path}", "DEBUG")
        elif deleted_rel and not self.sync_deletes:
            self._emit(
                f"{len(deleted_rel)} file(s) deleted from source — "
                f"sync_deletes disabled, entries kept in archive.",
                "DEBUG")

        # ---- Dated copies for changed files ----
        if changed_files:
            self._emit(
                f"Adding {len(changed_files)} new dated entr"
                f"{'y' if len(changed_files) == 1 else 'ies'} "
                f"(existing entries left untouched)…")
            ok_count, fail_count = self._add_dated_copies(changed_files)
            _save_manifest(self.manifest_path, current_manifest)
            self._emit(f"Manifest saved: {self.manifest_path}", "DEBUG")

            if fail_count == 0:
                self._emit(f"Done: {ok_count} new dated entries added.")
                self.finished_update.emit(
                    True, f"{ok_count} new dated entries added.")
            else:
                self._emit(f"Done with {fail_count} failure(s).", "WARN")
                self.finished_update.emit(
                    True, f"{ok_count} added, {fail_count} failed.")
        else:
            # Delete-only update
            self._emit(
                f"Done: {len(deleted_rel)} entry(s) removed from archive.")
            self.finished_update.emit(
                True, f"{len(deleted_rel)} entry(s) removed.")
        self._tick(100, "Update complete.")
        self._emit(f"Total time: {time.time() - self._t0:.1f}s", "DEBUG")
        self._emit("=== RAR update finished ===")

    # ------------------------------------------------------------------
    def _sync_deletes(self, deleted_rel: set[str]) -> bool:
        """Delete removed source files without touching dated archive copies."""
        src_name = os.path.basename(self.source_dir)
        entries = [
            os.path.join(src_name, rel).replace(os.sep, "/")
            for rel in sorted(deleted_rel)
        ]
        cmd = ["rar", "d", "-y", self.archive_path, *entries]
        self._emit("Delete pass: " + " ".join(cmd), "DEBUG")
        _append_log(self.log_path, "INFO", f"Delete cmd: {' '.join(cmd)}")

        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1)
        if proc.stdout is None:
            proc.wait()
            self._emit("Could not capture RAR delete output.", "ERROR")
            return False
        deleting = 0
        with proc.stdout:
            for line in proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                self.log.emit(line, "INFO")
                _append_log(self.log_path, "rar", line)
                if (line.startswith("Deleting ")
                        and not line.startswith("Deleting from ")):
                    deleting += 1
                    self._emit(f"Deleted from archive: {line}")
                    start, end = self._delete_progress_range
                    fraction = min(1.0, deleting / len(deleted_rel))
                    pct = start + int((end - start) * fraction)
                    self._tick(pct, f"Deleting {deleting}/{len(deleted_rel)}")
                if self._cancel:
                    # Do not terminate RAR mid-write; it writes the header
                    # last, so killing it can corrupt the archive.
                    self._emit(
                        "Cancel requested — letting the current rar delete "
                        "finish to keep the archive header intact.", "WARN")
        proc.wait()
        rc = proc.returncode
        if rc not in (0, 1):
            self._emit(f"Delete pass rar exited {rc}.", "WARN")
            return False
        self._emit(f"Delete pass complete — {deleting} entry(s) deleted.")
        self._tick(
            self._delete_progress_range[1],
            f"Delete pass complete — {deleting} entry(s) deleted.")
        return True

    # ------------------------------------------------------------------
    def _detect_changed(self, previous: dict):
        first_run = not previous
        files = []
        for root, _dirs, names in os.walk(self.source_dir):
            for name in names:
                files.append(os.path.join(root, name))
        total = len(files)
        self._emit(f"Found {total} files to scan.", "DEBUG")
        workers = _cpu_threads()
        self._emit(f"Using {workers} worker process(es) for hashing.",
                   "DEBUG")

        changed = []
        current = {}
        done = 0

        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(_hash_file_worker, full): full
                for full in files
            }
            for fut in as_completed(futures):
                if self._cancel:
                    pool.shutdown(wait=False, cancel_futures=True)
                    return [], current, first_run
                full = futures[fut]
                rel = os.path.relpath(full, self.source_dir)
                try:
                    digest = fut.result()
                except Exception:
                    continue
                if not digest:
                    continue
                current[rel] = digest
                if not first_run and previous.get(rel) != digest:
                    changed.append((full, rel))
                    self._emit(f"Changed: {rel}", "DEBUG")
                done += 1
                pct = int(self._hash_progress_end * done / max(1, total))
                self._tick(pct, f"Hashing {done}/{total}: {rel}")

        if first_run:
            self._emit(f"Scanned {total} files (first run).")
        else:
            self._emit(
                f"Scanned {total} files; {len(changed)} file(s) changed "
                f"since last update.")
        return changed, current, first_run

    def _initial_import(self) -> bool:
        parent = os.path.dirname(self.source_dir)
        src_name = os.path.basename(self.source_dir)

        # Total uncompressed bytes of the source tree, for the ETA.
        total_bytes = 0
        for root, _dirs, names in os.walk(self.source_dir):
            for name in names:
                try:
                    total_bytes += os.path.getsize(
                        os.path.join(root, name))
                except OSError:
                    pass
        total_bytes = max(1, total_bytes)

        threads = _cpu_threads()
        cmd = ["rar", "a", "-r", f"-m{self.level}", f"-mt{threads}",
               _dictionary_switch(self.level), "-y",
               self.archive_path, src_name]
        self._emit(f"Initial import (cwd={parent}): " + " ".join(cmd),
                   "DEBUG")

        tracker = _WorkTracker(total_work=total_bytes)

        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, cwd=parent)
        added = 0
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            self.log.emit(line, "INFO")
            _append_log(self.log_path, "rar", line)
            if line.startswith(("Adding", "Updating")):
                added += 1
                # Estimate the size of the file named in the line.
                work = 0.0
                # rar prints "Adding   src/<rel>" or "Updating src/<rel>"
                try:
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        relpath = parts[1].split("  ")[0].strip()
                        full = os.path.join(parent, relpath)
                        work = float(os.path.getsize(full))
                except Exception:
                    work = 0.0
                tracker.add(work)
                start, end = self._initial_import_progress_range
                pct = start + int((end - start) * tracker.fraction())
                self._tick(pct, line[:120])
            if self._cancel:
                # See note in _sync_deletes: do not terminate.
                self._emit(
                    "Cancel requested — letting the initial import finish "
                    "to keep the archive header intact.", "WARN")
        proc.wait()
        rc = proc.returncode
        tracker.done_work = tracker.total_work
        if rc not in (0, 1):
            msg = f"rar exited with code {rc} (see log)."
            self._emit(msg, "ERROR")
            self.error.emit(msg)
            return False
        self._emit(f"rar finished: rc={rc}", "DEBUG")
        return True

    def _add_dated_copies(self, changed_files):
        date_str = _dated_suffix()
        src_name = os.path.basename(self.source_dir)
        tmp_root = tempfile.mkdtemp(prefix="rar_batch_",
                                    dir=tempfile.gettempdir())
        try:
            added_paths = []
            added_sizes = []          # uncompressed bytes, per entry
            for full, rel in changed_files:
                stem, ext = os.path.splitext(os.path.basename(rel))
                rel_folder = os.path.dirname(rel)
                archive_folder = (os.path.join(src_name, rel_folder)
                                  if rel_folder else src_name)
                new_name = f"{stem}_{date_str}{ext}"
                new_rel_in_archive = os.path.join(archive_folder, new_name)
                target = os.path.join(tmp_root, new_rel_in_archive)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(full, target)
                added_paths.append(new_rel_in_archive)
                try:
                    added_sizes.append(os.path.getsize(target))
                except OSError:
                    added_sizes.append(0)

            if not added_paths:
                return 0, 0

            missing = [p for p in added_paths
                       if not os.path.isfile(os.path.join(tmp_root, p))]
            if missing:
                self._emit(
                    f"Batch: {len(missing)} temp file(s) missing, aborting",
                    "WARN")
                return 0, len(added_paths)

            total_bytes = sum(added_sizes) or 1
            total_files = len(added_paths)
            avg_bytes = total_bytes / max(1, total_files)

            threads = _cpu_threads()
            cmd = ["rar", "u", f"-m{self.level}", f"-mt{threads}",
                   _dictionary_switch(self.level), "-y",
                   self.archive_path] + added_paths
            self._emit(
                f"Batch update {len(added_paths)} dated copies "
                f"(cwd={tmp_root}): {' '.join(cmd[:8])} …", "DEBUG")
            _append_log(self.log_path, "INFO",
                        f"Batch cmd full: {' '.join(cmd)}")

            before_count = self._count_archive_entries()
            self._emit(f"Archive entries before batch: {before_count}",
                       "DEBUG")

            tracker = _WorkTracker(total_work=total_bytes)

            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, cwd=tmp_root)
            added = 0
            for line in proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                _append_log(self.log_path, "rar", line)
                if line.startswith(("Adding", "Updating")):
                    # Try to find the file's real size to weight the ETA.
                    matched_path = None
                    for p in added_paths:
                        if p in line:
                            matched_path = p
                            break
                    if matched_path is not None:
                        idx = added_paths.index(matched_path)
                        work = (added_sizes[idx]
                                if idx < len(added_sizes) else avg_bytes)
                    else:
                        work = avg_bytes
                    added += 1
                    tracker.add(work)
                    start, end = self._add_progress_range
                    pct = start + int((end - start) * tracker.fraction())
                    self._tick(pct, line[:120])
                if self._cancel:
                    # Do not terminate — RAR writes the header last.
                    self._emit(
                        "Cancel requested — letting the current rar batch "
                        "finish to keep the archive header intact.", "WARN")
            proc.wait()
            rc = proc.returncode

            tracker.done_work = tracker.total_work

            after_count = self._count_archive_entries()
            self._emit(f"Archive entries after batch:  {after_count}",
                       "DEBUG")
            self._emit(f"Expected after = {before_count} + {total_files} = "
                       f"{before_count + total_files}", "DEBUG")

            if rc in (0, 1):
                self._emit(
                    f"Batch: {total_files} dated copies added (rc={rc}), "
                    f"archive grew {before_count} → {after_count}")
                return total_files, 0
            elif rc == 3:
                self._emit(
                    "Batch rar reports corrupt header (rc=3) — "
                    "archive may need `rar r -y`.", "ERROR")
                return 0, total_files
            else:
                self._emit(f"Batch rar exited {rc}.", "WARN")
                return 0, total_files
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    def _count_archive_entries(self) -> int:
        try:
            r = subprocess.run(
                ["rar", "lb", self.archive_path],
                capture_output=True, text=True, timeout=300)
            if r.returncode not in (0, 1):
                return -1
            return sum(1 for ln in r.stdout.splitlines() if ln.strip())
        except Exception:
            return -1


# ---------------------------------------------------------------------------
class RarListWorker(QThread):
    finished_list = Signal(dict)
    log = Signal(str, str)
    error = Signal(str)

    def __init__(self, archive_path: str):
        super().__init__()
        self.archive_path = os.path.abspath(archive_path)

    def _run_listing(self):
        return subprocess.run(
            ["rar", "l", "-v", self.archive_path],
            capture_output=True, text=True, timeout=300)

    def run(self):
        try:
            last_tree: dict = {}
            for attempt in range(4):
                r = self._run_listing()

                # rc=3 means corrupt header — attempt a repair, then retry.
                # _repair_archive refuses to act if the file was modified
                # <5s ago, which is the "another rar is mid-append" case.
                if r.returncode == 3:
                    self.log.emit(
                        "rar l -v reports corrupt header (rc=3) — "
                        "attempting repair with `rar r -y`…", "WARN")
                    if not _repair_archive(
                            self.archive_path,
                            lambda line, lvl: self.log.emit(line, lvl)):
                        self.error.emit(
                            "Archive header is corrupt and `rar r` did not "
                            "succeed. If an update is still running, wait "
                            "for it to finish and retry. Otherwise the "
                            "archive may need to be restored from backup "
                            "or recreated.")
                        return
                    r = self._run_listing()

                if r.returncode not in (0, 1):
                    self.error.emit(
                        f"rar l -v returned {r.returncode}:\n"
                        f"{r.stderr.strip()}")
                    return

                tree, line_count = _build_tree_from_l_v(r.stdout)
                last_tree = tree

                try:
                    size = os.path.getsize(self.archive_path)
                except OSError:
                    size = 0

                self.log.emit(
                    f"RarListWorker attempt {attempt}: {line_count} lines, "
                    f"size={size}", "DEBUG")

                if size > 1024 * 1024 and line_count < 10 and attempt < 3:
                    self.log.emit(
                        f"RarListWorker: retry (partial listing, "
                        f"size>1MB but only {line_count} lines)", "DEBUG")
                    time.sleep(0.5)
                    continue
                break

            self.finished_list.emit(last_tree)
        except FileNotFoundError:
            self.error.emit("rar executable not found.")
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
class _BackupCancelled(Exception):
    pass


class RarPrepareBackupWorker(QThread):
    dates_ready = Signal(list)
    finished_prepare = Signal(bool, str)
    cancelled = Signal()
    progress = Signal(int, str)
    log = Signal(str, str)
    error = Signal(str)

    def __init__(self, archive_path: str,
                 selected_timestamp: str | None = None,
                 output_dir: str | None = None):
        super().__init__()
        self.archive_path = os.path.abspath(archive_path)
        self.selected_timestamp = selected_timestamp
        self.output_dir = output_dir
        self._cancel_requested = threading.Event()
        self._process_lock = threading.Lock()
        self._process = None
        self._heartbeat_interval = 10.0

    def _log(self, message: str, level: str = "INFO"):
        self.log.emit(message, level)

    def cancel(self):
        self._cancel_requested.set()
        with self._process_lock:
            process = self._process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass

    def _check_cancelled(self):
        if self._cancel_requested.is_set():
            raise _BackupCancelled()

    def _start_process(self, command: list[str], **kwargs):
        self._check_cancelled()
        process = subprocess.Popen(command, **kwargs)
        with self._process_lock:
            self._process = process
            cancelled = self._cancel_requested.is_set()
        if cancelled:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            process.wait()
            self._clear_process(process)
            raise _BackupCancelled()
        return process

    def _clear_process(self, process):
        with self._process_lock:
            if self._process is process:
                self._process = None

    def _run_captured(self, command: list[str], timeout: int):
        self._log(f"$ {shlex.join(command)}", "DEBUG")
        started = time.monotonic()
        process = self._start_process(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True)
        try:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as e:
                if process.poll() is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                process.communicate()
                if self._cancel_requested.is_set():
                    raise _BackupCancelled() from e
                raise RuntimeError(
                    f"RAR command timed out after {timeout} seconds.") from e
        finally:
            self._clear_process(process)
        self._check_cancelled()
        self._log(
            f"Command finished with exit code {process.returncode} "
            f"({time.monotonic() - started:.1f}s).",
            "DEBUG",
        )
        if stderr.strip():
            self._log(stderr.strip(), "WARN")
        return subprocess.CompletedProcess(
            command, process.returncode, stdout, stderr)

    def _list_files(self) -> list[str]:
        result = self._run_captured(
            ["rar", "l", "-v", self.archive_path],
            timeout=300)
        if result.returncode not in (0, 1):
            raise RuntimeError(
                f"rar l -v returned {result.returncode}:\n"
                f"{result.stderr.strip()}")
        rows = _archive_listing_rows(result.stdout)
        for attributes, entry in rows:
            if (attributes.lower().startswith("d")
                    and not _safe_archive_entry(entry)):
                raise ValueError(f"Unsafe path in archive: {entry}")
        entries = [
            entry for attributes, entry in rows
            if not attributes.lower().startswith("d")
        ]
        self._log(f"Archive listing found {len(entries)} files.")
        return entries

    def _copy_file(self, source: str, destination: str):
        with open(source, "rb") as source_file, open(destination, "wb") as out:
            while True:
                self._check_cancelled()
                chunk = source_file.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)

    def _run_rar_with_progress(
            self, command: list[str], start: int, end: int,
            total: int, action_prefixes: tuple[str, ...],
            action_label: str, cwd: str | None = None
            ) -> tuple[int, list[str]]:
        self._log(f"$ {shlex.join(command)}", "DEBUG")
        started = time.monotonic()
        process = self._start_process(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0, cwd=cwd)
        output_tail: list[str] = []
        completed = 0
        last_percent = start
        log_interval = max(1, (total + 999) // 1000)
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        pending = ""
        action_active = False
        next_heartbeat = started + self._heartbeat_interval

        def emit_heartbeat():
            nonlocal next_heartbeat
            now = time.monotonic()
            if now < next_heartbeat:
                return
            elapsed = int(now - started)
            if completed:
                message = (
                    f"{action_label}: RAR is still running "
                    f"({elapsed}s elapsed; {min(completed, total):,}/"
                    f"{total:,} file entries reported).")
            else:
                message = (
                    f"{action_label}: RAR is still running "
                    f"({elapsed}s elapsed; waiting for the first file "
                    "status).")
            self.progress.emit(last_percent, message)
            self._log(message)
            next_heartbeat = now + self._heartbeat_interval

        def emit_progress(percent: int, message: str):
            nonlocal last_percent
            if percent > last_percent:
                self.progress.emit(percent, message)
                last_percent = percent

        def process_record(record: str, complete: bool):
            nonlocal completed, action_active
            cleaned = record.replace("\x08", "").replace("\r", "")
            stripped = cleaned.strip()
            lower = stripped.lower()
            if complete and stripped:
                output_tail.append(stripped)
                if len(output_tail) > 20:
                    output_tail.pop(0)

            is_action = (
                lower.startswith(action_prefixes)
                and not lower.startswith((
                    "extracting from ", "adding to ", "updating archive "))
            )
            if is_action:
                if not action_active:
                    completed += 1
                    action_active = True
                    if (completed <= 10 or completed % log_interval == 0
                            or completed == total):
                        self._log(
                            f"{action_label}: {stripped}",
                            "DEBUG",
                        )

                percentages = re.findall(r"(\d{1,3})\s*%", cleaned)
                if percentages:
                    rar_percent = min(100, int(percentages[-1]))
                    mapped_percent = start + int(
                        (end - start) * rar_percent / 100)
                    emit_progress(
                        mapped_percent,
                        f"{action_label}: RAR operation "
                        f"{rar_percent}%.",
                    )
                elif complete:
                    mapped_percent = start + int(
                        (end - start) * min(completed, total)
                        / max(1, total))
                    emit_progress(
                        mapped_percent,
                        f"{action_label} ({min(completed, total)}/{total}).",
                    )

            if complete:
                action_active = False

        if process.stdout is None:
            process.kill()
            process.wait()
            self._clear_process(process)
            raise RuntimeError("Could not read RAR operation progress.")
        self.progress.emit(start, f"{action_label}: RAR process started.")
        try:
            while True:
                timeout = max(0.0, next_heartbeat - time.monotonic())
                readable, _writable, _exceptional = select.select(
                    [process.stdout], [], [], timeout)
                if not readable:
                    emit_heartbeat()
                    continue
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    if process.poll() is None:
                        while process.poll() is None:
                            try:
                                process.wait(timeout=self._heartbeat_interval)
                            except subprocess.TimeoutExpired:
                                emit_heartbeat()
                    break
                pending += decoder.decode(chunk)
                while "\n" in pending:
                    record, pending = pending.split("\n", 1)
                    process_record(record, complete=True)
                if pending:
                    process_record(pending, complete=False)
                emit_heartbeat()
            pending += decoder.decode(b"", final=True)
            if pending:
                process_record(pending, complete=True)
            return_code = process.wait()
        except BaseException:
            if process.poll() is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                process.wait()
            raise
        finally:
            process.stdout.close()
            self._clear_process(process)
        self._check_cancelled()
        self._log(
            f"RAR command finished with exit code {return_code} "
            f"({time.monotonic() - started:.1f}s); "
            f"{completed} item(s) reported.",
            "DEBUG",
        )
        return return_code, output_tail

    def _prepare(self, entries: list[str]):
        self._check_cancelled()
        available_dates = {stamp for stamp, _ in _backup_dates(entries)}
        if self.selected_timestamp not in available_dates:
            raise ValueError(
                "The selected date/time is no longer available in the "
                "archive. Refresh the list and try again.")

        original_entries: set[str] = set()
        dated_entries: dict[str, str] = {}
        for entry in entries:
            self._check_cancelled()
            info = _dated_entry_info(entry)
            if info is None:
                original_entries.add(entry)
            else:
                original, timestamp = info
                original_entries.add(original)
                if timestamp == self.selected_timestamp:
                    dated_entries[original] = entry
        self._log(
            f"Selected snapshot {self.selected_timestamp}: "
            f"{len(dated_entries)} snapshot file(s) will replace originals; "
            f"{len(original_entries) - len(dated_entries)} original "
            "file(s) will retain their archived contents.")

        source_entries = {
            original: dated_entries.get(original, original)
            for original in original_entries
        }
        for entry in (set(entries) | original_entries
                      | set(source_entries.values())):
            if not _safe_archive_entry(entry):
                raise ValueError(
                    f"Unsafe path in archive: {entry}")

        output_archive = prepared_backup_path(self.output_dir)
        output_dir = os.path.dirname(output_archive)
        if os.path.abspath(output_archive) == self.archive_path:
            raise ValueError(
                "The selected archive is already named "
                "'prepared_backup.rar'. Choose a different source archive.")
        if os.path.exists(output_archive) and os.path.samefile(
                self.archive_path, output_archive):
            raise ValueError(
                "The prepared archive path points to the source archive.")

        staging_dir = tempfile.mkdtemp(prefix="rar_prepared_")
        os.makedirs(output_dir, exist_ok=True)
        fd, temporary_archive = tempfile.mkstemp(
            prefix=".prepared_backup_", suffix=".rar", dir=output_dir)
        os.close(fd)
        os.unlink(temporary_archive)
        try:
            extracted_dir = os.path.join(staging_dir, "extracted")
            prepared_dir = os.path.join(staging_dir, "prepared")
            os.makedirs(extracted_dir)
            os.makedirs(prepared_dir)

            roots: set[str] = set()
            originals = sorted(original_entries)
            total_files = max(1, len(originals))
            log_interval = max(1, (len(originals) + 999) // 1000)
            source_files = sorted(set(source_entries.values()))
            self._log(
                f"Preparing {len(originals)} original file(s) from "
                f"{len(source_files)} archive entry/entries.")
            self._log(
                f"Extracting all {len(entries)} archive files sequentially; "
                "only selected original files will be staged.")

            self.progress.emit(0, "Extracting archive files…")
            extract_command = [
                "rar", "x", "-y", self.archive_path, extracted_dir + os.sep,
            ]
            return_code, output_tail = self._run_rar_with_progress(
                extract_command, 5, 60, len(entries),
                ("extracting",), "Extracted files")
            if return_code not in (0, 1):
                raise RuntimeError(
                    f"rar x returned {return_code}:\n"
                    f"{os.linesep.join(output_tail).strip()}")

            for index, original in enumerate(originals):
                self._check_cancelled()
                source_entry = source_entries[original]
                source_path = os.path.join(
                    extracted_dir, *PurePosixPath(source_entry).parts)
                if not os.path.isfile(source_path):
                    raise RuntimeError(
                        f"RAR did not extract expected file: {source_entry}")
                relative = PurePosixPath(original)
                destination = os.path.join(prepared_dir, *relative.parts)
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                self._copy_file(source_path, destination)
                roots.add(relative.parts[0])
                if (index < 10 or (index + 1) % log_interval == 0
                        or index + 1 == len(originals)):
                    self._log(
                        f"Staged file {index + 1}/{len(originals)}: "
                        f"{original}",
                        "DEBUG",
                    )
                self.progress.emit(
                    60 + int(15 * (index + 1) / total_files),
                    f"Prepared file {index + 1} of {len(originals)}.")

            command = [
                "rar", "a", "-r", "-y", temporary_archive, *sorted(roots)]
            self.progress.emit(76, "Creating prepared_backup.rar…")
            return_code, output_tail = self._run_rar_with_progress(
                command, 76, 94, len(originals),
                ("adding", "updating"), "Added files", cwd=prepared_dir)
            if return_code not in (0, 1):
                raise RuntimeError(
                    f"rar a returned {return_code}:\n"
                    f"{os.linesep.join(output_tail).strip()}")

            self.progress.emit(95, "Verifying prepared_backup.rar…")
            check = self._run_captured(
                ["rar", "l", "-v", temporary_archive],
                timeout=300)
            if check.returncode not in (0, 1):
                raise RuntimeError(
                    "Could not verify the prepared archive:\n"
                    f"{check.stderr.strip()}")
            prepared_entries = set(_archive_file_entries_from_l(check.stdout))
            if prepared_entries != original_entries:
                raise RuntimeError(
                    "Prepared archive verification failed: it does not "
                    "contain exactly the original file paths.")
            self._log(
                f"Verification passed: all {len(prepared_entries)} original "
                "file path(s) are present, with no dated snapshots.")

            self._check_cancelled()
            os.replace(temporary_archive, output_archive)
            self._log(f"Prepared archive saved to {output_archive}.")
            self.progress.emit(98, "Finalizing prepared_backup.rar…")
            return output_archive, len(original_entries)
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
            if os.path.exists(temporary_archive):
                os.unlink(temporary_archive)

    def run(self):
        try:
            if not os.path.isfile(self.archive_path):
                raise FileNotFoundError(
                    f"Archive does not exist:\n{self.archive_path}")
            if self.selected_timestamp is not None:
                self._log(
                    f"Starting prepared backup from {self.archive_path}; "
                    f"selected snapshot: {self.selected_timestamp}.")
                self.progress.emit(0, "Reading the backup archive…")
            entries = self._list_files()
            if self.selected_timestamp is None:
                self.dates_ready.emit(_backup_dates(entries))
                return

            output_archive, file_count = self._prepare(entries)
            self._check_cancelled()
            self.progress.emit(100, "Prepared backup created.")
            self.finished_prepare.emit(
                True,
                f"Created {output_archive} with {file_count} original files.")
        except _BackupCancelled:
            self.cancelled.emit()
        except FileNotFoundError as e:
            if e.filename == "rar":
                self.error.emit("rar executable not found.")
            else:
                self.error.emit(str(e))
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
class RarReadWorker(QThread):
    finished_read = Signal(bytes, str)
    error = Signal(str)

    def __init__(self, archive_path: str, internal_path: str):
        super().__init__()
        self.archive_path = os.path.abspath(archive_path)
        self.internal_path = internal_path

    def run(self):
        try:
            r = subprocess.run(
                ["rar", "p", "-inul", self.archive_path, self.internal_path],
                capture_output=True, timeout=600)
            if r.returncode == 3:
                self.error.emit(
                    "Archive header is corrupt (rc=3). Repair with "
                    "`rar r -y <archive>` and retry.")
                return
            if r.returncode not in (0, 1):
                self.error.emit(
                    f"rar p returned {r.returncode}:\n"
                    f"{r.stderr.decode(errors='replace').strip()}")
                return
            self.finished_read.emit(r.stdout, self.internal_path)
        except FileNotFoundError:
            self.error.emit("rar executable not found.")
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
class RarExtractWorker(QThread):
    finished_extract = Signal(str)
    error = Signal(str)

    def __init__(self, archive_path: str, entry: str, destination: str,
                 is_folder: bool):
        super().__init__()
        self.archive_path = os.path.abspath(archive_path)
        self.entry = entry
        self.destination = os.path.abspath(destination)
        self.is_folder = is_folder

    def run(self):
        try:
            if not os.path.isfile(self.archive_path):
                raise FileNotFoundError(
                    f"Archive does not exist:\n{self.archive_path}")
            entry_path = PurePosixPath(self.entry)
            if (entry_path.is_absolute() or not entry_path.parts
                    or ".." in entry_path.parts):
                raise ValueError(f"Unsafe archive path: {self.entry}")

            if self.is_folder:
                os.makedirs(self.destination, exist_ok=True)
                command = [
                    "rar", "x", "-inul", "-o+", "-y",
                    self.archive_path, self.entry,
                    self.destination + os.sep,
                ]
                result = subprocess.run(
                    command, capture_output=True, text=True, timeout=1800)
                if result.returncode not in (0, 1):
                    raise RuntimeError(
                        f"rar exited {result.returncode}:\n"
                        f"{result.stderr.strip()}")
                message = (
                    f"Folder '{self.entry}' extracted to:\n"
                    f"{self.destination}")
            else:
                with tempfile.TemporaryDirectory(
                        prefix="rar_extract_") as temporary_dir:
                    result = subprocess.run(
                        ["rar", "x", "-inul", "-y", self.archive_path,
                         self.entry, temporary_dir + os.sep],
                        capture_output=True, text=True, timeout=600)
                    if result.returncode not in (0, 1):
                        raise RuntimeError(
                            f"rar exited {result.returncode}:\n"
                            f"{result.stderr.strip()}")
                    extracted_file = os.path.join(
                        temporary_dir, *entry_path.parts)
                    if not os.path.isfile(extracted_file):
                        raise RuntimeError(
                            f"RAR did not extract file: {self.entry}")
                    os.makedirs(os.path.dirname(self.destination), exist_ok=True)
                    shutil.copyfile(extracted_file, self.destination)
                message = (
                    f"Saved:\n{self.destination}\n"
                    f"({os.path.getsize(self.destination):,} bytes)")

            self.finished_extract.emit(message)
        except FileNotFoundError as e:
            if e.filename == "rar":
                self.error.emit("rar executable not found.")
            else:
                self.error.emit(str(e))
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
class RarSaveDatedWorker(QThread):
    finished_dated = Signal(bool, str, str)
    error = Signal(str)

    def __init__(self, archive_path: str, internal_path: str,
                 local_file: str, compression_level: int = 3,
                 date_str: str | None = None):
        super().__init__()
        self.archive_path = os.path.abspath(archive_path)
        self.internal_path = internal_path
        self.local_file = os.path.abspath(local_file)
        self.level = compression_level
        self.date_str = date_str or _dated_suffix()
        self.log_path = os.path.join(
            os.path.dirname(self.archive_path) or ".", "log.txt")

    def _dated_internal(self) -> str:
        folder = os.path.dirname(self.internal_path)
        base = os.path.basename(self.internal_path)
        stem, ext = os.path.splitext(base)
        new_base = f"{stem}_{self.date_str}{ext}"
        return os.path.join(folder, new_base) if folder else new_base

    def run(self):
        try:
            if not os.path.isfile(self.local_file):
                self.error.emit(
                    f"Local file does not exist:\n{self.local_file}")
                return
            if not os.path.isfile(self.archive_path):
                self.error.emit(
                    f"Archive does not exist:\n{self.archive_path}")
                return

            new_internal = self._dated_internal()
            tmp_root = tempfile.mkdtemp(prefix="rar_dated_",
                                        dir=tempfile.gettempdir())
            try:
                target = os.path.join(tmp_root, new_internal)
                os.makedirs(os.path.dirname(target) or tmp_root, exist_ok=True)
                shutil.copy2(self.local_file, target)

                threads = _cpu_threads()
                add_cmd = ["rar", "u", f"-m{self.level}", f"-mt{threads}",
                           _dictionary_switch(self.level), "-y",
                           self.archive_path, new_internal]
                _append_log(self.log_path, "INFO",
                            f"Manual dated copy (cwd={tmp_root}): "
                            f"{' '.join(add_cmd)}")
                r2 = subprocess.run(add_cmd, capture_output=True, text=True,
                                    timeout=600, cwd=tmp_root)
                for ln in (r2.stdout or "").splitlines():
                    _append_log(self.log_path, "rar", ln)

                if r2.returncode in (0, 1):
                    self.finished_dated.emit(
                        True,
                        f"Added dated copy: {new_internal}",
                        new_internal)
                elif r2.returncode == 3:
                    self.finished_dated.emit(
                        False,
                        "Archive header is corrupt (rc=3). Repair with "
                        "`rar r -y <archive>` and retry.",
                        new_internal)
                else:
                    self.finished_dated.emit(
                        False,
                        f"rar exited {r2.returncode}:\n{r2.stderr.strip()}",
                        new_internal)
            finally:
                shutil.rmtree(tmp_root, ignore_errors=True)
        except FileNotFoundError:
            self.error.emit("rar executable not found.")
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
class RarDeleteWorker(QThread):
    """Delete one entry (or a folder subtree) from the archive."""
    finished_delete = Signal(bool, str)
    error = Signal(str)

    def __init__(self, archive_path: str, entry: str, is_folder: bool):
        super().__init__()
        self.archive_path = os.path.abspath(archive_path)
        self.entry = entry
        self.is_folder = is_folder
        self.log_path = os.path.join(
            os.path.dirname(self.archive_path) or ".", "log.txt")

    def run(self):
        try:
            if not os.path.isfile(self.archive_path):
                self.error.emit(
                    f"Archive does not exist:\n{self.archive_path}")
                return

            if self.is_folder:
                pattern = self.entry.rstrip("/") + "/" + "*"
                cmd = ["rar", "d", "-inul", "-y",
                       self.archive_path, pattern]
            else:
                cmd = ["rar", "d", "-inul", "-y",
                       self.archive_path, self.entry]

            _append_log(self.log_path, "INFO",
                        f"Delete cmd: {' '.join(cmd)}")
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=600)
            for ln in (r.stdout or "").splitlines():
                _append_log(self.log_path, "rar", ln)

            if r.returncode in (0, 1):
                self.finished_delete.emit(
                    True, f"Deleted: {self.entry}")
            elif r.returncode == 3:
                self.finished_delete.emit(
                    False,
                    "Archive header is corrupt (rc=3). Repair with "
                    "`rar r -y <archive>` and retry.")
            else:
                self.finished_delete.emit(
                    False,
                    f"rar exited {r.returncode}:\n{r.stderr.strip()}")
        except FileNotFoundError:
            self.error.emit("rar executable not found.")
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")