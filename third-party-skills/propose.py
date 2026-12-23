"""Commit inspected skills in a temporary clone and push a branch.

The running checkout is never used for this: its working tree is what agents
read, so checking out the branch there would install the skill before the
pull request is reviewed.
"""

import json
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from inspection import BLOCK, describe_report
from review import NO_PROBLEM, describe_review
from skill_files import SkillError, digest, read_folder, write_folder
from upstream import COMMAND_TIMEOUT, GITHUB_NAME, read_commit

REPOSITORY = Path(__file__).resolve().parent.parent


def git(directory, *arguments):
    try:
        result = subprocess.run(
            ["git", "-C", directory, *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=COMMAND_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise SkillError(f"git {arguments[0]} did not finish in time") from None
    if result.returncode != 0:
        # Not shown: a hook, such as a secret scanner, can print lines of the
        # fetched skill here.
        with tempfile.NamedTemporaryFile(
            "w", prefix="skill-git-error-", suffix=".txt", delete=False
        ) as details:
            details.write(result.stdout + result.stderr)
        raise SkillError(
            f"git {arguments[0]} failed with exit code {result.returncode}."
            f" Only a person should read the details: {details.name}"
        )
    return result.stdout.strip()


def find_problems(report, review):
    """List what a person must justify before this skill can be proposed."""
    problems = sorted({f["category"] for f in report["findings"] if f["level"] == BLOCK})
    if review["status"] != NO_PROBLEM:
        problems.append(f"AI review: {review['status']}")
    return problems


def replace_skill(clone, report, files):
    skill = clone / "dot_agents" / "skills" / report["skill"]
    sources_file = clone / "third-party-skills" / "sources.json"
    sources = json.loads(sources_file.read_text())
    if digest(read_folder(skill)) != report["current_digest"]:
        raise SkillError(f"{report['skill']} changed since the inspection: inspect it again")
    if skill.exists():
        shutil.rmtree(skill)
    write_folder(files, skill)
    before = sources.get(report["skill"])
    sources[report["skill"]] = {key: report[key] for key in ("repository", "path", "commit")}
    sources_file.write_text(json.dumps(sources, indent=2) + "\n")
    return before


def describe_change(report, review, before):
    link = ""
    if before and before["commit"] != report["commit"]:
        base = before["repository"].removesuffix(".git")
        link = f"\n[Upstream diff]({base}/compare/{before['commit']}...{report['commit']})\n"
    return (
        f"## {report['skill']}\n{link}\n```text\n"
        f"{describe_report(report)}\n{describe_review(review)}\n```\n"
    )


def find_owner(url):
    match = re.search(r"github\.com[:/]" + GITHUB_NAME + "$", url)
    if not match:
        raise SkillError("the remote is not on github.com")
    return match[1], match[2]


def choose_branch(push_url, wanted):
    """Add a number when the branch exists.

    A branch from an earlier try is not replaced: its pull request may have been
    read already, and must not change under the reader.
    """
    taken = {
        line.split("\t")[1].removeprefix("refs/heads/")
        for line in git(REPOSITORY, "ls-remote", "--heads", "--", push_url).splitlines()
    }
    branch = wanted
    number = 2
    while branch in taken:
        branch = f"{wanted}-{number}"
        number += 1
    return branch


def propose(works, base, push_remote, reason, signature):
    """Push the branch and return the command that opens the pull request."""
    changes = []
    problems = []
    for work in works:
        report = json.loads((work / "report.json").read_text())
        if not (work / "review.json").exists():
            raise SkillError(f"{report['skill']} has no review: run skills/review first")
        review = json.loads((work / "review.json").read_text())
        files = read_folder(work / "new")
        if not digest(files) == report["new_digest"] == review["new_digest"]:
            raise SkillError(f"{report['skill']} changed since the review")
        problems += [f"{report['skill']}: {text}" for text in find_problems(report, review)]
        changes.append((report, review, files))
    if problems and not reason:
        raise SkillError("a person must give a REASON for: " + ", ".join(problems))

    base_remote, _, base_branch = base.partition("/")
    url = git(REPOSITORY, "remote", "get-url", base_remote)
    push_url = git(REPOSITORY, "remote", "get-url", "--push", push_remote or base_remote)
    owner, name = find_owner(url)
    head, _ = find_owner(push_url)
    names = [report["skill"] for report, _, _ in changes]
    branch = choose_branch(
        push_url, f"chore/skills-{'-'.join(names)}-{changes[0][0]['commit'][:7]}"
    )

    # A new folder each time, so that a failed try can be repeated.
    clone = Path(tempfile.mkdtemp(prefix="dotfiles-", dir=works[0]))
    git(REPOSITORY, "clone", "--quiet", "--branch", base_branch, "--", url, str(clone))
    # A clone does not inherit the author that is set for this repository only.
    for key in ("user.name", "user.email"):
        value = git(REPOSITORY, "config", "--default", "", "--get", key)
        if value:
            git(clone, "config", key, value)
    git(clone, "switch", "--quiet", "--no-track", "--create", branch)

    sections = []
    for report, review, files in changes:
        before = replace_skill(clone, report, files)
        sections.append(describe_change(report, review, before))
    if reason:
        sections.append(f"## Reason for the exception\n\n{', '.join(problems)}\n\n{reason}\n")
    if signature:
        sections.append(f"🤖 {signature}\n")

    # Without --force, the ignore rules of this user would drop files silently.
    git(clone, "add", "--all", "--force")
    if not git(clone, "status", "--porcelain"):
        raise SkillError("nothing changed")
    title = f"chore(skills): update {' and '.join(names)}"
    commits = "\n".join(f"{r['skill']}: {r['repository']} {r['commit']}" for r, _, _ in changes)
    git(clone, "commit", "--quiet", "--message", f"{title}\n\nCopied from upstream unchanged:\n{commits}")
    for report, _, _ in changes:
        committed = read_commit(clone, "HEAD", f"dot_agents/skills/{report['skill']}")
        if digest(committed) != report["new_digest"]:
            raise SkillError(f"git stored {report['skill']} differently from the reviewed files")
    git(clone, "push", "--quiet", push_url, f"HEAD:refs/heads/{branch}")

    body = works[0] / "pull-request.md"
    body.write_text("\n".join(sections))
    command = [
        "gh", "pr", "create", "-R", f"{owner}/{name}", "--base", base_branch,
        "--head", f"{head}:{branch}", "--web", "--title", title,
    ]  # fmt: skip
    return f"pbcopy < {shlex.quote(str(body))} && {shlex.join(command)}"
