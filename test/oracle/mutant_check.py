"""The oracle run `oracle-mutants.py` makes against each mutant, which pytest collects only when named on its command line."""

import os
from pathlib import Path

import pytest
from hypothesis import Phase, settings

from .test_oracle import SETTINGS, run_machine


def test_mutant_is_caught(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    examples = int(os.environ["ORACLE_MUTANT_EXAMPLES"])
    quick = settings(
        SETTINGS, max_examples=examples, stateful_step_count=15, phases=[Phase.generate]
    )
    run_machine(tmp_path / "example", capfd, quick, fixed_seed=1)
