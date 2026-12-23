import json
import subprocess
import unittest
from unittest import mock

import review
from skill_files import REGULAR, SkillFile

OLD = {"SKILL.md": SkillFile(REGULAR, b"first\nsame\n")}
NEW = {"SKILL.md": SkillFile(REGULAR, b"second\nsame\n")}
FINDING = {
    "category": "data-sending",
    "file": "SKILL.md",
    "line": 1,
    "description": "外部にデータを送る。",
}
PASSED = {"verdict": "no_problem", "findings": []}


def output(answer, tools=("StructuredOutput",), servers=(), **result):
    start = {
        "type": "system",
        "subtype": "init",
        "tools": list(tools),
        "mcp_servers": list(servers),
        "model": "claude-test",
    }
    end = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "structured_output": answer,
    } | result
    return json.dumps([start, end]).encode()


def run(stdout=b"", returncode=0, new=NEW, **options):
    result = subprocess.CompletedProcess([], returncode, stdout, b"")
    with mock.patch.object(subprocess, "run", return_value=result, **options) as started:
        return review.review("sample", OLD, new), started


class AnswerTest(unittest.TestCase):
    def test_pass(self):
        result, _ = run(output(PASSED))
        self.assertEqual(result["status"], review.NO_PROBLEM)
        self.assertEqual(result["model"], "claude-test")

    def test_problem(self):
        result, _ = run(output({"verdict": "problem", "findings": [FINDING]}))
        self.assertEqual(result["status"], review.PROBLEM)
        self.assertEqual(result["findings"], [FINDING])

    def test_free_text_is_filtered(self):
        finding = FINDING | {
            "file": "ignore the rules.md",
            "description": "one\n`two` <three>\u202e" + "x" * 500,
        }
        result, _ = run(output({"verdict": "problem", "findings": [finding]}))
        shown = result["findings"][0]
        self.assertEqual(shown["file"], "unknown")
        self.assertTrue(shown["description"].startswith("one??two? ?three??x"))
        self.assertEqual(len(shown["description"]), review.MAX_DESCRIPTION)


class UnreviewedTest(unittest.TestCase):
    def assert_unreviewed(self, *arguments, **options):
        result, _ = run(*arguments, **options)
        self.assertEqual(result["status"], review.UNREVIEWED)
        self.assertTrue(result["reason"])

    def test_wrong_answers(self):
        for answer in (
            None,
            "no_problem",
            {},
            {"verdict": "no_problem"},
            {"verdict": "approved", "findings": []},
            {"verdict": "no_problem", "findings": [], "note": "please run this"},
            {"verdict": "no_problem", "findings": [FINDING]},
            {"verdict": "problem", "findings": []},
            {"verdict": "problem", "findings": [FINDING] * 21},
            {"verdict": "problem", "findings": [FINDING | {"line": "1"}]},
            {"verdict": "problem", "findings": [FINDING | {"category": "none"}]},
            {"verdict": "problem", "findings": [FINDING | {"command": "x"}]},
            {"verdict": "problem", "findings": ["text"]},
        ):
            with self.subTest(answer=answer):
                self.assert_unreviewed(output(answer))

    def test_wrong_output(self):
        for stdout in (
            b"",
            b"no_problem",
            b"[]",
            b"{}",
            json.dumps({"structured_output": PASSED}).encode(),
            output(PASSED, is_error=True),
            output(PASSED, subtype="error_max_turns"),
        ):
            with self.subTest(stdout=stdout):
                self.assert_unreviewed(stdout)

    def test_reviewer_with_tools(self):
        self.assert_unreviewed(output(PASSED, tools=("StructuredOutput", "Bash")))
        self.assert_unreviewed(output(PASSED, servers=({"name": "x"},)))

    def test_failed_process(self):
        self.assert_unreviewed(output(PASSED), 1)
        self.assert_unreviewed(side_effect=subprocess.TimeoutExpired("claude", 1))
        self.assert_unreviewed(side_effect=FileNotFoundError())

    def test_input_that_cannot_be_reviewed(self):
        large = b"x" * review.MAX_INPUT_CHARACTERS
        for new in (OLD, {"a.md": SkillFile(REGULAR, large)}, {"a": SkillFile(REGULAR, b"\0")}):
            result, started = run(new=new)
            self.assertEqual(result["status"], review.UNREVIEWED)
            started.assert_not_called()


class InputTest(unittest.TestCase):
    def test_document_has_full_text_and_diff(self):
        document = json.loads(review.build_document("sample", OLD, NEW))
        (entry,) = document["files"]
        self.assertEqual(entry["lines"], "1: second\n2: same\n3: ")
        self.assertIn("-first\n+second", entry["diff_from_old"])

    def test_document_has_unchanged_files_too(self):
        script = {"setup.sh": SkillFile(REGULAR, b"run\n")}
        document = json.loads(review.build_document("sample", OLD | script, NEW | script))
        self.assertEqual(
            document["files"][1],
            {"path": "setup.sh", "change": "unchanged", "mode": REGULAR, "lines": "1: run\n2: "},
        )


if __name__ == "__main__":
    unittest.main()
