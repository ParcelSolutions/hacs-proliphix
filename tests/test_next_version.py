"""Tests for release version bumps."""

from __future__ import annotations

from pathlib import Path

from next_version import commit_bump, next_version, write_version


def test_breaking_subject_raises_major() -> None:
    """A breaking marker on the subject starts the next major version."""
    assert commit_bump("feat!: remove the old setpoint API") == "major"
    assert next_version("1.1.5", ["feat!: remove the old setpoint API"]) == "2.0.0"


def test_breaking_footer_raises_major() -> None:
    """A BREAKING CHANGE footer outranks a fix subject."""
    message = "fix: clock epoch\n\nBREAKING CHANGE: epoch is local time"
    assert commit_bump(message) == "major"
    assert next_version("1.1.5", [message, "feat: presets"]) == "2.0.0"


def test_feat_raises_minor() -> None:
    """feat commits start the next minor version and reset the patch."""
    assert commit_bump("feat: schedule presets") == "minor"
    assert commit_bump("feat(climate): schedule presets") == "minor"
    assert next_version("1.1.6", ["feat: schedule presets", "fix: poll"]) == "1.2.0"


def test_fix_raises_patch() -> None:
    """fix commits raise only the patch number."""
    assert commit_bump("fix: poll timeout") == "patch"
    assert next_version("1.1.5", ["fix: poll timeout"]) == "1.1.6"


def test_plain_message_raises_patch() -> None:
    """Messages that are not conventional commits still release a patch."""
    message = "Add reconfiguration support for the thermostat connection."
    assert commit_bump(message) == "patch"
    assert next_version("1.1.5", [message]) == "1.1.6"


def test_other_types_raise_patch() -> None:
    """chore and refactor commits ship a patch when they are the only change."""
    assert commit_bump("chore: update deps") == "patch"
    assert commit_bump("refactor: split schedule helpers") == "patch"


def test_release_commits_are_ignored() -> None:
    """The workflow's own release commit must not publish another version."""
    assert commit_bump("chore(release): 1.1.6") is None
    assert next_version("1.1.5", ["chore(release): 1.1.6"]) is None
    assert (
        next_version("1.1.5", ["chore(release): 1.1.5", "fix: poll timeout"]) == "1.1.6"
    )


def test_no_commits_does_not_release() -> None:
    """An empty range means development is not ahead of main."""
    assert commit_bump("") is None
    assert commit_bump("   ") is None
    assert next_version("1.1.5", []) is None


def test_write_version_replaces_only_the_version_string(tmp_path: Path) -> None:
    """Writing the version keeps the surrounding manifest text."""
    path = tmp_path / "manifest.json"
    path.write_text(
        '{\n  "domain": "proliphix_plus",\n  "version": "1.1.5"\n}\n',
        encoding="utf-8",
    )
    write_version("1.2.0", path)
    text = path.read_text(encoding="utf-8")
    assert text == '{\n  "domain": "proliphix_plus",\n  "version": "1.2.0"\n}\n'
