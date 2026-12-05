# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Compare the two recommendation modes on fixed Git history windows."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Final

from whatelse import __version__
from whatelse.analysis import Settings, replay
from whatelse.replay_comparison import compare_replays
from whatelse.repository import GitError, Repository

LOOKBACK = 150
TRIALS = 60
HISTORY: Final = 1200


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="existing Git checkout")
    parser.add_argument("revision", help="pinned revision to benchmark")
    parser.add_argument(
        "--development", action="store_true", help="use the preceding 60 trials"
    )
    args = parser.parse_args()
    try:
        repo = Repository.discover(args.repo)
        tip = repo.resolve_revision(args.revision)
        history = repo.history(tip, HISTORY)
        shallow = repo.shallow()
    except GitError as exc:
        parser.error(str(exc))
    start = TRIALS if args.development else 0
    original = replay(
        history, Settings(), TRIALS, details=True, lookback=LOOKBACK, skip_trials=start
    )
    if original.trials < TRIALS:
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
    comparison = compare_replays(original, expanded)
    baseline, variant = comparison.baseline, comparison.variant
    results = (
        ("default", baseline.hits, baseline.covered, baseline.suggestions),
        (
            "frequency",
            baseline.frequency_hits,
            baseline.frequency_covered,
            baseline.frequency_suggestions,
        ),
        ("broader", variant.hits, variant.covered, variant.suggestions),
    )

    sample = "development" if args.development else "evaluation"
    print(f"git-whatelse {__version__} benchmark")
    print(
        f"History tip {tip} ({len(history)} historical commits; limit {HISTORY}; "
        f"shallow {'yes' if shallow else 'no'})."
    )
    print(
        f"Sample {sample}: {TRIALS} trials; {LOOKBACK} earlier first-parent commits "
        f"per trial; eligible-trial offset {start}."
    )
    print()
    print("mode       top-3 hits  trials with results  suggestions")
    for name, hits, covered, suggestions in results:
        print(f"{name:10} {hits:>4}/{TRIALS} {covered:>12}/{TRIALS} {suggestions:>14}")


if __name__ == "__main__":
    main()
