#!/usr/bin/env python3
"""Fetch, inspect, review and verify the third-party skills in dot_agents/skills.

Everything printed here may be read by an agent that can run tools, so the
output never contains text from a fetched skill, only filtered names.
"""

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import upstream
from inspection import BLOCK, READ, Finding, inspect
from propose import propose
from review import NO_PROBLEM, describe_review, review
from skill_files import SkillError, changed_paths, digest, read_folder, safe_name, write_folder

HERE = Path(__file__).resolve().parent
SOURCES = HERE / "sources.json"
SKILLS = HERE.parent / "dot_agents" / "skills"

SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SHOWN_PER_CATEGORY = 10
STOPPED = 3


def read_sources():
    return json.loads(SOURCES.read_text())


def find_source(name, repository, path):
    if not SKILL_NAME.fullmatch(name):
        raise SkillError("a skill name uses only a-z, 0-9 and -")
    source = read_sources().get(name)
    if source is None:
        if not repository or not path:
            raise SkillError("a new skill needs REPOSITORY and SKILL_PATH")
        if (SKILLS / name).exists():
            raise SkillError("a skill with this name exists, but it is not third-party")
        return {"repository": repository, "path": path.strip("/")}
    if repository or path:
        raise SkillError("sources.json already has the repository and path of this skill")
    return source


def check_wait(repository, commit):
    """Choose the commit when none is given, and check how long it waited."""
    try:
        waited_commit = upstream.read_waited_commit(repository)
        commit = commit or waited_commit
        waited = upstream.has_waited(repository, commit, waited_commit)
    except SkillError as error:
        if not commit:
            raise
        print(f"wait check: {error}")
        waited = False
    return commit, waited


def inspect_skill(options):
    source = find_source(options.skill, options.repository, options.path)
    if options.commit:
        upstream.check_commit(options.commit)
    commit, waited = check_wait(source["repository"], options.commit)
    new = upstream.fetch_skill(source["repository"], source["path"], commit)
    current = read_folder(SKILLS / options.skill)
    old = {} if options.fresh else current
    findings = inspect(old, new)
    if not waited:
        findings.insert(0, Finding(BLOCK, "too-recent", "SKILL.md"))

    work = Path(tempfile.mkdtemp(prefix=f"skill-{options.skill}-"))
    write_folder(old, work / "old")
    write_folder(new, work / "new")
    report = {
        "skill": options.skill,
        "repository": source["repository"],
        "path": source["path"],
        "commit": commit,
        "fresh": options.fresh,
        "current_digest": digest(current),
        "old_digest": digest(old),
        "new_digest": digest(new),
        "changes": dict(Counter(changed_paths(old, new).values())),
        "findings": [asdict(finding) for finding in findings],
    }
    (work / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(describe_report(report))
    print(f"work: {work}")
    return STOPPED if any(finding.level == BLOCK for finding in findings) else 0


def describe_report(report):
    changes = report["changes"]
    lines = [
        f"skill: {report['skill']}",
        f"commit: {report['commit']}",
        "compared with: " + ("nothing" if report["fresh"] else "the current copy"),
        "files: " + ", ".join(f"{changes.get(k, 0)} {k}" for k in ("added", "changed", "removed")),
    ]
    for level, title in ((BLOCK, "stopped"), (READ, "must be read")):
        findings = [finding for finding in report["findings"] if finding["level"] == level]
        lines.append(f"{title}: {len(findings)}")
        for category, count in sorted(Counter(f["category"] for f in findings).items()):
            lines.append(f"  {category}: {count}")
            same = [finding for finding in findings if finding["category"] == category]
            for finding in same[:SHOWN_PER_CATEGORY]:
                place = f"{finding['file']}:{finding['line']}".removesuffix(":0")
                lines.append(f"    {place} {finding['note']}".rstrip())
            if count > SHOWN_PER_CATEGORY:
                lines.append(f"    and {count - SHOWN_PER_CATEGORY} more")
    return "\n".join(lines)


def review_skill(options):
    report = json.loads((options.work / "report.json").read_text())
    old = read_folder(options.work / "old")
    new = read_folder(options.work / "new")
    if digest(old) != report["old_digest"] or digest(new) != report["new_digest"]:
        raise SkillError("the files changed since the inspection")
    result = review(report["skill"], old, new)
    result["new_digest"] = report["new_digest"]
    (options.work / "review.json").write_text(json.dumps(result, indent=2) + "\n")
    print(describe_review(result))
    return 0 if result["status"] == NO_PROBLEM else STOPPED


def propose_skills(options):
    command = propose(
        options.work,
        options.base,
        options.push_remote,
        options.reason,
        options.signature,
        describe_report,
    )
    print(command)
    return 0


def verify(options):
    failed = False
    for name, source in read_sources().items():
        recorded = upstream.fetch_skill(source["repository"], source["path"], source["commit"])
        changes = changed_paths(recorded, read_folder(SKILLS / name))
        print(f"{name}: {'different' if changes else 'same'} as {source['commit'][:12]}")
        for path, change in changes.items():
            print(f"  {change}: {safe_name(path)}")
        failed = failed or bool(changes)
    return 1 if failed else 0


def outdated(options):
    for name, source in read_sources().items():
        _, commit = upstream.read_default_branch(source["repository"])
        if commit == source["commit"]:
            print(f"{name}: no new commit")
        else:
            print(f"{name}: recorded {source['commit'][:12]}, upstream {commit[:12]}")
    return 0


def read_options():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("inspect")
    command.add_argument("skill")
    command.add_argument("--commit", default="")
    command.add_argument("--repository", default="")
    command.add_argument("--path", default="")
    command.add_argument("--fresh", action="store_true")
    command.set_defaults(run=inspect_skill)

    command = commands.add_parser("review")
    command.add_argument("work", type=Path)
    command.set_defaults(run=review_skill)

    command = commands.add_parser("propose")
    command.add_argument("work", type=Path, nargs="+")
    command.add_argument("--base", default="origin/main")
    command.add_argument("--push-remote", default="")
    command.add_argument("--reason", default="")
    command.add_argument("--signature", default="")
    command.set_defaults(run=propose_skills)

    commands.add_parser("verify").set_defaults(run=verify)
    commands.add_parser("outdated").set_defaults(run=outdated)
    return parser.parse_args()


def main():
    options = read_options()
    try:
        return options.run(options)
    except SkillError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
