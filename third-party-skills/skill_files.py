"""The files of one skill, held in memory and never executed."""

import hashlib
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path

REGULAR = "100644"
EXECUTABLE = "100755"
SYMLINK = "120000"

MAX_FILES = 200
MAX_TOTAL_BYTES = 2_000_000
MAX_NAME_LENGTH = 80


class SkillError(Exception):
    """A problem that stops the work. The message is safe to show to an agent."""


@dataclass(frozen=True)
class SkillFile:
    mode: str
    data: bytes

    @property
    def text(self):
        """The decoded content, or None for a binary file."""
        if b"\0" in self.data:
            return None
        try:
            return self.data.decode("utf-8")
        except UnicodeDecodeError:
            return None


def safe_name(value):
    """Shorten and filter a string that upstream controls, such as a file name."""
    filtered = re.sub(r"[^A-Za-z0-9._/-]", "?", value)
    if len(filtered) > MAX_NAME_LENGTH:
        filtered = filtered[: MAX_NAME_LENGTH - 3] + "..."
    return filtered


def check_paths(paths):
    """Reject names that could be written outside the folder or over each other.

    macOS ignores case and Unicode normalization in file names, so two names
    that git keeps apart can point to one file there.
    """
    seen = {}
    for path in paths:
        parts = path.split("/")
        for part in parts:
            if part in ("", ".", "..") or part.casefold() == ".git":
                raise SkillError(f"unsafe path: {safe_name(path)}")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            key = unicodedata.normalize("NFKC", prefix).casefold()
            if seen.setdefault(key, prefix) != prefix:
                raise SkillError(f"two names point to one file: {safe_name(path)}")


def check_size(files):
    if len(files) > MAX_FILES:
        raise SkillError(f"too many files: {len(files)}")
    total = sum(len(file.data) for file in files.values())
    if total > MAX_TOTAL_BYTES:
        raise SkillError(f"too large: {total} bytes")


def read_folder(folder):
    """Read every file below folder without following symlinks."""
    files = {}

    def visit(directory, prefix):
        for entry in sorted(os.scandir(directory), key=lambda entry: entry.name):
            path = prefix + entry.name
            if entry.is_symlink():
                target = os.readlink(entry.path)
                files[path] = SkillFile(SYMLINK, os.fsencode(target))
            elif entry.is_dir(follow_symlinks=False):
                visit(entry.path, path + "/")
            elif entry.is_file(follow_symlinks=False):
                mode = entry.stat(follow_symlinks=False).st_mode
                kind = EXECUTABLE if mode & stat.S_IXUSR else REGULAR
                files[path] = SkillFile(kind, Path(entry.path).read_bytes())
            else:
                raise SkillError(f"not a regular file: {safe_name(path)}")

    if Path(folder).is_dir():
        visit(folder, "")
    return files


def write_folder(files, folder):
    """Write files into folder, which must not exist yet."""
    check_paths(files)
    folder = Path(folder)
    folder.mkdir(parents=True)
    for path, file in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if file.mode == SYMLINK:
            os.symlink(os.fsdecode(file.data), target)
            continue
        with open(target, "xb") as output:
            output.write(file.data)
        target.chmod(0o755 if file.mode == EXECUTABLE else 0o644)


def digest(files):
    """One hash for the names, modes and contents of all files."""
    total = hashlib.sha256()
    for path in sorted(files):
        content = hashlib.sha256(files[path].data).hexdigest()
        total.update(f"{files[path].mode} {content} {path}\0".encode())
    return total.hexdigest()


def changed_paths(old, new):
    """Map each path that differs to "added", "changed" or "removed"."""
    changes = {}
    for path in sorted(old.keys() | new.keys()):
        if path not in old:
            changes[path] = "added"
        elif path not in new:
            changes[path] = "removed"
        elif old[path] != new[path]:
            changes[path] = "changed"
    return changes
