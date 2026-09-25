"""Shared Infomap trial-running logic, used by both the desktop and web UIs."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Callable

import infomap


@dataclass
class TrialResults:
    codelengths: list[float] = field(default_factory=list)
    runtimes: list[float] = field(default_factory=list)
    num_modules: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "codelengths": self.codelengths,
            "runtimes": self.runtimes,
            "num_modules": self.num_modules,
        }


def run_trials(
    path: str,
    num_trials: int,
    on_trial_done: Callable[[int, int], None] = lambda done, total: None,
) -> TrialResults:
    """Run Infomap `num_trials` times on `path`, each with a fresh seed."""
    results = TrialResults()
    for trial in range(num_trials):
        seed = random.randint(1, 2**31 - 1)
        im = infomap.Infomap(f"--silent --seed {seed}")
        start = time.perf_counter()
        im.read_file(path)
        im.run()
        elapsed = time.perf_counter() - start

        results.codelengths.append(im.codelength)
        results.runtimes.append(elapsed)
        results.num_modules.append(im.num_top_modules)
        on_trial_done(trial + 1, num_trials)
    return results
