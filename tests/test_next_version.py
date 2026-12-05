"""Tests for release version bumps and the HACS changelog."""

from __future__ import annotations

from pathlib import Path

import pytest
from next_version import (
    commit_bump,
    next_version,
    render_release_notes,
    write_release_notes,
    write_version,
)

_REPO = "ParcelSolutions/hacs-proliphix"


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


def test_single_commit_is_the_release_title_and_a_note() -> None:
    """HACS prints the title after the tag, so the subject has to name the change."""
    title, body = render_release_notes(
        [
            "chore(release): 1.1.8",
            "Add temperature unit configuration for the Proliphix thermostat",
        ],
        previous="1.1.7",
        new="1.1.8",
        repository=_REPO,
    )
    assert title == "Add temperature unit configuration for the Proliphix thermostat"
    assert body == (
        "**Full Changelog**: "
        "https://github.com/ParcelSolutions/hacs-proliphix/compare/v1.1.7...v1.1.8\n"
    )


def test_mixed_commits_are_grouped_with_the_feature_as_the_title() -> None:
    """Features lead the header and the sections, ahead of newer fixes."""
    title, body = render_release_notes(
        [
            "chore: update deps",
            "fix(climate): poll timeout",
            "feat: weekly schedule enforcement",
        ],
        previous="1.1.6",
        new="1.1.7",
        repository=f"https://github.com/{_REPO}.git",
    )
    assert title == "Weekly schedule enforcement"
    assert body == (
        "### Features\n"
        "\n"
        "- Weekly schedule enforcement\n"
        "\n"
        "### Fixes\n"
        "\n"
        "- Climate: Poll timeout\n"
        "\n"
        "**Full Changelog**: "
        "https://github.com/ParcelSolutions/hacs-proliphix/compare/v1.1.6...v1.1.7\n"
    )


def test_maintenance_is_omitted_when_the_release_has_a_user_facing_change() -> None:
    """CI and test commits should not crowd the Home Assistant changelog."""
    title, body = render_release_notes(
        ["chore: update deps", "ci: bump actions", "fix: poll timeout"],
        previous="1.1.5",
        new="1.1.6",
        repository=_REPO,
    )
    assert title == "Poll timeout"
    assert "Update deps" not in body
    assert "Bump actions" not in body
    assert "compare/v1.1.5...v1.1.6" in body


def test_maintenance_only_release_keeps_those_commits() -> None:
    """A release that is only chores still says what changed."""
    title, body = render_release_notes(
        ["chore: update deps", "ci: bump actions"],
        previous="1.1.5",
        new="1.1.6",
        repository=_REPO,
    )
    assert title == "Update deps"
    assert "- Update deps\n- Bump actions\n" in body


def test_several_fixes_keep_git_order_without_a_heading() -> None:
    """One group is a plain list, newest commit first."""
    title, body = render_release_notes(
        ["fix: newer timeout", "fix: older timeout"],
        previous="1.1.5",
        new="1.1.6",
        repository=_REPO,
    )
    assert title == "Newer timeout"
    assert body.startswith("- Newer timeout\n- Older timeout\n")


def test_breaking_change_leads_the_title() -> None:
    """A breaking commit is the header even when a feature is also in the range."""
    title, body = render_release_notes(
        [
            "feat: presets\n\nBREAKING CHANGE: epoch is local time",
            "fix: poll timeout",
        ],
        previous="1.1.5",
        new="2.0.0",
        repository=_REPO,
    )
    assert title == "Breaking: Presets"
    assert body.index("### Breaking changes") < body.index("### Fixes")
    assert "- Presets" in body
    assert "- Poll timeout" in body


def test_long_subject_is_shortened_in_the_title_and_kept_in_the_body() -> None:
    """The HACS header is one line. The body keeps the full subject."""
    subject = (
        "Add reconfiguration support for the thermostat connection so the "
        "address and credentials can change without replacing the device entry"
    )
    title, body = render_release_notes(
        [subject],
        previous="1.1.4",
        new="1.1.5",
        repository=_REPO,
    )
    assert title.endswith("...")
    assert len(title) <= 90
    assert f"- {subject}" in body


def test_missing_repository_omits_the_compare_link() -> None:
    """Notes still list the change when the compare URL cannot be built."""
    title, body = render_release_notes(
        ["fix: poll timeout"],
        previous="1.1.5",
        new="1.1.6",
        repository="",
    )
    assert title == "Poll timeout"
    assert body == ""


def test_write_release_notes_files(tmp_path: Path) -> None:
    """The workflow reads a one-line title and the markdown body from disk."""
    directory = tmp_path / "notes"
    write_release_notes(directory, "Temperature units", "- Add units\n")
    assert (directory / "title.txt").read_text(encoding="utf-8") == (
        "Temperature units\n"
    )
    assert (directory / "notes.md").read_text(encoding="utf-8") == "- Add units\n"


def test_write_release_notes_rejects_a_multiline_title(tmp_path: Path) -> None:
    """A newline in the title would break the release header."""
    with pytest.raises(ValueError):
        write_release_notes(tmp_path, "one\ntwo", "")
