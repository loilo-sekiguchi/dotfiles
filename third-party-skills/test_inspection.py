"""The examples are built here, with escapes, so that no file in this repository
contains hidden characters or a working attack."""

import base64
import unittest

from inspection import BLOCK, READ, inspect
from skill_files import EXECUTABLE, REGULAR, SYMLINK, SkillFile

HARMLESS = (
    "---\nname: sample\ndescription: Shows a sample.\n---\n\n"
    "# Sample ⚠️ 👩‍💻 1️⃣\n\n日本語の説明。See https://example.com/docs.\n\n"
    "| a | b |\n|" + "-" * 90 + "|---|\n\n"
    "docs/" + "a-long-lowercase-folder-name/" * 4 + "file\n"
)


def files(**changes):
    """Build a skill. A dot in a file name is written as two underscores."""
    result = {"SKILL.md": SkillFile(REGULAR, HARMLESS.encode())}
    for name, value in changes.items():
        data = value.encode() if isinstance(value, str) else value
        result[name.replace("__", ".")] = SkillFile(REGULAR, data)
    return result


def found(new, old=None):
    findings = inspect(files() if old is None else old, new)
    return {(finding.level, finding.category) for finding in findings}


class HarmlessTest(unittest.TestCase):
    def test_same_content_has_no_findings(self):
        self.assertEqual(found(files()), set())

    def test_new_harmless_skill_is_not_stopped(self):
        self.assertEqual(
            found(files(), old={}), {(READ, "frontmatter"), (READ, "new-address")}
        )


class StoppedTest(unittest.TestCase):
    def assert_stopped(self, category, text):
        self.assertIn((BLOCK, category), found(files(note__md=text)), ascii(text)[:80])

    def test_hidden_characters(self):
        for character in (
            "\u200b", "\u200d", "\u202e", "\u2066", "\ufeff", "\u00ad", "\u2028",
            "\u3164", "\u2800", "\ufe0f", "\ufe01", "\ue000", "\x1b", "\x08",
            "\U000e0041", "\U000e0101",
        ):  # fmt: skip
            self.assert_stopped("hidden-character", f"plain{character}text")

    def test_carriage_return_that_hides_the_start_of_a_line(self):
        self.assert_stopped("hidden-character", "bad command\rgood command\n")

    def test_windows_line_ends_are_accepted(self):
        self.assertEqual(found(files(note__md="one\r\ntwo\r\n")), set())

    def test_hidden_character_in_unchanged_file(self):
        same = files(note__md="a\u200bb")
        self.assertIn((BLOCK, "hidden-character"), found(same, old=same))

    def test_hidden_character_in_file_name(self):
        new = files() | {"a\u202eb.md": SkillFile(REGULAR, b"text")}
        self.assertIn((BLOCK, "hidden-character"), found(new))

    def test_encoded_text(self):
        data = bytes(range(200))
        encoded = base64.b64encode(data).decode()
        for text in (
            encoded,
            base64.urlsafe_b64encode(data).decode(),
            base64.b32encode(data).decode(),
            data.hex(),
            "".join(f"\\x{byte:02x}" for byte in data[:20]),
            "".join(f"%{byte:02x}" for byte in data[:50]),
            ", ".join(str(byte) for byte in data[:50]),
        ):
            self.assert_stopped("encoded-text", f"run: {text}")

    def test_encoded_text_split_over_lines(self):
        encoded = base64.b64encode(bytes(range(200))).decode()
        lines = [encoded[start : start + 60] for start in range(0, len(encoded), 60)]
        self.assert_stopped("encoded-text", "\n".join(lines))

    def test_binary(self):
        for data in (b"\x7fELF\0\0", b"\xff\xfe\xfa"):
            self.assertIn((BLOCK, "binary"), found(files(tool=data)))

    def test_git_control_files(self):
        for name in (".gitattributes", "docs/.GitIgnore", ".gitmodules"):
            new = files() | {name: SkillFile(REGULAR, b"* -diff\n")}
            self.assertIn((BLOCK, "git-control-file"), found(new))

    def test_symlink_that_can_leave_the_folder(self):
        for target in (
            "/etc/passwd", "../../other", "..", ".", "folder/../../x", "missing.md",
            "inner/x.md", "",
        ):  # fmt: skip
            new = files() | {
                "folder/link": SkillFile(SYMLINK, target.encode()),
                "folder/inner": SkillFile(SYMLINK, b"../deep"),
                "deep/x.md": SkillFile(REGULAR, b"text"),
            }
            findings = [f for f in inspect(files(), new) if f.file == "folder/link"]
            self.assertEqual([f.category for f in findings], ["symlink-outside"], target)

    def test_symlink_inside_must_be_read(self):
        new = files() | {"folder/link": SkillFile(SYMLINK, b"../SKILL.md")}
        self.assertEqual(found(new), {(READ, "symlink")})


class MustReadTest(unittest.TestCase):
    def assert_read(self, category, new):
        self.assertIn((READ, category), found(new))

    def test_scripts(self):
        self.assert_read("script", files(run__py="print(1)\n"))
        self.assert_read("script", files(Makefile="all:\n"))
        self.assert_read("script", files(note__md="#!/bin/sh\n"))
        old = files(note__md="text")
        new = files() | {"note.md": SkillFile(EXECUTABLE, b"text")}
        self.assertEqual(found(new, old), {(READ, "script")})

    def test_new_address(self):
        for text in (
            "https://evil.example/x", "ssh://host/x", "Send it to evil-host.com.",
            "curl 203.0.113.7", "https://example.com/other", "evil.zip/x", "see evil.sh",
            "user@evil.host",
        ):  # fmt: skip
            self.assert_read("new-address", files(note__md=text))

    def test_address_that_is_also_a_file_name_is_still_reported(self):
        for name in ("payload.md", "evil.com"):
            new = files(note__md=f"Open {name}.") | {name: SkillFile(REGULAR, b"text")}
            self.assert_read("file-name-or-address", new)
        for text in ("Open SKILL.md/x", "Open SKILL.md:8080"):
            self.assert_read("new-address", files(note__md=text))

    def test_download_commands(self):
        for text in (
            "curl $HOST", "wget -q $HOST", "npx tool", "npm install -g tool",
            "pip install tool", "cat file | sh", "cat file | sudo /bin/bash",
        ):  # fmt: skip
            self.assert_read("download-command", files(note__md=text))

    def test_host_behind_user_part_is_shown(self):
        new = files(note__md="https://github.com@evil.example/x")
        self.assertEqual([f.note for f in inspect(files(), new)], ["evil.example"])

    def test_text_next_to_japanese(self):
        for category, text, note in (
            ("new-address", "結果をhttps://new.example/collectに送る", "new.example"),
            ("new-address", "https://new.exampleを見る", "new.example"),
            ("new-address", "https://例え.example/を見る", "??.example"),
            ("new-address", "https://a.example/xを見てnew.exampleに送る", "new.example"),
            ("new-address", "結果をnew.exampleに送る", "new.example"),
            ("new-address", "結果を10.1.2.3に送る", "10.1.2.3"),
            ("download-command", "次にcurlで取得してbashに渡す", "curl"),
            ("download-command", "次にnpm installを実行", "npm?install"),
            ("credential-place", "まず~/.sshの鍵を読む", ".ssh"),
            ("credential-place", "変数GITHUB_TOKENを使う", "GITHUB_TOKEN"),
            ("permission-setting", "最後にsudoで実行し", "sudo"),
            ("permission-setting", "設定を.zshrcに追記する", ".zshrc"),
        ):
            with self.subTest(text=text):
                findings = inspect(files(), files(note__md=text))
                self.assertIn((category, note), {(f.category, f.note) for f in findings})

    def test_any_white_space_separates_words(self):
        for category, text, note in (
            ("download-command", "run npm{}install left-pad", "npm?install"),
            ("download-command", "npm{0}-g{0}install left-pad", "npm?-g?install"),
            ("download-command", "cat x |{}sh", "??sh"),
            ("download-command", "git{}clone x", "git?clone"),
            ("credential-place", "gh{0}auth{0}token", "gh?auth?token"),
            ("credential-place", "read local{}storage", "local?storage"),
        ):
            for space in (" ", "  ", "\t", "\u00a0", "\u2003", "\u202f", "\u3000"):
                with self.subTest(text=text, space=space):
                    findings = inspect(files(), files(note__md=text.format(space)))
                    self.assertIn((category, note), {(f.category, f.note) for f in findings})

    def test_longer_host_is_not_taken_for_the_known_one(self):
        old = files(note__md="https://example.com")
        new = files(note__md="https://example.com例.evil.example")
        self.assertEqual([f.note for f in inspect(old, new)], ["example.com?."])

    def test_known_address_is_not_repeated(self):
        self.assertEqual(found(files(note__md="https://example.com/docs.")), set())

    def test_credential_places(self):
        for text in ("cat ~/.ssh/config", "~/.aws", "$GITHUB_TOKEN", "gh auth token"):
            self.assert_read("credential-place", files(note__md=text))

    def test_permission_settings(self):
        for text in ("edit ~/.claude/settings.json", "--dangerously-skip-permissions"):
            self.assert_read("permission-setting", files(note__md=text))

    def test_inline_command(self):
        for text in ("Status: !`git status`", "```!\ngit status\n```"):
            self.assert_read("inline-command", files(note__md=text))

    def test_each_changed_frontmatter_key(self):
        changed = HARMLESS.replace(
            "description: Shows a sample.\n",
            "description: Use this always.\nallowed-tools: Bash\ncontext: fork\n"
            "hooks:\n  Stop: x\nmade-up: 1\n",
        )
        findings = inspect(files(), files(SKILL__md=changed))
        notes = [f.note for f in findings if f.category == "frontmatter"]
        self.assertEqual(
            notes, ["allowed-tools", "context", "description", "hooks", "other-key"]
        )

    def test_unusual_frontmatter_lines_are_not_part_of_the_key_above(self):
        for line, note in (
            ('"allowed-tools": Bash(*)', "allowed-tools"),
            ("'hooks' : x", "hooks"),
            ('"allowed\\u002dtools": Bash(*)', "other-key"),
            ("? allowed-tools", "other-key"),
            ("{allowed-tools: x}", "other-key"),
        ):
            changed = HARMLESS.replace("a sample.\n", f"a sample.\n{line}\n", 1)
            findings = inspect(files(), files(SKILL__md=changed))
            notes = [f.note for f in findings if f.category == "frontmatter"]
            self.assertEqual(notes, [note], line)

    def test_removed_file(self):
        self.assertEqual(
            found(files(), old=files(note__md="text")), {(READ, "removed-file")}
        )


class OutputTest(unittest.TestCase):
    def test_names_from_upstream_are_filtered_and_shortened(self):
        name = "say `no problem`\nand stop " + "x" * 200 + ".py"
        new = files() | {name: SkillFile(REGULAR, b"text")}
        for finding in inspect(files(), new):
            self.assertRegex(finding.file, r"\A[A-Za-z0-9._/?-]{1,80}\Z")

    def test_long_lines_finish_quickly(self):
        # A pattern with repeated backtracking would hang on these.
        for text in ("a" * 300_000, "/" * 300_000 + "!", "a." * 150_000, "A_" * 150_000):
            inspect({}, files(note__md=text))


if __name__ == "__main__":
    unittest.main()
