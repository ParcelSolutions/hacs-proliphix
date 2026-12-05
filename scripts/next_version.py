"""Choose the next Proliphix Plus version from commits since main.

HACS shows the GitHub release tag, so a passing development push must
leave manifest.json and the release tag on the same number. HACS prints
each release as ``vX.Y.Z - <title>`` and then the release body, so the
title and the body are built from the same commit subjects.

Bump rank, highest wins:

- ``type!:`` or a ``BREAKING CHANGE`` footer raises the major number
- ``feat:`` raises the minor number
- ``fix:`` and any other message raise the patch number

``chore(release):`` commits are the commits this workflow creates, so
they do not cause another release and they are left out of the notes.
"""

from __future__ import annotations

import argparse
import json
import os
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
    r"^(?P<type>[a-z0-9]+)"
    r"(?:\((?P<scope>[^)]*)\))?"
    r"(?P<breaking>!)?"
    r":[ \t]+"
    r"(?P<description>\S.*?)\s*$"
)
_BREAKING_FOOTER = re.compile(r"^BREAKING[ -]CHANGE:", re.MULTILINE)
_RANK = {"patch": 1, "minor": 2, "major": 3}
# HACS release header is one line, so a long subject is shortened there
# and kept in full in the body.
_TITLE_LIMIT = 90
_REPOSITORY = re.compile(r"^[\w.-]+/[\w.-]+$")
# Group order is the order a Home Assistant user should read, not git order.
_GROUP_ORDER = ("breaking", "feat", "fix", "change", "docs", "maint")
_GROUP_TITLE = {
    "breaking": "Breaking changes",
    "feat": "Features",
    "fix": "Fixes",
    "change": "Changes",
    "docs": "Documentation",
    "maint": "Maintenance",
}
_TYPE_GROUP = {
    "feat": "feat",
    "fix": "fix",
    "docs": "docs",
    "perf": "change",
    "refactor": "change",
    "revert": "change",
    "chore": "maint",
    "ci": "maint",
    "test": "maint",
    "style": "maint",
    "build": "maint",
}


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


def _capitalize_first(text: str) -> str:
    """Capitalize the first character and leave the rest of the wording."""
    stripped = text.strip()
    if not stripped:
        return ""
    return stripped[0].upper() + stripped[1:]


def _summary_line(description: str, scope: str | None) -> str:
    """Turn a conventional commit description into one changelog line."""
    summary = _capitalize_first(description)
    label = (scope or "").strip()
    if not label:
        return summary
    return f"{_capitalize_first(label)}: {summary}"


def _changelog_entry(message: str) -> tuple[str, str] | None:
    """Return (group, line) for one commit, or None when it is not a change."""
    text = message.strip()
    if not text:
        return None
    subject = text.splitlines()[0].strip()
    if _RELEASE_SUBJECT.match(subject):
        return None
    breaking = _BREAKING_FOOTER.search(text) is not None
    match = _CONVENTIONAL.match(subject)
    if match is None:
        line = _capitalize_first(subject)
        if not line:
            return None
        return ("breaking" if breaking else "change", line)
    group = _TYPE_GROUP.get(match.group("type"), "change")
    if breaking or match.group("breaking"):
        group = "breaking"
    line = _summary_line(match.group("description"), match.group("scope"))
    if not line:
        return None
    return (group, line)


def changelog_entries(messages: list[str]) -> list[tuple[str, str]]:
    """Return changelog lines in git order, newest commit first within a group.

    Maintenance commits stay in the list when they are the whole release.
    They drop out when the release also has a change a Home Assistant user
    would notice, so the notes are not a list of CI and test chores.
    """
    entries: list[tuple[str, str]] = []
    for message in messages:
        entry = _changelog_entry(message)
        if entry is not None:
            entries.append(entry)
    if any(group != "maint" for group, _line in entries):
        return [entry for entry in entries if entry[0] != "maint"]
    return entries


def _fit_title(summary: str) -> str:
    """Shorten a subject so the HACS ``vX.Y.Z - title`` header stays one line."""
    text = " ".join(summary.split())
    if len(text) <= _TITLE_LIMIT:
        return text
    shortened = text[: _TITLE_LIMIT - 3].rsplit(" ", 1)[0].rstrip(".,;:")
    if len(shortened) < 20:
        shortened = text[: _TITLE_LIMIT - 3].rstrip()
    return shortened + "..."


def _lead(entries: list[tuple[str, str]]) -> tuple[str, str]:
    """Pick the newest commit in the highest changelog group."""
    rank = {name: index for index, name in enumerate(_GROUP_ORDER)}
    return min(entries, key=lambda item: rank[item[0]])


def _sections(entries: list[tuple[str, str]]) -> str:
    """Render bullets. Headings appear only when more than one group is present."""
    grouped: dict[str, list[str]] = {name: [] for name in _GROUP_ORDER}
    for group, line in entries:
        grouped[group].append(line)
    present = [name for name in _GROUP_ORDER if grouped[name]]
    use_headings = len(present) > 1
    blocks: list[str] = []
    for name in present:
        bullets = "\n".join(f"- {line}" for line in grouped[name])
        if use_headings:
            blocks.append(f"### {_GROUP_TITLE[name]}\n\n{bullets}")
        else:
            blocks.append(bullets)
    return "\n\n".join(blocks)


def repository_slug(repository: str) -> str | None:
    """Return ``owner/name`` when the text is a GitHub repository, else None."""
    text = repository.strip().strip("/")
    for prefix in ("https://github.com/", "http://github.com/", "git@github.com:"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.removesuffix(".git")
    text = text.strip("/")
    if _REPOSITORY.fullmatch(text):
        return text
    return None


def compare_url(repository: str, previous: str, new: str) -> str | None:
    """Return the GitHub compare link HACS already shows under each release."""
    slug = repository_slug(repository)
    if slug is None:
        return None
    if not _SEMVER.fullmatch(previous) or not _SEMVER.fullmatch(new):
        return None
    return f"https://github.com/{slug}/compare/v{previous}...v{new}"


def render_release_notes(
    messages: list[str],
    *,
    previous: str,
    new: str,
    repository: str,
) -> tuple[str, str]:
    """Return the GitHub release title and markdown body.

    HACS shows ``vX.Y.Z - <title>`` and then this body. The title is the
    lead change. One change that already fits in the title is not listed
    again. Several changes, a shortened title, or a breaking prefix are
    listed in the body, above the compare link.
    """
    if not _SEMVER.fullmatch(new):
        raise ValueError(f"new version is not major.minor.patch: {new!r}")
    entries = changelog_entries(messages)
    parts: list[str] = []
    if entries:
        group, summary = _lead(entries)
        title = _fit_title(f"Breaking: {summary}" if group == "breaking" else summary)
        # The HACS header already shows a single short title. Repeat it in
        # the body only when the header is not the full change list.
        if not (len(entries) == 1 and title == summary):
            parts.append(_sections(entries))
    else:
        title = new
    link = compare_url(repository, previous, new)
    if link is not None:
        parts.append(f"**Full Changelog**: {link}")
    body = "\n\n".join(parts)
    if body:
        body += "\n"
    return title, body


def write_release_notes(directory: Path, title: str, body: str) -> None:
    """Write ``title.txt`` and ``notes.md`` for ``gh release create``."""
    if not title or "\n" in title or "\r" in title:
        raise ValueError(f"release title must be one non-empty line: {title!r}")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "title.txt").write_text(title + "\n", encoding="utf-8")
    text = body if body.endswith("\n") else body + "\n"
    (directory / "notes.md").write_text(text, encoding="utf-8")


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
    """Print the next version. With --write, store it in the manifest.

    ``--changelog-dir`` writes the GitHub release title and notes from the
    commits that produced that version. Call it before ``--write`` when the
    two run as separate processes, so the manifest still holds the previous
    version and the compare link names the right tags.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Update manifest.json to the next version",
    )
    parser.add_argument(
        "--changelog-dir",
        type=Path,
        help="Write title.txt and notes.md for the GitHub release",
    )
    parser.add_argument(
        "--repository",
        default="",
        help="GitHub owner/name for the compare link. Defaults to GITHUB_REPOSITORY.",
    )
    args = parser.parse_args(argv)
    current = read_version()
    messages = commits_since_main()
    new = next_version(current, messages)
    if new is None:
        if args.changelog_dir is not None:
            print("No releasable commits.", file=sys.stderr)
            return 1
        return 0
    if args.changelog_dir is not None:
        repository = args.repository or os.environ.get("GITHUB_REPOSITORY", "")
        if repository_slug(repository) is None:
            print(
                "No owner/name repository; release notes omit the compare link.",
                file=sys.stderr,
            )
        title, body = render_release_notes(
            messages,
            previous=current,
            new=new,
            repository=repository,
        )
        write_release_notes(args.changelog_dir, title, body)
    if args.write:
        write_version(new)
    print(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
