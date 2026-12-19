#!/usr/bin/env python3
"""Reproducible synthetic benchmark for the resolution index (#38).

Builds a throwaway home with 400 unique skills: 80 shared across eight agents
and 320 Codex plugin skills, never touching the real user's skills. Discovery
and snapshot capture happen before timing; search timing includes the ordered
candidate-lookup construction added by #38.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import shutil
import statistics
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from skill_lens.core import paths
from skill_lens.core.discovery import canonical_key, discover
from skill_lens.core.search import build_search_report
from skill_lens.core.snapshot import capture_session, snapshot_why
from skill_lens.models import dumps
from skill_lens.registry.loader import load_registry

SHARED_COUNT = 80
PLUGIN_COUNT = 320
QUERY = "skill"
CLAUDE_WHY_CALLS = 80
SHARED_LINK_ROOTS = (
    ".claude/skills",
    ".qoder/skills",
    ".grok/skills",
    ".pi/agent/skills",
)

T = TypeVar("T")


def _write_skill(directory: Path, name: str, description: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    document = f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n"
    (directory / "SKILL.md").write_text(document, encoding="utf-8", newline="")


def build_fixture(home: Path) -> None:
    """Materialise the identical 400-skill benchmark fixture."""
    for index in range(SHARED_COUNT):
        name = f"shared-skill-{index:03d}"
        target = home / ".agents" / "skills" / name
        _write_skill(target, name, f"Shared benchmark skill {index:03d}.")
        for root in SHARED_LINK_ROOTS:
            link = home / root / name
            link.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, link, target_is_directory=True)
    for index in range(PLUGIN_COUNT):
        name = f"plugin-skill-{index:03d}"
        directory = home / ".codex" / ".tmp" / "plugins" / "bench" / "skills" / name
        _write_skill(directory, name, f"Plugin benchmark skill {index:03d}.")


def _prepare_fixture_home(
    root_arg: str | None,
) -> tuple[Path, Path, tempfile.TemporaryDirectory[str] | None]:
    """Create ``root/home`` atomically and exclusively; never reuse or delete one."""
    if root_arg is None:
        temporary = tempfile.TemporaryDirectory(prefix="skill-lens-38-bench-")
        root = Path(temporary.name).resolve()
        home_path = root / "home"
        os.mkdir(home_path)
    else:
        given_root = Path(root_arg).expanduser()
        if given_root.is_symlink():
            raise SystemExit(f"refusing symlink benchmark root: {given_root}")
        if given_root.exists():
            if not given_root.is_dir():
                raise SystemExit(f"benchmark root is not a directory: {given_root}")
        else:
            try:
                given_root.mkdir(parents=True)
            except FileExistsError as err:
                if given_root.is_symlink() or not given_root.is_dir():
                    raise SystemExit(
                        f"benchmark root is not a safe directory: {given_root}"
                    ) from err
        root = given_root.resolve()
        if root == Path.home().resolve() or root == Path("/"):
            raise SystemExit("refusing to use the real home or filesystem root as benchmark root")
        home_path = root / "home"
        try:
            os.mkdir(home_path)
        except FileExistsError:
            raise SystemExit(
                f"refusing to reuse existing or symlink benchmark fixture path: {home_path}"
            ) from None
        temporary = None
    home = home_path.resolve()
    paths.set_sandbox(home)
    os.environ["HOME"] = str(home)
    os.environ.pop("XDG_CONFIG_HOME", None)
    return root, home, temporary


def _time_ms(call: Callable[[], T], *, warmup: int, runs: int) -> tuple[list[float], T]:
    result: T | None = None
    for _ in range(max(warmup, 0)):
        result = call()
    durations: list[float] = []
    for _ in range(runs):
        gc.collect()
        started = time.perf_counter()
        result = call()
        durations.append((time.perf_counter() - started) * 1000.0)
    assert result is not None
    return durations, result


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run_benchmark(root_arg: str | None, *, warmup: int, runs: int) -> dict[str, Any]:
    root, home, temporary = _prepare_fixture_home(root_arg)
    try:
        build_fixture(home)
        registry = load_registry()
        discovery = discover(home, home, registry)
        if len(discovery.entries) != SHARED_COUNT + PLUGIN_COUNT:
            raise SystemExit(f"unexpected fixture entries: {len(discovery.entries)}")
        shared_entries = [
            entry for entry in discovery.entries if entry.name.startswith("shared-skill-")
        ]
        if len(shared_entries) != SHARED_COUNT:
            raise SystemExit(f"unexpected shared entries: {len(shared_entries)}")
        if any(len({hit.agent_id for hit in entry.hits}) != 8 for entry in shared_entries):
            raise SystemExit("shared fixture entries must reach eight agents")
        snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
        shared_keys = sorted(
            canonical_key(entry)
            for entry in snapshot.index.entries
            if entry.name.startswith("shared-skill-")
        )
        if len(shared_keys) != SHARED_COUNT:
            raise SystemExit(f"unexpected snapshot shared keys: {len(shared_keys)}")

        def search_once() -> Any:
            return build_search_report(
                QUERY,
                home,
                home,
                index=discovery,
                registry=registry,
            )

        search_ms, search_report = _time_ms(search_once, warmup=warmup, runs=runs)
        if search_report.total != SHARED_COUNT + PLUGIN_COUNT:
            raise SystemExit(f"expected all 400 skills to match, got {search_report.total}")
        search_json = dumps(search_report.to_dict())

        def why_once() -> list[Any]:
            return [snapshot_why(snapshot, key, "claude") for key in shared_keys]

        why_ms, why_reports = _time_ms(why_once, warmup=warmup, runs=runs)
        if len(why_reports) != CLAUDE_WHY_CALLS:
            raise SystemExit(f"unexpected Claude why reports: {len(why_reports)}")
        why_json = dumps([report.to_dict() for report in why_reports])

        result: dict[str, Any] = {
            "fixture": {
                "root": str(root),
                "home": str(home),
                "skills": SHARED_COUNT + PLUGIN_COUNT,
                "shared": SHARED_COUNT,
                "plugin": PLUGIN_COUNT,
                "shared_agents": 8,
                "query": QUERY,
                "runs": runs,
                "warmup": warmup,
            },
            "search": {
                "runs_ms": search_ms,
                "min_ms": min(search_ms),
                "median_ms": statistics.median(search_ms),
                "total": search_report.total,
                "counts": search_report.counts(),
                "sha256": _digest(search_json),
                "bytes": len(search_json.encode("utf-8")),
                "_json": search_json,
            },
            "snapshot_why_claude": {
                "calls": CLAUDE_WHY_CALLS,
                "runs_ms": why_ms,
                "min_ms": min(why_ms),
                "median_ms": statistics.median(why_ms),
                "sha256": _digest(why_json),
                "bytes": len(why_json.encode("utf-8")),
                "_json": why_json,
            },
        }
        return result
    finally:
        paths.set_sandbox(None)
        if temporary is not None:
            temporary.cleanup()
        else:
            shutil.rmtree(home)


def _public(result: dict[str, Any]) -> dict[str, Any]:
    cleaned = json.loads(json.dumps(result))
    cleaned["search"].pop("_json", None)
    cleaned["snapshot_why_claude"].pop("_json", None)
    return cleaned


def _compare(baseline_path: str, result: dict[str, Any]) -> dict[str, Any]:
    baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    checks = {
        "search_sha256": baseline["search"]["sha256"] == result["search"]["sha256"],
        "search_total": baseline["search"]["total"] == result["search"]["total"],
        "search_counts": baseline["search"]["counts"] == result["search"]["counts"],
        "why_sha256": (
            baseline["snapshot_why_claude"]["sha256"] == result["snapshot_why_claude"]["sha256"]
        ),
        "why_calls": (
            baseline["snapshot_why_claude"]["calls"] == result["snapshot_why_claude"]["calls"]
        ),
    }
    return {
        "baseline": str(Path(baseline_path).resolve()),
        "checks": checks,
        "match": all(checks.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", help="Same temporary root for base/final runs (output byte parity)"
    )
    parser.add_argument("--warmup", type=int, default=1, help="Untimed warm-up calls (default 1)")
    parser.add_argument("--runs", type=int, default=3, help="Timed runs (default 3)")
    parser.add_argument("--dump-dir", help="Write search.json and why.json for byte comparison")
    parser.add_argument("--out", help="Write the JSON result (without embedded output bytes)")
    parser.add_argument("--compare", help="Compare output hashes against a prior result JSON")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    result = run_benchmark(args.root, warmup=args.warmup, runs=args.runs)
    if args.dump_dir:
        dump_dir = Path(args.dump_dir)
        dump_dir.mkdir(parents=True, exist_ok=True)
        (dump_dir / "search.json").write_text(result["search"]["_json"], encoding="utf-8")
        (dump_dir / "why.json").write_text(result["snapshot_why_claude"]["_json"], encoding="utf-8")
    public = _public(result)
    if args.compare:
        public["parity"] = _compare(args.compare, result)
    if args.out:
        Path(args.out).write_text(
            json.dumps(public, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(json.dumps(public, indent=2, sort_keys=True))
    if args.compare and not public["parity"]["match"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
