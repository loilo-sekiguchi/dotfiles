"""Read a skill from its upstream repository at one exact commit."""

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from skill_files import (
    EXECUTABLE,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    REGULAR,
    SYMLINK,
    SkillError,
    SkillFile,
    check_paths,
    safe_name,
)

WAIT_DAYS = 7
MAX_ACTIVITY_PAGES = 10
COMMAND_TIMEOUT = 120

COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
GITHUB_NAME = r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?"
GITHUB_PATTERN = re.compile(r"https://github\.com/" + GITHUB_NAME)


def run_git(arguments, protocols=("https",)):
    """Run git without the user's configuration, credentials or hooks."""
    settings = ["-c", "protocol.allow=never", "-c", "transfer.fsckObjects=true"]
    for protocol in protocols:
        settings += ["-c", f"protocol.{protocol}.allow=always"]
    # GIT_CONFIG_PARAMETERS stays: a sandbox passes its proxy settings in it.
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("GIT_") or name == "GIT_CONFIG_PARAMETERS"
    }
    environment.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
    )
    try:
        result = subprocess.run(
            ["git", *settings, *arguments],
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=COMMAND_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise SkillError("git did not finish in time") from None
    if result.returncode != 0:
        # git repeats messages from the remote server, so they are not shown.
        raise SkillError(f"git failed with exit code {result.returncode}")
    return result.stdout


def check_commit(commit):
    if not COMMIT_PATTERN.fullmatch(commit):
        raise SkillError("a commit must be a full 40-character SHA")


def fetch_skill(repository, path, commit, protocols=("https",)):
    """Return the files below path at commit, without a checkout.

    A checkout would apply filters and create symlinks before the inspection.
    """
    check_commit(commit)
    with tempfile.TemporaryDirectory(prefix="skill-fetch-") as directory:
        run_git(["init", "--quiet", "--bare", directory])
        run_git(
            ["-C", directory, "fetch", "--quiet", "--depth=1", "--no-tags", "--", repository, commit],
            protocols,
        )
        files = read_commit(directory, commit, path)
    if "SKILL.md" not in files:
        raise SkillError("no SKILL.md in the given path")
    return files


def read_commit(directory, commit, path):
    git = ["-C", str(directory)]
    listing = run_git([*git, "ls-tree", "-r", "-z", "-l", "--end-of-options", f"{commit}:{path}"])
    return {
        name: SkillFile(mode, run_git([*git, "cat-file", "blob", blob]))
        for name, (mode, blob) in parse_listing(listing).items()
    }


def parse_listing(listing):
    entries = {}
    total = 0
    for line in listing.split(b"\0")[:-1]:
        details, raw_name = line.split(b"\t", 1)
        mode, kind, blob, size = details.decode().split()
        try:
            name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            raise SkillError("a file name is not UTF-8") from None
        if kind != "blob" or mode not in (REGULAR, EXECUTABLE, SYMLINK):
            raise SkillError(f"unsupported entry: {safe_name(name)}")
        total += int(size)
        entries[name] = (mode, blob)
    if len(entries) > MAX_FILES or total > MAX_TOTAL_BYTES:
        raise SkillError(f"too large: {len(entries)} files, {total} bytes")
    check_paths(entries)
    return entries


def read_default_branch(repository):
    """Return the ref name and the commit of the default branch."""
    output = run_git(["ls-remote", "--symref", "--", repository, "HEAD"])
    ref = re.search(rb"^ref: (refs/heads/[\w./-]+)\tHEAD$", output, re.MULTILINE)
    commit = re.search(rb"^([0-9a-f]{40})\tHEAD$", output, re.MULTILINE)
    if not ref or not commit:
        raise SkillError("the default branch was not found")
    return ref[1].decode(), commit[1].decode()


def read_github(url):
    """Return the parsed response and the URL of the next page, if any."""
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            following = re.search(r'<([^>]+)>; rel="next"', response.headers.get("Link", ""))
            return json.load(response), following and following[1]
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise SkillError(f"GitHub API failed: {type(error).__name__}") from None


def read_waited_commit(repository, now=None, read=read_github):
    """Return the commit that the default branch had WAIT_DAYS ago.

    The dates inside a commit are not used, because whoever pushes the commit
    can write any date there. GitHub records the time of each push itself.

    The commit must still be on the branch. A force push during the wait may be
    the owner's way to withdraw a bad commit.
    """
    limit = (now or datetime.now(timezone.utc)) - timedelta(days=WAIT_DAYS)
    ref, head = read_default_branch(repository)
    url = f"{find_api(repository)}/activity?ref={ref}&per_page=100"
    for _ in range(MAX_ACTIVITY_PAGES):
        activities, url = read(url)
        for activity in activities:
            # Python before 3.11 does not accept the "Z" that GitHub sends.
            pushed = datetime.fromisoformat(activity["timestamp"].replace("Z", "+00:00"))
            if pushed <= limit:
                if not is_ancestor(repository, activity["after"], head, read):
                    raise SkillError("the default branch was rewritten during the wait")
                return activity["after"]
        if not url:
            break
    raise SkillError(f"no push is older than {WAIT_DAYS} days")


def has_waited(repository, commit, waited_commit, read=read_github):
    """Tell whether commit was already on the default branch at waited_commit.

    This also rejects a commit that exists only in a fork: GitHub serves those
    under the original repository's URL.
    """
    return is_ancestor(repository, commit, waited_commit, read)


def find_api(repository):
    github = GITHUB_PATTERN.fullmatch(repository)
    if not github:
        raise SkillError("push times are only available for github.com")
    return f"https://api.github.com/repos/{github[1]}/{github[2]}"


def is_ancestor(repository, older, newer, read):
    check_commit(older)
    check_commit(newer)
    if older == newer:
        return True
    comparison, _ = read(f"{find_api(repository)}/compare/{older}...{newer}?per_page=1")
    return comparison["status"] in ("ahead", "identical")
