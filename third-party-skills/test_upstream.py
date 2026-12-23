import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import upstream
from skill_files import (
    REGULAR,
    SYMLINK,
    SkillError,
    SkillFile,
    changed_paths,
    digest,
    read_folder,
    write_folder,
)

LOCAL = ("file",)
REPOSITORY = "https://github.com/owner/repo.git"
OLD, MIDDLE, NEW = "1" * 40, "2" * 40, "3" * 40


class TemporaryFolderTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)


class FetchTest(TemporaryFolderTest):
    def setUp(self):
        super().setUp()
        self.repository = self.folder / "upstream"
        skill = self.repository / "skills" / "sample"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("first\n")
        (skill / "run.sh").write_text("echo\n")
        (skill / "run.sh").chmod(0o755)
        os.symlink("/etc/passwd", skill / "link")
        (self.repository / "outside.md").write_text("not part of the skill\n")
        self.git("init", "--quiet", "--initial-branch=main")
        self.first = self.commit()
        (skill / "SKILL.md").write_text("second\n")
        self.second = self.commit()

    def git(self, *arguments):
        environment = os.environ | {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
        result = subprocess.run(
            ["git", "-C", self.repository, *identity, *arguments],
            env=environment, check=True, capture_output=True, text=True,
        )  # fmt: skip
        return result.stdout.strip()

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message=test")
        return self.git("rev-parse", "HEAD")

    def fetch(self, commit, path="skills/sample"):
        return upstream.fetch_skill(self.repository.as_uri(), path, commit, LOCAL)

    def test_reads_only_the_skill_at_the_exact_commit(self):
        files = self.fetch(self.first)
        self.assertEqual(sorted(files), ["SKILL.md", "link", "run.sh"])
        self.assertEqual(files["SKILL.md"].data, b"first\n")
        self.assertEqual(files["link"], SkillFile(SYMLINK, b"/etc/passwd"))
        self.assertEqual(self.fetch(self.second)["SKILL.md"].data, b"second\n")

    def test_written_folder_reads_back_the_same(self):
        files = self.fetch(self.first)
        write_folder(files, self.folder / "copy")
        copy = read_folder(self.folder / "copy")
        self.assertEqual(copy, files)
        self.assertEqual(digest(copy), digest(files))

    def test_changed_copy_is_found(self):
        write_folder(self.fetch(self.first), self.folder / "copy")
        (self.folder / "copy" / "SKILL.md").write_text("edited\n")
        (self.folder / "copy" / "extra.md").write_text("extra\n")
        self.assertEqual(
            changed_paths(self.fetch(self.first), read_folder(self.folder / "copy")),
            {"SKILL.md": "changed", "extra.md": "added"},
        )

    def test_branch_names_and_short_commits_are_refused(self):
        for commit in ("main", self.first[:12], "--upload-pack=x"):
            with self.assertRaises(SkillError):
                self.fetch(commit)

    def test_missing_skill_is_refused(self):
        for path in ("skills/none", "skills"):
            with self.assertRaises(SkillError):
                self.fetch(self.first, path)

    def test_only_https_is_used_by_default(self):
        with self.assertRaises(SkillError):
            upstream.fetch_skill(self.repository.as_uri(), "skills/sample", self.first)

    def test_submodule_is_refused(self):
        self.git("update-index", "--add", "--cacheinfo", f"160000,{OLD},skills/sample/module")
        self.git("commit", "--quiet", "--message=module")
        with self.assertRaisesRegex(SkillError, "unsupported entry"):
            self.fetch(self.git("rev-parse", "HEAD"))


class PathTest(TemporaryFolderTest):
    def test_unsafe_names_are_not_written(self):
        content = SkillFile(REGULAR, b"text")
        for paths in (
            ["../outside"], ["/absolute"], ["a//b"], ["a/.GIT/config"],
            ["name.md", "NAME.md"], ["Folder", "folder/file"], ["\u00e9", "e\u0301"],
        ):  # fmt: skip
            with self.assertRaises(SkillError, msg=str(paths)):
                write_folder({path: content for path in paths}, self.folder / "copy")


class WaitTest(unittest.TestCase):
    now = datetime(2026, 1, 20, tzinfo=timezone.utc)

    def setUp(self):
        branch = mock.patch.object(
            upstream, "read_default_branch", return_value=("refs/heads/main", NEW)
        )
        branch.start()
        self.addCleanup(branch.stop)

    def test_uses_the_last_push_before_the_wait(self):
        pages = {
            1: ([{"timestamp": "2026-01-19T00:00:00Z", "after": NEW}], "page 2"),
            2: (
                [
                    {"timestamp": "2026-01-12T00:00:00Z", "after": MIDDLE},
                    {"timestamp": "2026-01-01T00:00:00Z", "after": OLD},
                ],
                None,
            ),
        }
        for status, accepted in (("ahead", True), ("diverged", False), ("behind", False)):
            read = mock.Mock(side_effect=[pages[1], pages[2], ({"status": status}, None)])
            if accepted:
                self.assertEqual(
                    upstream.read_waited_commit(REPOSITORY, self.now, read), MIDDLE
                )
                continue
            with self.assertRaisesRegex(SkillError, "rewritten"):
                upstream.read_waited_commit(REPOSITORY, self.now, read)

    def test_fails_when_every_push_is_recent(self):
        read = mock.Mock(
            return_value=([{"timestamp": "2026-01-19T00:00:00Z", "after": NEW}], None)
        )
        with self.assertRaises(SkillError):
            upstream.read_waited_commit(REPOSITORY, self.now, read)

    def test_other_hosts_have_no_push_time(self):
        with self.assertRaises(SkillError):
            upstream.read_waited_commit("https://example.com/owner/repo.git", self.now)
        with self.assertRaises(SkillError):
            upstream.has_waited("https://example.com/owner/repo.git", OLD, NEW)

    def test_only_full_commits_are_compared(self):
        for older, newer in (("main", NEW), (OLD, "main"), ("main", "main")):
            with self.assertRaises(SkillError):
                upstream.has_waited(REPOSITORY, older, newer)

    def test_only_ancestors_of_the_waited_commit_have_waited(self):
        for status, expected in (
            ("ahead", True), ("identical", True), ("behind", False), ("diverged", False),
        ):  # fmt: skip
            read = mock.Mock(return_value=({"status": status}, None))
            self.assertEqual(upstream.has_waited(REPOSITORY, OLD, MIDDLE, read), expected)


if __name__ == "__main__":
    unittest.main()
