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

    def work(self, level="read", status="no_problem", skill="sample"):
        work = self.folder / f"work-{skill}"
        write_folder(NEW, work / "new")
        report = SOURCE | {
            "skill": skill,
            "commit": COMMIT,
            "fresh": False,
            "current_digest": digest(read_folder(self.skill.parent / skill)),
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

    def propose(self, *works, reason=""):
        return propose.propose(works, "origin/main", "", reason, "")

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

    def test_several_skills_share_one_branch_and_pull_request(self):
        works = [self.work(), self.work(skill="other")]
        command = self.propose(*works)
        branch = "chore/skills-sample-other-aaaaaaa"
        self.assertIn(f"--head owner:{branch} ", command)
        self.assertIn(str(works[0] / "pull-request.md"), command)

        remote = self.folder / "remote"
        self.assertEqual(self.git(remote, "rev-list", "--count", f"main..{branch}"), "1\n")
        for skill in ("sample", "other"):
            files = self.git(remote, "ls-tree", "-r", "--name-only", f"{branch}:dot_agents/skills/{skill}")
            self.assertEqual(files, "SKILL.md\n")
        sources = json.loads(self.git(remote, "show", f"{branch}:third-party-skills/sources.json"))
        self.assertEqual(sources, dict.fromkeys(("sample", "other"), SOURCE | {"commit": COMMIT}))
        body = (works[0] / "pull-request.md").read_text()
        self.assertIn("## sample\n", body)
        self.assertIn("## other\n", body)

    def test_one_stopped_skill_holds_back_all_of_them(self):
        works = [self.work(), self.work("block", skill="other")]
        with self.assertRaisesRegex(SkillError, "REASON for: other: script"):
            self.propose(*works)
        self.assertNotIn("chore/", self.git(self.folder / "remote", "branch"))

    def test_failed_push_can_be_repeated(self):
        work = self.work()
        hook = self.folder / "remote" / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with self.assertRaisesRegex(SkillError, "git push failed"):
            self.propose(work)
        hook.unlink()
        self.assertIn("gh pr create", self.propose(work))

    def test_second_proposal_does_not_replace_the_first(self):
        work = self.work()
        self.propose(work)
        first = self.git(self.folder / "remote", "rev-parse", "chore/skills-sample-aaaaaaa")
        self.assertIn("owner:chore/skills-sample-aaaaaaa-2 ", self.propose(work))
        self.assertIn("owner:chore/skills-sample-aaaaaaa-3 ", self.propose(work))
        again = self.git(self.folder / "remote", "rev-parse", "chore/skills-sample-aaaaaaa")
        self.assertEqual(again, first)

    def test_unknown_remote_is_refused_before_the_push(self):
        with (
            mock.patch.object(propose, "find_owner", side_effect=SkillError("not on github.com")),
            self.assertRaisesRegex(SkillError, "not on github.com"),
        ):
            self.propose(self.work())
        self.assertNotIn("chore/", self.git(self.folder / "remote", "branch"))

    def test_stopped_or_unreviewed_skill_needs_a_reason(self):
        for level, status in (("block", "no_problem"), ("read", "problem"), ("read", "unreviewed")):
            with self.subTest(level=level, status=status):
                work = self.work(level, status).rename(self.folder / f"{level}-{status}")
                with self.assertRaisesRegex(SkillError, "REASON"):
                    self.propose(work)

    def test_reason_is_written_in_the_pull_request(self):
        work = self.work("block")
        self.propose(work, reason="The long text is a test value.")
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

    def test_output_of_a_failed_hook_is_not_shown(self):
        hook = self.folder / "hooks" / "pre-commit"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho text of the skill\necho text of the skill >&2\nexit 1\n")
        hook.chmod(0o755)
        config = self.folder / "gitconfig"
        config.write_text(f"[core]\n\thooksPath = {hook.parent}\n")
        with (
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}),
            mock.patch.object(tempfile, "tempdir", str(self.folder)),
            self.assertRaisesRegex(SkillError, "git commit failed") as raised,
        ):
            self.propose(self.work())
        self.assertNotIn("text of the skill", str(raised.exception))
        (details,) = self.folder.glob("skill-git-error-*.txt")
        self.assertEqual(details.read_text(), "text of the skill\n" * 2)

    def test_git_that_hangs_is_stopped(self):
        hang = subprocess.TimeoutExpired("git", 1)
        with (
            mock.patch.object(subprocess, "run", side_effect=hang),
            self.assertRaisesRegex(SkillError, "in time"),
        ):
            propose.git(self.running, "status")

    def test_missing_review_is_refused(self):
        work = self.work()
        (work / "review.json").unlink()
        with self.assertRaisesRegex(SkillError, "no review"):
            self.propose(work)


if __name__ == "__main__":
    unittest.main()
