# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Compare the two recommendation modes on fixed Git history windows."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from whatelse.analysis import Settings, replay
from whatelse.repository import GitError, Repository

LOOKBACK = 150
TRIALS = 60


@dataclass(slots=True)
class Scores:
    hits: int = 0
    covered: int = 0
    suggestions: int = 0

    def record(self, hidden: str, paths: tuple[str, ...]) -> None:
        self.hits += hidden in paths
        self.covered += bool(paths)
        self.suggestions += len(paths)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="existing Git checkout")
    parser.add_argument("revision", help="pinned revision to benchmark")
    parser.add_argument(
        "--development", action="store_true", help="use the preceding 60 trials"
    )
    args = parser.parse_args()
    try:
        history = Repository.discover(args.repo).history(args.revision, 1200)
    except GitError as exc:
        parser.error(str(exc))
    start = TRIALS if args.development else 0
    original = replay(
        history, Settings(), TRIALS, details=True, lookback=LOOKBACK, skip_trials=start
    )
    if original.details is None or original.trials < TRIALS:
        parser.error(
            "Insufficient local Git history for 60 trials with 150 earlier commits each"
        )
    expanded = replay(
        history,
        Settings(broader=True),
        TRIALS,
        details=True,
        lookback=LOOKBACK,
        skip_trials=start,
    )
    if expanded.details is None:
        raise RuntimeError("Expected replay details")
    results = {"default": Scores(), "frequency": Scores(), "broader": Scores()}
    for default_trial, broader_trial in zip(
        original.details, expanded.details, strict=True
    ):
        results["default"].record(default_trial.hidden, default_trial.suggestions)
        results["frequency"].record(default_trial.hidden, default_trial.frequency)
        results["broader"].record(broader_trial.hidden, broader_trial.suggestions)

    print("mode       top-3 hits  trials with results  suggestions")
    for name, scores in results.items():
        print(
            f"{name:10} {scores.hits:>4}/{TRIALS} {scores.covered:>12}/{TRIALS} {scores.suggestions:>14}"
        )


if __name__ == "__main__":
    main()
