"""Build a disposable example history with a repeatable co-change pattern."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .repository import GitError


def demo_environment() -> dict[str, str]:
    """Keep the caller's environment while isolating all Git configuration."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ATTR_NOSYSTEM="1",
        GIT_AUTHOR_NAME="Example Maintainer",
        GIT_AUTHOR_EMAIL="maintainer@example.invalid",
        GIT_COMMITTER_NAME="Example Maintainer",
        GIT_COMMITTER_EMAIL="maintainer@example.invalid",
        GIT_TERMINAL_PROMPT="0",
    )
    return env


def _git(root: Path, env: dict[str, str], *args: str) -> None:
    try:
        result = subprocess.run(
            ["git", "-c", f"core.attributesFile={os.devnull}", *args],
            cwd=root,
            env=env,
            check=False,
            capture_output=True,
        )
    except OSError as exc:
        raise GitError(f"Could not run Git for the demo: {exc}") from exc
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip()
        raise GitError(
            detail or f"Demo git {args[0]} exited with status {result.returncode}"
        )


def _parser(aliases: list[str], description: str) -> str:
    return (
        "def is_enabled(value: str) -> bool:\n"
        f'    """{description}"""\n'
        f"    return value.strip().lower() in {tuple(aliases)!r}\n"
    )


@contextmanager
def demo_repository() -> Iterator[Path]:
    """Yield a working tree with one staged parser edit and its prior history."""
    with TemporaryDirectory(prefix="git-whatelse-") as temporary:
        root = Path(temporary)
        env = demo_environment()
        _git(
            root,
            env,
            "init",
            "--template=",
            "--initial-branch=main",
            "--object-format=sha1",
        )
        source = root / "src" / "parser.py"
        tests = root / "tests" / "test_parser.py"
        readme = root / "README.md"
        source.parent.mkdir()
        tests.parent.mkdir()

        def commit(day: int, message: str) -> None:
            timestamp = f"2025-01-{day:02d}T12:00:00+00:00"
            env.update(GIT_AUTHOR_DATE=timestamp, GIT_COMMITTER_DATE=timestamp)
            _git(root, env, "add", "--force", "--", ".")
            _git(root, env, "commit", "--no-gpg-sign", "--no-verify", "-m", message)

        aliases = ["true"]
        description = "Parse a feature flag."
        source.write_bytes(_parser(aliases, description).encode())
        tests.write_bytes(
            b"from src.parser import is_enabled\n\n\n"
            b'def test_true():\n    assert is_enabled("true")\n'
        )
        readme.write_bytes(b"# Feature flag parser\n")
        commit(1, "Start the feature flag parser")

        # Alternate unrelated documentation with four source-and-test changes.
        for step, (alias, detail) in enumerate(
            (
                ("yes", "Whitespace is trimmed before parsing."),
                ("on", "Flag names are case-insensitive."),
                ("1", "Use numeric flags in environment variables."),
                ("active", "Unknown flags return false."),
            )
        ):
            day = 2 + step * 2
            with readme.open("ab") as document:
                document.write(f"\n{detail}\n".encode())
            commit(day, f"Document flag behavior {step + 1}")
            aliases.append(alias)
            source.write_bytes(_parser(aliases, description).encode())
            with tests.open("ab") as suite:
                example = (
                    f'\n\ndef test_alias_{alias}():\n    assert is_enabled("{alias}")\n'
                )
                suite.write(example.encode())
            commit(day + 1, f"Accept the {alias} flag")

        description = "Return whether a feature flag enables its feature."
        source.write_bytes(_parser(aliases, description).encode())
        commit(10, "Clarify the parser docstring")
        with readme.open("ab") as document:
            document.write(b"\nUse is_enabled() to parse strings from config files.\n")
        commit(11, "Add configuration guidance")

        source.write_bytes(_parser([*aliases, "enabled"], description).encode())
        _git(root, env, "add", "--", "src/parser.py")
        yield root
