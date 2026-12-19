"""Reproducible synthetic benchmark for discovery caching (#36).

Builds a throwaway HOME containing 400 unique skills:

* 80 shared skills in the canonical ``.agents/skills`` library, each linked
  from eight agent paths (thirteen reaching agent roots in total);
* 320 distinct plugin skills under ``.codex/.tmp/plugins``.

It then runs unbounded ``discover()`` in a sandboxed temporary home and reports
wall time plus parse, hash, walk and listing call counts. The real user home is
never read.

Run the same script against a base checkout and the branch checkout:

    PYTHONPATH=/path/to/base python scripts/benchmark_discovery_cache.py --runs 5
    PYTHONPATH=/path/to/branch python scripts/benchmark_discovery_cache.py --runs 5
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

SHARED_SKILLS = 80
PLUGIN_SKILLS = 320
PLUGIN_DIRS = 32
SHARED_AGENT_PATHS = (
    ".claude/skills",
    ".codex/skills",
    ".pi/agent/skills",
    ".pi/skills",
    ".qoder/skills",
    ".dsh/skills",
    ".grok/skills",
    ".omp/agent",
)


def _write_skill(directory: Path, name: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    document = (
        "---\n"
        f"name: {name}\n"
        f"description: Synthetic {name} capability.\n"
        "---\n"
        "# Instructions\n\n"
        f"Benchmark body for {name}.\n"
    )
    (directory / "SKILL.md").write_text(document, encoding="utf-8", newline="")


def _link_skill(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(os.path.relpath(target, link.parent), link, target_is_directory=True)


def build_fixture(home: Path) -> None:
    """Materialize the 400-skill symlink farm under ``home``."""
    shared_root = home / ".agents" / "skills"
    shared_names = [f"shared-{index:03d}" for index in range(SHARED_SKILLS)]
    for name in shared_names:
        _write_skill(shared_root / name, name)
    for relative_root in SHARED_AGENT_PATHS:
        agent_root = home / relative_root
        for name in shared_names:
            _link_skill(shared_root / name, agent_root / name)

    per_plugin = PLUGIN_SKILLS // PLUGIN_DIRS
    plugins_root = home / ".codex" / ".tmp" / "plugins"
    for plugin_index in range(PLUGIN_DIRS):
        skills_dir = plugins_root / f"plugin-{plugin_index:03d}" / "skills"
        for offset in range(per_plugin):
            index = plugin_index * per_plugin + offset
            name = f"distinct-{index:03d}"
            _write_skill(skills_dir / name, name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5, help="timed discovery runs")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    with tempfile.TemporaryDirectory(prefix="skill-lens-discovery-bench-") as tmp:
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
        from skill_lens.core import hasher as hasher_module
        from skill_lens.core import paths as paths_module

        paths_module.set_sandbox(home)

        counts = {
            "parse_skill": 0,
            "hash_path": 0,
            "iter_files": 0,
            "list_entries": 0,
            "list_recursive_entries": 0,
            "find_walk_boundary": 0,
        }
        originals: dict[str, Any] = {}

        def wrap(module: Any, name: str, key: str) -> None:
            originals[name] = getattr(module, name)

            def counted(*call_args: Any, **call_kwargs: Any) -> Any:
                counts[key] += 1
                return originals[name](*call_args, **call_kwargs)

            setattr(module, name, counted)

        wrap(discovery_module, "parse_skill", "parse_skill")
        wrap(discovery_module, "hash_path", "hash_path")
        wrap(hasher_module, "iter_files", "iter_files")
        wrap(discovery_module, "_list_entries", "list_entries")
        wrap(discovery_module, "_list_recursive_entries", "list_recursive_entries")
        wrap(discovery_module, "find_walk_boundary", "find_walk_boundary")

        warmup_start = time.perf_counter()
        index = discovery_module.discover(home, home)
        warmup_seconds = time.perf_counter() - warmup_start
        if len(index.entries) != SHARED_SKILLS + PLUGIN_SKILLS:
            raise AssertionError(f"unexpected fixture inventory: {len(index.entries)} entries")

        elapsed: list[float] = []
        run_counts: dict[str, int] | None = None
        for _ in range(args.runs):
            for key in counts:
                counts[key] = 0
            start = time.perf_counter()
            index = discovery_module.discover(home, home)
            elapsed.append(time.perf_counter() - start)
            snapshot = dict(counts)
            if run_counts is None:
                run_counts = snapshot
            elif snapshot != run_counts:
                raise AssertionError(f"non-deterministic counts: {snapshot} != {run_counts}")
            if len(index.entries) != SHARED_SKILLS + PLUGIN_SKILLS:
                raise AssertionError(f"unexpected inventory: {len(index.entries)} entries")

        result = {
            "skill_lens_file": str(Path(skill_lens.__file__).resolve()),
            "python": sys.version.split()[0],
            "fixture": {
                "unique_skills": SHARED_SKILLS + PLUGIN_SKILLS,
                "shared_skills": SHARED_SKILLS,
                "shared_agent_paths": len(SHARED_AGENT_PATHS),
                "plugin_skills": PLUGIN_SKILLS,
            },
            "runs": args.runs,
            "warmup_seconds": warmup_seconds,
            "elapsed_seconds": elapsed,
            "median_seconds": statistics.median(elapsed),
            "mean_seconds": statistics.fmean(elapsed),
            "min_seconds": min(elapsed),
            "counts_per_run": run_counts,
            "entries": len(index.entries),
            "hits": sum(len(entry.hits) for entry in index.entries),
        }
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
