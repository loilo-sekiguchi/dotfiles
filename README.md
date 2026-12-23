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
The `skills` CLI is not used: it writes straight into the directory that running agents read, and it
does not show what changed.

```bash
$ make skills/outdated                 # compare the recorded commits with upstream
$ make skills/verify                   # compare the copies here with the recorded commits
$ make skills/inspect SKILL=grilling   # fetch an update into a temporary directory and inspect it
```

`skills/inspect` takes the newest commit that has been on the default branch for 7 days, or `COMMIT`.
A new skill also needs `REPOSITORY` and `SKILL_PATH`. `FRESH=1` inspects every file as if it were new.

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
