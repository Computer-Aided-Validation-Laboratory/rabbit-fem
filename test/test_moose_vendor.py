# ------------------------------------------------------------------------------
# Rabbit: A lightweight MOOSE distribution for thermo-mechanical simulation
#
# Copyright (c) 2026 scepticalrabbit (Lloyd Fletcher)
# Licensed under the GNU Lesser General Public License v2.1
# See LICENSE for details.
#
# Authors: scepticalrabbit (Lloyd Fletcher)
# ------------------------------------------------------------------------------

"""Gold regression suite vendored from upstream MOOSE module tests.

Runs vendored ``.i`` inputs from ``test/moose_vendor/`` through ``rabbit``
and compares their CSV or Exodus outputs against the vendored MOOSE gold
files. MFEM cases are skipped automatically on serial builds.
"""

import json
from pathlib import Path
import shutil
import sys

from netCDF4 import Dataset
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mfem import _mfem_backend_available  # noqa: E402
from rabbit.cli import is_mpi_binary  # noqa: E402
from rabbit.sims import run_rabbit  # noqa: E402

VENDOR_DIR = Path(__file__).resolve().parent / "moose_vendor"
MANIFEST_PATH = VENDOR_DIR / "manifest.json"

DEFAULT_RTOL = 1e-4
DEFAULT_ATOL = 1e-6


def _load_manifest_tests() -> list[dict]:
    """Load vendored test entries from manifest.json."""
    if not MANIFEST_PATH.is_file():
        return []
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return data.get("tests", [])


def compare_csv(
    actual_path: Path,
    gold_path: Path,
    rtol: float = DEFAULT_RTOL,
    atol: float = DEFAULT_ATOL,
) -> None:
    """Compare two CSV files (header + numeric rows) within tolerance."""
    act_lines = [
        ln for ln in actual_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    gld_lines = [
        ln for ln in gold_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert act_lines and gld_lines, f"Empty CSV: {actual_path.name}"
    act_hdr = [h.strip() for h in act_lines[0].split(",")]
    gld_hdr = [h.strip() for h in gld_lines[0].split(",")]
    assert act_hdr == gld_hdr, (
        f"[{actual_path.name}] CSV header mismatch: {act_hdr} != {gld_hdr}"
    )
    if len(act_lines) == 1 and len(gld_lines) == 1:
        return
    act_vals = np.loadtxt(actual_path, delimiter=",", skiprows=1)
    gld_vals = np.loadtxt(gold_path, delimiter=",", skiprows=1)
    np.testing.assert_allclose(
        act_vals,
        gld_vals,
        rtol=rtol,
        atol=atol,
        err_msg=f"[{actual_path.name}] CSV values differ from gold",
    )


def compare_exodus(
    actual_path: Path,
    gold_path: Path,
    rtol: float = DEFAULT_RTOL,
    atol: float = DEFAULT_ATOL,
) -> None:
    """Compare numeric field arrays in two Exodus II (.e) files."""
    with Dataset(actual_path, "r") as act, Dataset(gold_path, "r") as gld:
        for var_name, gld_var in gld.variables.items():
            if not np.issubdtype(gld_var.dtype, np.floating):
                continue
            assert var_name in act.variables, (
                f"[{actual_path.name}] Missing Exodus variable {var_name}"
            )
            act_arr = np.asarray(act.variables[var_name][:], dtype=float)
            gld_arr = np.asarray(gld_var[:], dtype=float)
            assert act_arr.shape == gld_arr.shape, (
                f"[{actual_path.name}] Shape mismatch for {var_name}: "
                f"{act_arr.shape} != {gld_arr.shape}"
            )
            np.testing.assert_allclose(
                act_arr,
                gld_arr,
                rtol=rtol,
                atol=atol,
                err_msg=(
                    f"[{actual_path.name}] Exodus variable {var_name} "
                    "differs from gold"
                ),
            )


_VENDOR_TESTS = _load_manifest_tests()


@pytest.mark.parametrize(
    "case",
    _VENDOR_TESTS,
    ids=[c["id"] for c in _VENDOR_TESTS],
)
def test_moose_vendor_gold(case: dict, tmp_path: Path) -> None:
    """Run a vendored MOOSE test case and verify against its gold files."""
    if case.get("module") == "mfem" and not _mfem_backend_available():
        pytest.skip("MFEM backend not compiled into this binary.")
    if case.get("mpi_only") and not is_mpi_binary():
        pytest.skip("Test requires MPI/Hypre/MUMPS (skipped on serial build).")
    if case.get("windows_unsupported") and sys.platform == "win32":
        pytest.skip(
            "Unsupported on Windows (requires SuperLU_DIST/MUMPS)."
        )
    if case.get("windows_skip") and sys.platform == "win32":
        pytest.skip(
            "Known Windows failure (see log/windows_known_test_fails.md)."
        )

    src_dir = VENDOR_DIR / case["rel_dir"]
    run_dir = tmp_path / "run"
    shutil.copytree(
        src_dir,
        run_dir,
        ignore=shutil.ignore_patterns("gold"),
    )
    input_file = run_dir / case["input"]
    extra_args = list(case.get("cli_args", []))
    res = run_rabbit(input_file, extra_args=extra_args, cwd=run_dir)
    assert res.returncode == 0, (
        f"rabbit failed for {case['id']}:\n{res.stderr}"
    )

    gold_dir = src_dir / "gold"
    rtol = float(case.get("rtol", DEFAULT_RTOL))
    atol = float(case.get("atol", DEFAULT_ATOL))
    diff_type = case["diff_type"]
    for rel_gold in case["gold_files"]:
        actual = run_dir / rel_gold
        gold = gold_dir / rel_gold
        assert actual.is_file(), f"Missing output {rel_gold}"
        if diff_type == "CSVDiff":
            compare_csv(actual, gold, rtol=rtol, atol=atol)
        else:
            compare_exodus(actual, gold, rtol=rtol, atol=atol)
