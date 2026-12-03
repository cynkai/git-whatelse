# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Compare the two recommendation modes on fixed Git history windows."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from whatelse.analysis import Commit, ReplayTrial, Settings, replay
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


def trial(history: list[Commit], settings: Settings) -> ReplayTrial:
    result = replay(history, settings, 1, details=True)
    if not result.details:
        raise RuntimeError("Expected one eligible trial in the history window")
    return result.details[0]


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
    eligible = [
        i for i, row in enumerate(history[:-LOOKBACK]) if 2 <= len(row.paths) <= 25
    ]
    start = TRIALS if args.development else 0
    selected = eligible[start : start + TRIALS]
    if len(selected) < TRIALS:
        parser.error(
            "Insufficient local Git history for 60 trials with 150 earlier commits each"
        )

    strict = Settings()
    broader = Settings(broader=True)
    results = {"default": Scores(), "frequency": Scores(), "broader": Scores()}
    for i in selected:
        window = history[i : i + 1 + LOOKBACK]
        original = trial(window, strict)
        expanded = trial(window, broader)
        results["default"].record(original.hidden, original.suggestions)
        results["frequency"].record(original.hidden, original.frequency)
        results["broader"].record(expanded.hidden, expanded.suggestions)

    print("mode       top-3 hits  trials with results  suggestions")
    for name, scores in results.items():
        print(
            f"{name:10} {scores.hits:>4}/{TRIALS} {scores.covered:>12}/{TRIALS} {scores.suggestions:>14}"
        )


if __name__ == "__main__":
    main()
