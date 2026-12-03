"""Run the CLI with Action inputs and append a navigable GitHub job summary."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


def repository_url(server: str, repository: str) -> str:
    """Accept the HTTPS server and owner/repo values supplied by GitHub Actions."""
    parts = urlsplit(server)
    if (
        parts.scheme != "https"
        or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", parts.netloc)
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
        or any(part in (".", "..") for part in repository.split("/"))
    ):
        message = "Expected an HTTPS GitHub server and an owner/repository name."
        raise ValueError(message)
    return f"{parts.scheme}://{parts.netloc}/{repository}"


def main() -> int:
    try:
        base = os.environ.get("WHATELSE_BASE", "")
        if not base:
            message = "Supply the base input outside a pull_request event."
            raise ValueError(message)
        url = repository_url(
            os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"]
        )
        launcher = Path(__file__).resolve().parents[1] / "git-whatelse"
        command = [
            sys.executable,
            "-I",
            "-X",
            "utf8",
            str(launcher),
            "--markdown",
            f"--repository-url={url}",
            f"--base={base}",
        ]
        for flag in ("broader", "follow-renames"):
            value = os.environ.get("WHATELSE_" + flag.upper().replace("-", "_"), "")
            if value not in ("", "true", "false"):
                message = f"The {flag} input must be true or false."
                raise ValueError(message)
            if value == "true":
                command.append(f"--{flag}")
            if value == "false":
                command.append(f"--no-{flag}")
        use_config = os.environ.get("WHATELSE_USE_CONFIG", "")
        if use_config not in ("", "true", "false"):
            message = "The use-config input must be true or false."
            raise ValueError(message)
        if use_config == "false":
            command.append("--no-config")
        for action, clear in (("exclude", "exclusions"), ("include", "inclusions")):
            value = os.environ.get(f"WHATELSE_{action.upper()}_SUGGESTIONS", "")
            if not value:
                continue
            patterns = json.loads(value)
            if not isinstance(patterns, list) or not all(
                isinstance(pattern, str) for pattern in patterns
            ):
                message = (
                    f"The {action}-suggestions input must be a JSON array of strings."
                )
                raise ValueError(message)
            if patterns:
                command.extend(
                    f"--{action}-suggestion={pattern}" for pattern in patterns
                )
            else:
                command.append(f"--clear-{clear}")
        focus = os.environ.get("WHATELSE_FOCUS", "")
        if focus:
            patterns = json.loads(focus)
            if not isinstance(patterns, list) or not all(
                isinstance(pattern, str) for pattern in patterns
            ):
                message = "The focus input must be a JSON array of strings."
                raise ValueError(message)
            command.extend(f"--focus={pattern}" for pattern in patterns)
        for option in (
            "history",
            "top",
            "min-support",
            "min-confidence",
            "min-lift",
            "max-files",
        ):
            value = os.environ.get("WHATELSE_" + option.upper().replace("-", "_"), "")
            if value:
                command.append(f"--{option}={value}")
        result = subprocess.run(
            command, capture_output=True, check=False, encoding="utf-8"
        )
        if result.returncode:
            sys.stderr.write(result.stderr)
            return result.returncode
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open(
            "a", encoding="utf-8"
        ) as file:
            file.write(result.stdout)
    except (OSError, ValueError, KeyError) as error:
        print(f"git whatelse action: {str(error)!a}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
