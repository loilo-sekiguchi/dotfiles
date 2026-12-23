import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import propose
from skill_files import REGULAR, SkillError, SkillFile, digest, read_folder, write_folder

COMMIT = "a" * 40
SOURCE = {"repository": "https://github.com/owner/repo.git", "path": "skills/sample"}
NEW = {"SKILL.md": SkillFile(REGULAR, b"new\n")}


class ProposeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        for patch in (
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull}),
            mock.patch.object(propose, "REPOSITORY", self.folder / "running"),
            mock.patch.object(propose, "find_owner", return_value=("owner", "dotfiles")),
        ):
            patch.start()
            self.addCleanup(patch.stop)

        self.running = self.folder / "running"
        self.skill = self.running / "dot_agents" / "skills" / "sample"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("old\n")
        (self.skill / "removed.md").write_text("old\n")
        (self.running / "third-party-skills").mkdir()
        sources = {"sample": SOURCE | {"commit": "b" * 40}}
        (self.running / "third-party-skills" / "sources.json").write_text(json.dumps(sources))
        self.git(self.running, "init", "--quiet", "--initial-branch=main")
        self.git(self.running, "config", "user.name", "Test")
        self.git(self.running, "config", "user.email", "test@example.com")
        self.git(self.running, "add", "--all")
        self.git(self.running, "commit", "--quiet", "--message=test")
        self.git(self.folder, "clone", "--quiet", "--bare", "running", "remote")
        self.git(self.running, "remote", "add", "origin", str(self.folder / "remote"))

    def git(self, directory, *arguments):
        result = subprocess.run(
            ["git", "-C", directory, *arguments], check=True, capture_output=True, text=True
        )
        return result.stdout

    def work(self, level="read", status="no_problem"):
        work = self.folder / "work"
        write_folder(NEW, work / "new")
        report = SOURCE | {
            "skill": "sample",
            "commit": COMMIT,
            "fresh": False,
            "current_digest": digest(read_folder(self.skill)),
            "new_digest": digest(NEW),
            "changes": {"changed": 1, "removed": 1},
            "findings": [
                {"level": level, "category": "script", "file": "SKILL.md", "line": 0, "note": ""}
            ],
        }
        review = {
            "status": status, "reason": "", "model": "", "findings": [],
            "new_digest": digest(NEW),
        }  # fmt: skip
        (work / "report.json").write_text(json.dumps(report))
        (work / "review.json").write_text(json.dumps(review))
        return work

    def propose(self, work, reason=""):
        return propose.propose([work], "origin/main", "", reason, "")

    def test_pushes_a_branch_and_leaves_the_running_checkout_alone(self):
        before = self.git(self.running, "rev-parse", "HEAD")
        command = self.propose(self.work())
        branch = "chore/skills-sample-aaaaaaa"
        self.assertIn(f"--base main --head owner:{branch} --web", command)

        changed = self.git(self.folder / "remote", "diff", "--name-status", "main", branch)
        self.assertEqual(
            changed.splitlines(),
            [
                "M\tdot_agents/skills/sample/SKILL.md",
                "D\tdot_agents/skills/sample/removed.md",
                "M\tthird-party-skills/sources.json",
            ],
        )
        author = self.git(self.folder / "remote", "log", "-1", "--format=%an <%ae>", branch)
        self.assertEqual(author.strip(), "Test <test@example.com>")
        sources = self.git(
            self.folder / "remote", "show", f"{branch}:third-party-skills/sources.json"
        )
        self.assertEqual(json.loads(sources), {"sample": SOURCE | {"commit": COMMIT}})

        self.assertEqual((self.skill / "SKILL.md").read_text(), "old\n")
        self.assertEqual(self.git(self.running, "status", "--porcelain"), "")
        self.assertEqual(self.git(self.running, "rev-parse", "HEAD"), before)
        self.assertNotIn(branch, self.git(self.running, "branch", "--all"))

    def test_stopped_or_unreviewed_skill_needs_a_reason(self):
        for level, status in (("block", "no_problem"), ("read", "problem"), ("read", "unreviewed")):
            with self.subTest(level=level, status=status):
                work = self.work(level, status).rename(self.folder / f"{level}-{status}")
                with self.assertRaisesRegex(SkillError, "REASON"):
                    self.propose(work)

    def test_reason_is_written_in_the_pull_request(self):
        work = self.work("block")
        self.propose(work, "The long text is a test value.")
        self.assertIn("The long text is a test value.", (work / "pull-request.md").read_text())

    def test_files_changed_after_the_review_are_refused(self):
        work = self.work()
        (work / "new" / "SKILL.md").write_text("changed\n")
        with self.assertRaisesRegex(SkillError, "changed since the review"):
            self.propose(work)

    def test_skill_changed_in_the_base_is_refused(self):
        work = self.work()
        report = json.loads((work / "report.json").read_text())
        (work / "report.json").write_text(json.dumps(report | {"current_digest": "x"}))
        with self.assertRaisesRegex(SkillError, "inspect it again"):
            self.propose(work)

    def test_ignored_files_are_committed(self):
        with (self.running / ".git" / "info" / "exclude").open("a") as exclude:
            exclude.write("SKILL.md\n")
        ignore = self.folder / "ignore"
        ignore.write_text("*.md\n")
        config = self.folder / "gitconfig"
        config.write_text(f"[core]\n\texcludesFile = {ignore}\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
            self.propose(self.work())

    def test_commit_that_differs_from_the_reviewed_files_is_not_pushed(self):
        attributes = self.folder / "attributes"
        attributes.write_text("*.md ident\n")
        config = self.folder / "gitconfig"
        config.write_text(f"[core]\n\tattributesFile = {attributes}\n")
        new = {"SKILL.md": SkillFile(REGULAR, b"$Id: changed by git $\n")}
        with (
            mock.patch.dict(globals(), {"NEW": new}),
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}),
            self.assertRaisesRegex(SkillError, "differently"),
        ):
            self.propose(self.work())
        self.assertNotIn("chore/", self.git(self.folder / "remote", "branch"))

    def test_missing_review_is_refused(self):
        work = self.work()
        (work / "review.json").unlink()
        with self.assertRaisesRegex(SkillError, "no review"):
            self.propose(work)


if __name__ == "__main__":
    unittest.main()
