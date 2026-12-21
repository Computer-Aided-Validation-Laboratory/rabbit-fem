# ------------------------------------------------------------------------------
# Rabbit: A lightweight MOOSE distribution for thermo-mechanical simulation
#
# Copyright (c) 2026 scepticalrabbit (Lloyd Fletcher)
# Licensed under the GNU Lesser General Public License v2.1
# See LICENSE for details.
#
# Authors: scepticalrabbit (Lloyd Fletcher)
# ------------------------------------------------------------------------------

"""Select, verify, and vendor upstream MOOSE module gold tests.

Scans MOOSE's ``contact``, ``heat_transfer``, ``solid_mechanics``, and
``mfem`` test trees for self-contained ``CSVDiff`` and ``Exodiff`` cases,
selects ~50% per module, runs each candidate through the local ``rabbit``
binary to verify it passes our pure-Python gold diff, and copies the
passing cases into ``test/moose_vendor/`` with a ``manifest.json``
recording the exact MOOSE commit hash.
"""

from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
MOOSE_DIR = REPO_ROOT / "moose"
VENDOR_DIR = REPO_ROOT / "test" / "moose_vendor"

sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "test"))

from test_moose_vendor import (  # noqa: E402
    DEFAULT_ATOL,
    DEFAULT_RTOL,
    compare_csv,
    compare_exodus,
)

MODULE_ROOTS = {
    "contact": MOOSE_DIR / "modules" / "contact" / "test" / "tests",
    "heat_transfer": (
        MOOSE_DIR / "modules" / "heat_transfer" / "test" / "tests"
    ),
    "solid_mechanics": (
        MOOSE_DIR / "modules" / "solid_mechanics" / "test" / "tests"
    ),
    "mfem": MOOSE_DIR / "test" / "tests" / "mfem",
}

SKIP_KEYS = (
    "prereq",
    "heavy",
    "allow_test_objects",
    "required_objects",
    "custom_cmp",
    "exodiff_opts",
    "csvdiff_opts",
    "expect_err",
    "expect_out",
    "restep",
    "min_parallel",
    "max_parallel",
    "mesh_mode",
    "valgrind",
    "skip",
    "deleted",
    "petsc_version",
    "libtorch",
    "nemesis",
    "exodus_version",
)


def _extract_field(block: str, key: str) -> str | None:
    """Extract a single HIT key = value from a test block."""
    pat = rf"(?m)^\s*{re.escape(key)}\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|([^\n#]+))"
    match = re.search(pat, block)
    if not match:
        return None
    val = match.group(1) or match.group(2) or match.group(3) or ""
    return val.strip()


def _parse_spec_file(spec_path: Path, module: str, root: Path) -> list[dict]:
    """Extract simple, self-contained CSVDiff/Exodiff blocks from a spec."""
    text = spec_path.read_text(encoding="utf-8", errors="ignore")
    # Match top-level test blocks inside [Tests] ... []
    blocks = re.findall(
        r"\[([A-Za-z0-9_.-]+)\]\s*\n(.*?)\n\s*\[\]",
        text,
        flags=re.DOTALL,
    )
    results: list[dict] = []
    test_dir = spec_path.parent
    gold_dir = test_dir / "gold"
    if not gold_dir.is_dir():
        return results

    for name, body in blocks:
        if name == "Tests" or "[" in body:
            continue
        diff_type = _extract_field(body, "type")
        if diff_type not in ("CSVDiff", "Exodiff"):
            continue
        if any(re.search(rf"(?m)^\s*{k}\s*=", body) for k in SKIP_KEYS):
            continue
        inp = _extract_field(body, "input")
        if not inp or not (test_dir / inp).is_file():
            continue
        diff_key = "csvdiff" if diff_type == "CSVDiff" else "exodiff"
        raw_gold = _extract_field(body, diff_key)
        if not raw_gold:
            continue
        gold_files = raw_gold.split()
        if not all((gold_dir / gf).is_file() for gf in gold_files):
            continue
        raw_cli = _extract_field(body, "cli_args") or ""
        try:
            cli_args = shlex.split(raw_cli) if raw_cli else []
        except ValueError:
            continue
        # Skip cases with relative parent paths in cli_args
        if any(".." in a for a in cli_args):
            continue
        rel_sub = test_dir.relative_to(root).as_posix()
        rel_dir = f"{module}/{rel_sub}"
        rtol_str = _extract_field(body, "rel_err")
        atol_str = _extract_field(body, "abs_zero")
        rtol = float(rtol_str) if rtol_str else DEFAULT_RTOL
        atol = float(atol_str) if atol_str else DEFAULT_ATOL
        inp_text = (test_dir / inp).read_text(
            encoding="utf-8", errors="ignore"
        ).lower()
        cli_text = " ".join(cli_args).lower()
        mpi_only = module == "mfem" or any(
            tok in inp_text or tok in cli_text
            for tok in (
                "hypre",
                "boomeramg",
                "superlu_dist",
                "mumps",
                "parmetis",
                "ptscotch",
            )
        )
        results.append(
            {
                "id": f"{rel_dir}::{name}",
                "module": module,
                "src_dir": test_dir,
                "rel_dir": rel_dir,
                "input": inp,
                "cli_args": cli_args,
                "diff_type": diff_type,
                "gold_files": gold_files,
                "rtol": max(rtol, DEFAULT_RTOL),
                "atol": max(atol, DEFAULT_ATOL),
                "mpi_only": mpi_only,
            }
        )
    return results


def _verify_candidate(case: dict, rabbit_bin: Path) -> bool:
    """Run one candidate through rabbit and verify gold diff passes."""
    src_dir: Path = case["src_dir"]
    with tempfile.TemporaryDirectory(prefix="rabbit-vendor-") as tmp:
        run_dir = Path(tmp) / "run"
        shutil.copytree(
            src_dir,
            run_dir,
            ignore=shutil.ignore_patterns("gold"),
        )
        cmd = [
            str(rabbit_bin),
            "-i",
            str(run_dir / case["input"]),
            *case["cli_args"],
        ]
        env = dict(os.environ)
        env.setdefault("UCX_TLS", "tcp,self,sm")
        try:
            res = subprocess.run(
                cmd,
                cwd=str(run_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
        except subprocess.TimeoutExpired:
            return False
        if res.returncode != 0:
            return False
        gold_dir = src_dir / "gold"
        try:
            for gf in case["gold_files"]:
                actual = run_dir / gf
                gold = gold_dir / gf
                if not actual.is_file():
                    return False
                if case["diff_type"] == "CSVDiff":
                    compare_csv(
                        actual, gold, rtol=case["rtol"], atol=case["atol"]
                    )
                else:
                    compare_exodus(
                        actual, gold, rtol=case["rtol"], atol=case["atol"]
                    )
        except Exception:
            return False
    return True


def main() -> None:
    """Collect, select 50%, verify, and vendor MOOSE gold tests."""
    rabbit_bin = REPO_ROOT / "src" / "rabbit" / "bin" / "rabbit"
    if not rabbit_bin.is_file():
        raise FileNotFoundError(f"Rabbit binary not found: {rabbit_bin}")

    moose_commit = subprocess.check_output(
        ["git", "-C", str(MOOSE_DIR), "rev-parse", "HEAD"],
        text=True,
    ).strip()

    selected: list[dict] = []
    for module, root in MODULE_ROOTS.items():
        if not root.is_dir():
            continue
        all_cases: list[dict] = []
        for spec in sorted(root.rglob("tests")):
            if spec.is_file():
                all_cases.extend(_parse_spec_file(spec, module, root))
        print(
            f"{module}: {len(all_cases)} eligible, testing all..."
        )
        selected.extend(all_cases)

    passing: list[dict] = []
    max_workers = min(8, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=max_workers) as pool:
        futs = {
            pool.submit(_verify_candidate, c, rabbit_bin): c
            for c in selected
        }
        for fut in as_completed(futs):
            case = futs[fut]
            if fut.result():
                passing.append(case)

    passing.sort(key=lambda c: c["id"])
    print(f"Verified passing: {len(passing)} / {len(selected)}")

    if VENDOR_DIR.exists():
        shutil.rmtree(VENDOR_DIR)
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)

    copied_dirs: set[Path] = set()
    manifest_tests: list[dict] = []
    for case in passing:
        src_dir: Path = case["src_dir"]
        dest_dir = VENDOR_DIR / case["rel_dir"]
        if dest_dir not in copied_dirs:
            dest_dir.mkdir(parents=True, exist_ok=True)
            for item in src_dir.iterdir():
                if item.name == "gold" or item.name == "tests":
                    continue
                if item.is_file():
                    shutil.copy2(item, dest_dir / item.name)
            copied_dirs.add(dest_dir)
        gold_dest = dest_dir / "gold"
        gold_dest.mkdir(exist_ok=True)
        for gf in case["gold_files"]:
            dst_gf = gold_dest / gf
            dst_gf.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_dir / "gold" / gf, dst_gf)
        entry = {k: v for k, v in case.items() if k != "src_dir"}
        manifest_tests.append(entry)

    manifest = {
        "moose_commit": moose_commit,
        "modules": list(MODULE_ROOTS.keys()),
        "count": len(manifest_tests),
        "tests": manifest_tests,
    }
    (VENDOR_DIR / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Wrote {len(manifest_tests)} vendored tests to {VENDOR_DIR}")


if __name__ == "__main__":
    main()
