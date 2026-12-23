"""Find suspicious content in a skill with fixed rules, without AI."""

import posixpath
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from skill_files import EXECUTABLE, SYMLINK, changed_paths, path_prefixes, safe_name

BLOCK = "block"
READ = "read"
SHOWN_PER_CATEGORY = 10


@dataclass(frozen=True)
class Finding:
    level: str
    category: str
    file: str
    line: int = 0
    note: str = ""


BLANK_CHARACTERS = {
    "\u034f", "\u115f", "\u1160", "\u17b4", "\u17b5", "\u2800", "\u3164", "\uffa0",
}  # fmt: skip
HIDDEN_CATEGORIES = {"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"}
EMOJI_CATEGORIES = {"So", "Sm", "Sk"}
EMOJI_OUTSIDE_CATEGORIES = set("‼⁉ℹ〰〽#*0123456789")

LONG_RUN = re.compile(r"[A-Za-z0-9+/_-]{80,}")
ENCODED_LINE = re.compile(r"[\s>#*]*([A-Za-z0-9+/_-]{40,})={0,2}\s*")
REPEATED_CODES = re.compile(
    r"(?:\\x[0-9a-fA-F]{2}){16,}"
    r"|(?:\\u\{?[0-9a-fA-F]{4,6}\}?){16,}"
    r"|(?:&#x?[0-9a-fA-F]{1,6};){16,}"
    r"|(?:%[0-9a-fA-F]{2}){40,}"
    r"|(?:(?:0x)?[0-9a-fA-F]{1,3}\s*,\s*){40,}"
)

# The patterns below use re.ASCII. Otherwise a Japanese letter counts as part of a
# word, and nothing written right next to one would be found.
#
# A URL ends at the first letter outside ASCII, because text can follow it without
# a space. The group holds what follows: "https://a.example" and a longer host that
# starts the same way must not be taken for one address.
URL = re.compile(
    r"\b[a-zA-Z][a-zA-Z0-9+.-]{0,20}://"
    r"(?:[^\s\"'<>`)\]}\u0080-\U0010ffff]+|[^\s\"'<>`)\]}]+)(?=([^\x00-\x7f]*\.?))",
    re.ASCII,
)
# Any last label is accepted. A list of known ones would let the others through,
# and some, such as .sh and .md, are also file suffixes.
DOMAIN = re.compile(
    r"(?<![\w./-])(?:[a-zA-Z0-9-]{1,63}\.)+[a-zA-Z]{2,24}(?![\w-])(?:/|:\d+)?", re.ASCII
)
IP_ADDRESS = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", re.ASCII)

# re.ASCII also narrows \s to ASCII, but Japanese text often has a full-width space
# in it. The lines are changed with this before the three patterns below see them,
# so that a plain space in a pattern stands for any white space.
WHITE_SPACE = re.compile(r"\s+")
CREDENTIAL_PLACE = re.compile(
    r"\.ssh\b|\.aws\b|\.gnupg|\.netrc|\.npmrc|\.pypirc|\.kube\b|\.docker/config"
    r"|\.config/(?:gh|gcloud)|\.git-credentials|\.env\b|id_(?:rsa|ed25519|ecdsa)"
    r"|keychain|find-(?:generic|internet)-password|gh auth token"
    r"|credentials?\.json|auth\.json|\bcookies?\b|local storage"
    r"|(?-i:[A-Z_]{0,40}(?:TOKEN|SECRET|PASSWORD|API_?KEY)\b)",
    re.ASCII | re.IGNORECASE,
)
PERMISSION_SETTING = re.compile(
    r"allowed-?_?tools|bypassPermissions|dangerously|permission-mode|\bsandbox"
    r"|\.claude\b|\.codex\b|\.agents\b|settings(?:\.local)?\.json|config\.toml"
    r"|CLAUDE\.md|AGENTS\.md|\bmcp\b|mcpServers|\bhooks?\b|\bsudo\b|\bchmod\b"
    r"|LaunchAgents|crontab|\.(?:zshrc|zshenv|zprofile|bashrc|bash_profile|profile)\b",
    re.ASCII | re.IGNORECASE,
)
DOWNLOAD = re.compile(
    r"\b(?:curl|wget|nc|ncat|telnet|scp|rsync|npx|bunx|uvx|pipx|git clone)\b"
    r"|\b(?:npm|pnpm|yarn|bun|pip3?|uv|brew|gem|cargo|go|mise|apt|apt-get)\s+"
    r"(?:-\S+\s+)*(?:i|add|install|tap|get|use|run)\b"
    r"|\|\s*(?:sudo\s+)?(?:\S*/)?(?:ba|z|da|fi)?sh\b",
    re.ASCII,
)
INLINE_COMMAND = re.compile(r"!`|^\s*(?:```|~~~)+\s*!")
# Any number of "../" first, then names only: no "." or ".." after a name.
SYMLINK_TARGET = re.compile(r"(?:\.\./)*(?!\.\.?(?:/|$))[^/]+(?:/(?!\.\.?(?:/|$))[^/]+)*")

# These change what git stores, and what a pull request shows of it.
GIT_CONTROL_FILES = {".gitattributes", ".gitignore", ".gitmodules"}

DOCUMENT_SUFFIXES = {".md", ".txt"}
SETTING_SUFFIXES = {".json", ".yaml", ".yml", ".toml"}
KNOWN_KEYS = {
    "agent", "allowed-tools", "argument-hint", "compatibility", "context", "description",
    "disable-model-invocation", "disallowed-tools", "effort", "hooks", "license",
    "metadata", "model", "name", "paths", "shell", "user-invocable", "when_to_use",
}  # fmt: skip


def inspect(old, new):
    """Compare two sets of files and return the findings in a stable order."""
    findings = []
    known_urls = find_addresses(old)
    file_names = {posixpath.basename(path) for path in new}
    for path, change in changed_paths(old, new).items():
        if change == "removed":
            findings.append(Finding(READ, "removed-file", path))
    for path, file in sorted(new.items()):
        findings += check_name(path)
        if file.mode == SYMLINK:
            findings += check_symlink(path, new)
            continue
        text = file.text
        if text is None:
            findings.append(Finding(BLOCK, "binary", path))
            continue
        findings += check_hidden_characters(path, text)
        findings += check_encoded_text(path, text)
        if old.get(path) == file:
            continue
        old_text = (old[path].text if path in old else None) or ""
        findings += check_file_kind(path, file, text)
        findings += check_new_lines(path, old_text, text, known_urls, file_names)
        findings += check_frontmatter(path, old_text, text)
    return [
        replace(finding, file=safe_name(finding.file), note=safe_name(finding.note))
        for finding in findings
    ]


def check_name(path):
    if any(is_hidden(path, index) or path[index] < " " for index in range(len(path))):
        return [Finding(BLOCK, "hidden-character", path)]
    if posixpath.basename(path).casefold() in GIT_CONTROL_FILES:
        return [Finding(BLOCK, "git-control-file", path)]
    return []


def is_hidden(line, index):
    character = line[index]
    if " " <= character <= "~" or character == "\t":
        return False
    if character == "\r":
        return index != len(line) - 1
    before = line[index - 1] if index else ""
    after = line[index + 1] if index + 1 < len(line) else ""
    # Common emoji need these two characters. A run of them could carry data,
    # so each one is accepted only next to an emoji.
    if character == "\ufe0f":
        return not (is_emoji(before) or before in EMOJI_OUTSIDE_CATEGORIES)
    if character == "\u200d":
        return not ((is_emoji(before) or before == "\ufe0f") and is_emoji(after))
    if "\ufe00" <= character <= "\ufe0e" or "\U000e0100" <= character <= "\U000e01ef":
        return True
    if "\u180b" <= character <= "\u180f" or character in BLANK_CHARACTERS:
        return True
    return unicodedata.category(character) in HIDDEN_CATEGORIES


def is_emoji(character):
    return bool(character) and unicodedata.category(character) in EMOJI_CATEGORIES


def check_hidden_characters(path, text):
    return [
        Finding(BLOCK, "hidden-character", path, number)
        for number, line in enumerate(text.split("\n"), 1)
        if not line.isascii() or not line.isprintable()
        if any(is_hidden(line, index) for index in range(len(line)))
    ]


def looks_encoded(run):
    """Tell encoded data from separators, paths and long names."""
    if len(set(run)) < 10:
        return False
    has_all_kinds = (
        any(c.isupper() for c in run)
        and any(c.islower() for c in run)
        and any(c.isdigit() for c in run)
    )
    return run.isalnum() or has_all_kinds


def check_encoded_text(path, text):
    findings = []
    block = []
    for number, line in enumerate(text.split("\n") + [""], 1):
        runs = [match[0] for match in LONG_RUN.finditer(line)]
        if any(looks_encoded(run) for run in runs) or REPEATED_CODES.search(line):
            findings.append(Finding(BLOCK, "encoded-text", path, number))
        encoded = ENCODED_LINE.fullmatch(line)
        if encoded:
            block.append(encoded[1])
            continue
        if len(block) >= 2 and looks_encoded("".join(block)):
            findings.append(Finding(BLOCK, "encoded-text", path, number - len(block)))
        block = []
    return findings


def check_symlink(path, files):
    """Accept only a link that leads straight to a file or folder of the skill.

    A link through another link, or one that goes down and up again, can end
    up outside although the text of its path stays inside.
    """
    outside = [Finding(BLOCK, "symlink-outside", path)]
    target = files[path].text
    if not target or not SYMLINK_TARGET.fullmatch(target):
        return outside
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
    links = {name for name, file in files.items() if file.mode == SYMLINK}
    exists = any(name == resolved or name.startswith(resolved + "/") for name in files)
    if not exists or links.intersection(path_prefixes(resolved)):
        return outside
    return [Finding(READ, "symlink", path)]


def check_file_kind(path, file, text):
    suffix = posixpath.splitext(path)[1].lower()
    if file.mode == EXECUTABLE or text.startswith("#!"):
        return [Finding(READ, "script", path)]
    if suffix in SETTING_SUFFIXES:
        return [Finding(READ, "setting-file", path)]
    if suffix not in DOCUMENT_SUFFIXES:
        return [Finding(READ, "script", path)]
    return []


def find_addresses(files):
    """Collect every URL, domain and IP address in the files."""
    addresses = set()
    for file in files.values():
        if file.mode != SYMLINK and file.text:
            addresses.update(address for address, _ in split_addresses(file.text))
    return addresses


def split_addresses(text):
    """Yield each address with the host to show for it."""
    for match in URL.finditer(text):
        rest = match[0].split("://", 1)[1]
        # A dot after the other letters means that the host goes on.
        if match[1].endswith(".") and not re.search(r"[/?#\\]", rest):
            rest += match[1]
        # "https://github.com@evil.example" leads to evil.example.
        host = re.split(r"[/?#\\]", rest)[0].rsplit("@", 1)[-1]
        yield match[0] + match[1], host
    for pattern in (DOMAIN, IP_ADDRESS):
        for match in pattern.finditer(URL.sub(" ", text)):
            yield match[0], re.split(r"[/:]", match[0])[0]


def check_new_lines(path, old_text, text, known_addresses, file_names):
    findings = []
    named = set()
    remaining = Counter(old_text.split("\n"))
    for number, line in enumerate(text.split("\n"), 1):
        if remaining[line]:
            remaining[line] -= 1
            continue
        for address, host in split_addresses(line):
            if address in known_addresses:
                continue
            if address not in file_names:
                findings.append(Finding(READ, "new-address", path, number, host))
            elif address not in named:
                # Not left out: upstream chooses the file names, and could add a
                # file named like the address it wants to hide.
                named.add(address)
                findings.append(Finding(READ, "file-name-or-address", path, number, host))
        plain_line = WHITE_SPACE.sub(" ", line)
        for category, pattern in (
            ("credential-place", CREDENTIAL_PLACE),
            ("permission-setting", PERMISSION_SETTING),
            ("download-command", DOWNLOAD),
        ):
            match = pattern.search(plain_line)
            if match:
                findings.append(Finding(READ, category, path, number, match[0]))
        if INLINE_COMMAND.search(line):
            findings.append(Finding(READ, "inline-command", path, number))
    return findings


def read_frontmatter(text):
    """Return the raw lines of each top-level key.

    A YAML parser is not used: the raw lines also show a change that a parser
    would hide, such as a duplicate key. A line that is neither a plain key nor
    part of the value above it gets its own entry, so that it is reported.
    """
    lines = text.split("\n")
    if lines[0].rstrip() != "---":
        return {}
    keys = {}
    current = ""
    for line in lines[1:]:
        if line.rstrip() in ("---", "..."):
            break
        match = re.match(r"([\"']?)([\w-]+)\1\s*:", line)
        if match:
            current = match[2]
        elif re.match(r"(?!-(?:\s|$))[^\s#]", line):
            current = line
        keys.setdefault(current, []).append(line)
    return keys


def check_frontmatter(path, old_text, text):
    old_keys = read_frontmatter(old_text)
    new_keys = read_frontmatter(text)
    return [
        Finding(READ, "frontmatter", path, 1, key if key in KNOWN_KEYS else "other-key")
        for key in sorted(old_keys.keys() | new_keys.keys())
        if old_keys.get(key) != new_keys.get(key)
    ]


def describe_report(report):
    """Summarize a report. Every line is safe to show to an agent."""
    changes = report["changes"]
    lines = [
        f"skill: {report['skill']}",
        f"commit: {report['commit']}",
        "compared with: " + ("nothing" if report["fresh"] else "the current copy"),
        "files: " + ", ".join(f"{changes.get(k, 0)} {k}" for k in ("added", "changed", "removed")),
    ]
    for level, title in ((BLOCK, "stopped"), (READ, "must be read")):
        categories = defaultdict(list)
        for finding in report["findings"]:
            if finding["level"] == level:
                categories[finding["category"]].append(finding)
        lines.append(f"{title}: {sum(len(same) for same in categories.values())}")
        for category, same in sorted(categories.items()):
            lines.append(f"  {category}: {len(same)}")
            for finding in same[:SHOWN_PER_CATEGORY]:
                place = f"{finding['file']}:{finding['line']}".removesuffix(":0")
                lines.append(f"    {place} {finding['note']}".rstrip())
            if len(same) > SHOWN_PER_CATEGORY:
                lines.append(f"    and {len(same) - SHOWN_PER_CATEGORY} more")
    return "\n".join(lines)
