"""Choose the next Proliphix Plus version from commits since main.

HACS shows the GitHub release tag, so a passing development push must
leave manifest.json and the release tag on the same number.

Bump rank, highest wins:

- ``type!:`` or a ``BREAKING CHANGE`` footer raises the major number
- ``feat:`` raises the minor number
- ``fix:`` and any other message raise the patch number

``chore(release):`` commits are the commits this workflow creates, so
they do not cause another release.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = REPO_ROOT / "custom_components" / "proliphix_plus" / "manifest.json"

_VERSION_FIELD = re.compile(r'("version"\s*:\s*")[^"]*"')
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_RELEASE_SUBJECT = re.compile(r"^chore\(release\):")
_CONVENTIONAL = re.compile(
    r"^(?P<type>[a-z0-9]+)(?:\([^)]*\))?(?P<breaking>!)?:[ \t]+\S"
)
_BREAKING_FOOTER = re.compile(r"^BREAKING[ -]CHANGE:", re.MULTILINE)
_RANK = {"patch": 1, "minor": 2, "major": 3}


def read_version(path: Path | None = None) -> str:
    """Return the version string stored in manifest.json."""
    target = MANIFEST if path is None else path
    data = json.loads(target.read_text(encoding="utf-8"))
    version = data.get("version")
    if not isinstance(version, str) or not _SEMVER.fullmatch(version):
        print(
            f"manifest.json version is not major.minor.patch: {version!r}",
            file=sys.stderr,
        )
        sys.exit(1)
    return version


def write_version(version: str, path: Path | None = None) -> None:
    """Replace only the version string so the rest of the manifest stays put."""
    if not _SEMVER.fullmatch(version):
        print(f"Refusing to write invalid version: {version!r}", file=sys.stderr)
        sys.exit(1)
    target = MANIFEST if path is None else path
    text = target.read_text(encoding="utf-8")
    updated, count = _VERSION_FIELD.subn(rf'\g<1>{version}"', text, count=1)
    if count != 1:
        print(f"No version field in {target}", file=sys.stderr)
        sys.exit(1)
    target.write_text(updated, encoding="utf-8")


def commit_bump(message: str) -> str | None:
    """Classify one commit. None means the commit does not count."""
    text = message.strip()
    if not text:
        return None
    subject = text.splitlines()[0].strip()
    if _RELEASE_SUBJECT.match(subject):
        return None
    if _BREAKING_FOOTER.search(text):
        return "major"
    match = _CONVENTIONAL.match(subject)
    if match and match.group("breaking"):
        return "major"
    if match and match.group("type") == "feat":
        return "minor"
    if match and match.group("type") == "fix":
        return "patch"
    # Plain messages and other types still ship a patch so every passing
    # push to development publishes a version.
    return "patch"


def next_version(current: str, messages: list[str]) -> str | None:
    """Return the next version, or None when nothing should be released."""
    if not _SEMVER.fullmatch(current):
        raise ValueError(f"current version is not major.minor.patch: {current!r}")
    level: str | None = None
    for message in messages:
        bump = commit_bump(message)
        if bump is None:
            continue
        if level is None or _RANK[bump] > _RANK[level]:
            level = bump
    if level is None:
        return None
    major, minor, patch = (int(part) for part in current.split("."))
    if level == "major":
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def commits_since_main(repo: Path = REPO_ROOT) -> list[str]:
    """Return full messages for commits on HEAD that are not on origin/main."""
    result = subprocess.run(
        ["git", "log", "--format=%B%x1e", "origin/main..HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or "git log origin/main..HEAD failed"
        print(detail, file=sys.stderr)
        sys.exit(result.returncode)
    return [part.strip() for part in result.stdout.split("\x1e") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    """Print the next version. With --write, store it in the manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Update manifest.json to the next version",
    )
    args = parser.parse_args(argv)
    new = next_version(read_version(), commits_since_main())
    if new is None:
        return 0
    if args.write:
        write_version(new)
    print(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
