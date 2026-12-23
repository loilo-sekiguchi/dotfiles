# dotfiles

Managed by [chezmoi](https://www.chezmoi.io/)

## Install

### macOS

```bash
$ brew install chezmoi
$ chezmoi init --apply --mode symlink --verbose takkyuuplayer
```

## Coding agents

`dot_agents/` is the single source shared by Claude Code and Codex, third-party skills included.
`AGENTS.md` lands on `~/.agents/AGENTS.md` and is symlinked from `~/.claude/CLAUDE.md` and
`~/.codex/AGENTS.md` by chezmoi. `skills/` is left to `make link`, which links it into every
directory an agent scans for user-level skills:

```bash
$ make link
```

- `~/.agents/skills` : one link to the whole directory, which Codex reads
- `~/.claude/skills/<skill>` : one link per skill, the only user-level location Claude Code reads

`make link` stops when a real directory is in the way, because linking over it would leave the old
copy in use. Move that directory away and run it again.

### Third-party skills

Skills maintained outside this repository live under `dot_agents/skills/` like the handwritten ones.
`third-party-skills/sources.json` records the repository, path and commit each one was copied from.
The copies are never edited here.

The upstream of a skill can be taken over after it was trusted once. Installing and updating therefore
take the same path, and nothing is updated on a schedule. Ask an agent to use the
`update-third-party-skill` skill, or run the steps by hand:

```bash
$ make skills/outdated                 # compare the recorded commits with upstream
$ make skills/inspect SKILL=grilling   # fetch into a temporary directory and inspect with fixed rules
$ make skills/review WORK=<dir>        # review with a Claude process that has no tools
$ make skills/propose WORK=<dir>       # commit in a temporary clone, push, and print the PR command
$ make skills/verify                   # compare the copies here with the recorded commits
```

1. `inspect` takes the newest commit that has been on the default branch for 7 days, or `COMMIT`. A new
   skill also needs `REPOSITORY` and `SKILL_PATH`. `FRESH=1` treats every file as new. It prints
   `<dir>`, which holds the fetched files.
2. `inspect` reports two kinds of findings. "stopped" is for hidden characters, encoded text, symlinks
   that leave the folder, binary files, git control files and commits that have not waited 7 days.
   "must be read" is for scripts, addresses, commands, settings and frontmatter.
3. `review` counts everything except a well-formed "no problem" as not passed.
4. `propose` needs a `REASON` from you when something was stopped or not passed. Set `PUSH_REMOTE` when
   you cannot push to `origin`.
5. You read the diff in the pull request and decide. The skill reaches this machine only through
   `git pull` after the merge. Run `make link` after that when the skill is new: Claude Code reads one
   link per skill, so it does not see a new one without it.

Do not check out the branch of such a pull request in the running checkout. Its working tree is what
every session loads. Do not let a normal session read the fetched files or the diff either: it has
tools, so instructions hidden in the text could act through it.

`make skills/test` tests the scripts. `make skills/test-reviewer` tests the reviewer with sample
attacks and uses your Claude login.

### Plugins, MCP servers and command-line tools

- Claude Code plugins come only from the official marketplace, `claude-plugins-official`.
- Codex plugins come only from OpenAI. Remove others under Plugins in the ChatGPT desktop app. The
  built-in `skill-installer` is not used, because it skips the inspection above.
- `~/.codex/config.toml` is not managed here: Codex and its app write to it themselves.
- Agents do not install or update any of these on their own (`dot_agents/AGENTS.md`).
- `cosense`, which the skill of the same name runs, is pinned in `dot_config/mise/`. To update it, change
  the version in `config.toml`, run `mise lock --global`, and commit the lock files. chezmoi skips
  `.mise/` because of its name, and that is intended: mise follows the link of `mise.lock` and
  [reads `.mise/` next to the real file](https://mise.jdx.dev/dev-tools/mise-lock.html#global-lockfiles).

### Limits set in Claude Code

`dot_claude/settings.json` asks before a file tool changes a skill, and stops the shell commands that a
skill can run while it loads (`disableSkillShellExecution`).

### Accepted risks

These are known and left as they are:

- The official marketplace cannot be pinned to a commit, and its plugins update automatically.
- `security-guidance` runs `pip install claude-agent-sdk` without a version when its venv is missing.
- A plugin that is distributed to the account from outside this repository can add hooks or MCP servers
  later. Those run outside the sandbox.
- Outgoing traffic has no allowlist, and `enableWeakerNetworkIsolation` stays on. Listing `gh` in
  `excludedCommands` instead would let it read `~/.ssh` and other credentials.
- The code of the `cosense` package is not reviewed, and the CLI can read its own credentials.
- The question before a skill changes does not cover Bash. In auto mode, a shell command can write to
  the skill directories without a prompt.
- A fetched skill can talk the AI review into "no problem", and can influence the short descriptions
  in its findings. Neither replaces reading the diff.

### Repository-specific agent overrides

`dot_agents/overrides/` contains optional, reusable instructions that no agent reads on its own.
Copy an override into a repository only when it is needed:

```bash
$ cp ~/.agents/overrides/Onboarding.md /path/to/repository/AGENTS.override.md
```

Add repository-specific instructions to the copied `AGENTS.override.md`. If an improvement is useful
across multiple repositories, apply it to `overrides/Onboarding.md` as well.

## gitignore

`dot_config/git/ignore` is generated — do not edit it directly. Its sources are the manifests
under `gitignore/`:

- `github` : paths under [github/gitignore](https://github.com/github/gitignore), without the `.gitignore` suffix
- `gitignore.io` : template names that github/gitignore does not carry
- `local` : patterns no upstream template covers, emitted verbatim

Regenerate after editing a manifest with:

```bash
$ make git/ignore
```

## gh extensions

`gh-extensions/gh-*` are local [gh](https://cli.github.com/) extensions. Install (symlink) them with:

```bash
$ make gh
```

- `gh merge-ready` : squash-merges Dependabot PRs whose checks have passed or that have no checks. See `gh merge-ready --help`.

## macOS security

`make mac` applies basic security settings in case the Mac is lost or left unattended:
the firewall and locking the screen when idle (`MAC_IDLE_LOCK_MINUTES`, 3 by default).
FileVault and Find My Mac cannot be turned on by a script, so it only checks them and
opens System Settings when they are off. It exits non-zero while any item is not satisfied.

```bash
$ make mac
```
