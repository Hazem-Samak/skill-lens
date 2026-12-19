"""Reproducible sandbox benchmark for full-screen snapshot capture (#37).

Reuses the 400-skill fixture builder from ``benchmark_discovery_cache.py``:
80 shared skills linked from eight agent paths plus 320 plugin skills. The real
user home is never read: every run materializes a throwaway sandbox home,
activates the sandbox, and counts work at the actual import sites used by
snapshot capture.

Run against a base checkout and this branch checkout:

    PYTHONPATH=/path/to/base python scripts/benchmark_snapshot_capture.py --runs 5
    PYTHONPATH=/path/to/branch python scripts/benchmark_snapshot_capture.py --runs 5

Cases:
  startup      capture_session on the fixture with the normal snapshot limit
  refresh      a second capture_session with the next generation (same work
               because Skill Lens keeps no cross-generation cache)
  exact_limit  capture_session with the limit equal to the fixture payload,
               exercising bounded parsing and hashing at the inclusive ceiling
  refusal      capture_session with a limit genuinely below the fixture payload;
               must refuse before any parse, hash or payload byte read

Counts distinguish bounded and unbounded parse/hash entry points so moving a
call behind a bounded helper cannot hide payload work.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from benchmark_discovery_cache import (  # noqa: E402
    PLUGIN_SKILLS,
    SHARED_SKILLS,
    build_fixture,
)


def _instrument(home: Path) -> tuple[dict[str, int], Any]:
    """Install counters around the functions snapshot capture actually calls."""
    from skill_lens.core import discovery as discovery_module
    from skill_lens.core import hasher as hasher_module
    from skill_lens.core import snapshot as snapshot_module

    counts: dict[str, int] = {
        "parse_skill": 0,
        "parse_skill_bounded": 0,
        "parse_skill_unbounded": 0,
        "parse_skill_bytes": 0,
        "hash_path": 0,
        "hash_path_bounded": 0,
        "hash_file": 0,
        "hash_file_bounded": 0,
        "iter_files_discovery": 0,
        "iter_files_snapshot": 0,
        "list_entries": 0,
        "list_recursive_entries": 0,
        "find_walk_boundary": 0,
        "qualification_probe_strict": 0,
        "qualification_probe_capture": 0,
        "stat_size": 0,
        "probe_openable": 0,
        "read_capture_chunks": 0,
        "fresh_bytes_equal": 0,
        "read_input_guarded": 0,
        "measure_capture_payload": 0,
        "build_scan_report": 0,
        "run_doctor": 0,
        "os_walk": 0,
        "open_calls": 0,
        "bytes_read": 0,
    }
    originals: list[tuple[Any, str, Any]] = []

    def wrap(module: Any, name: str, key: str) -> None:
        if not hasattr(module, name):
            return
        original = getattr(module, name)
        originals.append((module, name, original))

        def counted(*args: Any, **kwargs: Any) -> Any:
            counts[key] += 1
            return original(*args, **kwargs)

        setattr(module, name, counted)

    original_parse_skill = discovery_module.parse_skill
    originals.append((discovery_module, "parse_skill", original_parse_skill))

    def counted_parse_skill(*args: Any, **kwargs: Any) -> Any:
        counts["parse_skill"] += 1
        key = (
            "parse_skill_bounded"
            if kwargs.get("max_document_bytes") is not None
            else "parse_skill_unbounded"
        )
        counts[key] += 1
        return original_parse_skill(*args, **kwargs)

    discovery_module.parse_skill = counted_parse_skill
    wrap(discovery_module, "hash_path", "hash_path")
    wrap(discovery_module, "hash_path_bounded", "hash_path_bounded")
    wrap(hasher_module, "hash_file", "hash_file")
    wrap(hasher_module, "_hash_file_bounded", "hash_file_bounded")
    wrap(discovery_module, "_list_entries", "list_entries")
    wrap(discovery_module, "_list_recursive_entries", "list_recursive_entries")
    wrap(discovery_module, "find_walk_boundary", "find_walk_boundary")
    wrap(discovery_module, "_read_qualification_prefix", "qualification_probe_strict")
    wrap(discovery_module, "_qualified_standalone_prefix_capture", "qualification_probe_capture")
    wrap(snapshot_module, "parse_skill_bytes", "parse_skill_bytes")
    wrap(snapshot_module, "_stat_size", "stat_size")
    wrap(snapshot_module, "_probe_openable", "probe_openable")
    wrap(snapshot_module, "_read_capture_chunks", "read_capture_chunks")
    wrap(snapshot_module, "_fresh_bytes_equal", "fresh_bytes_equal")
    wrap(snapshot_module, "_read_input_guarded", "read_input_guarded")
    wrap(snapshot_module, "_measure_capture_payload", "measure_capture_payload")
    wrap(snapshot_module, "build_scan_report", "build_scan_report")
    wrap(snapshot_module, "run_doctor", "run_doctor")
    wrap(hasher_module, "iter_files", "iter_files_discovery")
    wrap(snapshot_module, "iter_files", "iter_files_snapshot")

    # Count the underlying walk and byte I/O once, wherever a helper calls it.
    original_os_walk = os.walk
    originals.append((os, "walk", original_os_walk))

    def counted_walk(*args: Any, **kwargs: Any) -> Any:
        counts["os_walk"] += 1
        return original_os_walk(*args, **kwargs)

    os.walk = counted_walk

    original_open = Path.open
    originals.append((Path, "open", original_open))

    class CountingHandle:
        def __init__(self, handle: Any, path: Path) -> None:
            self._handle = handle
            self._path = path

        def __enter__(self) -> Any:
            self._handle.__enter__()
            return self

        def __exit__(self, *args: Any) -> Any:
            return self._handle.__exit__(*args)

        def read(self, *args: Any) -> bytes:
            chunk: bytes = self._handle.read(*args)
            counts["bytes_read"] += len(chunk)
            return chunk

        def __getattr__(self, name: str) -> Any:
            return getattr(self._handle, name)

    def counted_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        counts["open_calls"] += 1
        return CountingHandle(original_open(self, *args, **kwargs), self)

    Path.open = counted_open  # type: ignore[method-assign]

    def restore() -> None:
        for module, name, original in reversed(originals):
            setattr(module, name, original)

    return counts, restore


def _fixture_payload(home: Path) -> int:
    """Exact raw skill payload in the fixture, counted once per canonical copy."""
    total = 0
    for path in home.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name in (".DS_Store",) or path.name.startswith("._"):
            continue
        if ".git" in path.parts:
            continue
        total += path.stat().st_size
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5, help="timed runs per case")
    parser.add_argument(
        "--refusal-limit",
        type=int,
        default=1024,
        help="snapshot byte limit for the refusal case (must be below fixture payload)",
    )
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.refusal_limit < 1:
        parser.error("--refusal-limit must be positive")

    with tempfile.TemporaryDirectory(prefix="skill-lens-snapshot-bench-") as tmp:
        home = (Path(tmp) / "home").resolve()
        home.mkdir(parents=True)
        os.environ.update(
            {
                "HOME": str(home),
                "USERPROFILE": str(home),
                "HOMEDRIVE": home.drive or "",
                "HOMEPATH": str(home)[len(home.drive) :] if home.drive else str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
            }
        )
        build_fixture(home)

        import skill_lens
        from skill_lens.core import discovery as discovery_module
        from skill_lens.core import paths as paths_module
        from skill_lens.core.snapshot import (
            DEFAULT_MAX_SNAPSHOT_BYTES,
            SnapshotTooLarge,
            capture_session,
        )

        early_refusal_contract = hasattr(discovery_module, "_qualified_standalone_prefix_capture")
        paths_module.set_sandbox(home)

        payload = _fixture_payload(home)
        expected_skills = SHARED_SKILLS + PLUGIN_SKILLS
        if expected_skills != 400:
            raise AssertionError(f"fixture builder changed: expected 400, got {expected_skills}")
        if payload >= 100 * 1024:
            raise AssertionError(f"fixture payload unexpectedly large: {payload} bytes")
        if args.refusal_limit >= payload:
            raise AssertionError(
                f"refusal limit {args.refusal_limit} is not below fixture payload {payload}"
            )

        counts, restore = _instrument(home)
        try:
            # Warm up outside the timed samples.
            warm_snapshot = capture_session(
                generation=1,
                home=home,
                cwd=home,
                max_snapshot_bytes=DEFAULT_MAX_SNAPSHOT_BYTES,
            )
            if len(warm_snapshot.index.entries) != expected_skills:
                raise AssertionError(
                    f"unexpected inventory: {len(warm_snapshot.index.entries)} entries"
                )
            for key in counts:
                counts[key] = 0

            success_elapsed: list[float] = []
            refresh_elapsed: list[float] = []
            exact_elapsed: list[float] = []
            refusal_elapsed: list[float] = []
            success_counts: dict[str, int] | None = None
            refusal_counts: dict[str, int] | None = None
            generation = 1

            for _ in range(args.runs):
                generation += 1
                for key in counts:
                    counts[key] = 0
                start = time.perf_counter()
                snapshot = capture_session(
                    generation=generation,
                    home=home,
                    cwd=home,
                    max_snapshot_bytes=DEFAULT_MAX_SNAPSHOT_BYTES,
                )
                success_elapsed.append(time.perf_counter() - start)
                if len(snapshot.index.entries) != expected_skills:
                    raise AssertionError(f"unexpected inventory: {len(snapshot.index.entries)}")
                if sum(len(cfs) for cfs in snapshot.files.values()) == 0:
                    raise AssertionError("captured snapshot retained no files")
                current = dict(counts)
                if success_counts is None:
                    success_counts = current
                elif current != success_counts:
                    raise AssertionError(f"non-deterministic success counts: {current}")

                generation += 1
                for key in counts:
                    counts[key] = 0
                start = time.perf_counter()
                refreshed = capture_session(
                    generation=generation,
                    home=home,
                    cwd=home,
                    max_snapshot_bytes=DEFAULT_MAX_SNAPSHOT_BYTES,
                )
                refresh_elapsed.append(time.perf_counter() - start)
                if len(refreshed.index.entries) != expected_skills:
                    raise AssertionError("unexpected refresh inventory")
                if dict(counts) != success_counts:
                    raise AssertionError(f"refresh counts drift: {counts}")

                generation += 1
                for key in counts:
                    counts[key] = 0
                start = time.perf_counter()
                exact = capture_session(
                    generation=generation,
                    home=home,
                    cwd=home,
                    max_snapshot_bytes=payload,
                )
                exact_elapsed.append(time.perf_counter() - start)
                if len(exact.index.entries) != expected_skills:
                    raise AssertionError("unexpected exact-limit inventory")
                if dict(counts) != success_counts:
                    raise AssertionError(f"exact-limit counts drift: {counts}")
                if early_refusal_contract and any(
                    (success_counts or {}).get(key, 0)
                    for key in ("parse_skill_unbounded", "hash_path", "hash_file")
                ):
                    raise AssertionError(f"success used unbounded payload work: {success_counts}")

                generation += 1
                for key in counts:
                    counts[key] = 0
                start = time.perf_counter()
                refused = False
                error_total = 0
                try:
                    capture_session(
                        generation=generation,
                        home=home,
                        cwd=home,
                        max_snapshot_bytes=args.refusal_limit,
                    )
                except SnapshotTooLarge as err:
                    refused = True
                    error_total = err.total_bytes
                refusal_elapsed.append(time.perf_counter() - start)
                if not refused or error_total != payload:
                    raise AssertionError(
                        f"refusal expected {payload}, got refused={refused} total={error_total}"
                    )
                if dict(counts) != refusal_counts:
                    if refusal_counts is None:
                        refusal_counts = dict(counts)
                    else:
                        raise AssertionError(f"non-deterministic refusal counts: {counts}")
                zero_work = (
                    "parse_skill",
                    "parse_skill_bytes",
                    "hash_path",
                    "hash_path_bounded",
                    "read_capture_chunks",
                )
                if early_refusal_contract:
                    if any((refusal_counts or {}).get(key, 0) for key in zero_work):
                        raise AssertionError(f"refusal performed payload work: {refusal_counts}")
                    if (refusal_counts or {}).get("bytes_read", 0) != 0:
                        raise AssertionError(f"refusal read payload bytes: {refusal_counts}")

            result = {
                "skill_lens_file": str(Path(skill_lens.__file__).resolve()),
                "python": sys.version.split()[0],
                "fixture": {
                    "unique_skills": expected_skills,
                    "shared_skills": SHARED_SKILLS,
                    "plugin_skills": PLUGIN_SKILLS,
                    "payload_bytes": payload,
                },
                "limits": {
                    "success": DEFAULT_MAX_SNAPSHOT_BYTES,
                    "refusal": args.refusal_limit,
                },
                "early_refusal_contract": early_refusal_contract,
                "runs": args.runs,
                "cases": {
                    "startup": {
                        "elapsed_seconds": success_elapsed,
                        "median_seconds": statistics.median(success_elapsed),
                        "counts_per_run": success_counts,
                    },
                    "refresh": {
                        "elapsed_seconds": refresh_elapsed,
                        "median_seconds": statistics.median(refresh_elapsed),
                        "counts_per_run": success_counts,
                    },
                    "exact_limit": {
                        "elapsed_seconds": exact_elapsed,
                        "median_seconds": statistics.median(exact_elapsed),
                        "counts_per_run": success_counts,
                        "limit_bytes": payload,
                    },
                    "refusal": {
                        "elapsed_seconds": refusal_elapsed,
                        "median_seconds": statistics.median(refusal_elapsed),
                        "counts_per_run": refusal_counts,
                        "refused_total_bytes": payload,
                        "limit_bytes": args.refusal_limit,
                    },
                },
            }
            print(json.dumps(result, indent=2, sort_keys=True))
        finally:
            restore()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
