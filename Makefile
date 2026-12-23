.PHONY: link gh git/ignore mac mise skills/inspect skills/review skills/propose skills/verify skills/outdated skills/test skills/test-reviewer vscode vscode/dump vscode/extensions brew brew/dump

DIR=$(dir $(realpath $(firstword $(MAKEFILE_LIST))))

AGENT_SKILLS=$(DIR)dot_agents/skills

# Claude Code reads no shared location, so it needs one link per skill. "ln -sfn"
# alone is not enough: when the destination is a real directory, it creates the
# link inside that directory and the old copy stays in use.
link:
	chezmoi apply --mode symlink
	@mkdir -p $(HOME)/.agents $(HOME)/.claude/skills
	@set -e; \
	link_directory() { \
		if [ -e "$$2" ] && [ ! -L "$$2" ]; then \
			echo "$$2 is not a symlink. Move it away, then run make link again." >&2; \
			return 1; \
		fi; \
		ln -sfn "$$1" "$$2"; \
	}; \
	link_directory $(AGENT_SKILLS) $(HOME)/.agents/skills; \
	for skill in $(wildcard $(AGENT_SKILLS)/*); do \
		link_directory $$skill $(HOME)/.claude/skills/$${skill##*/}; \
	done

GH_EXTENSIONS=$(wildcard $(DIR)gh-extensions/gh-*)

gh:
	@for ext in $(GH_EXTENSIONS); do \
		gh extension remove $${ext##*/} >/dev/null 2>&1 || true; \
		(cd $$ext && gh extension install .) || exit 1; \
	done

git/ignore:
	@$(DIR)gitignore/generate

mac:
	@$(DIR)mac/setup

mise:
	mise up -y
	mise prune -y
	mise reshim

THIRD_PARTY_SKILLS_DIR=$(DIR)third-party-skills
THIRD_PARTY_SKILLS=python3 -B $(THIRD_PARTY_SKILLS_DIR)/manage.py

# These values can be copied from a web page. Written as $(NAME) in a recipe, a
# value could run commands in make or in the shell, so recipes read the copies.
unexport SKILL COMMIT REPOSITORY SKILL_PATH FRESH WORK BASE PUSH_REMOTE REASON SIGNATURE
export INPUT_SKILL := $(value SKILL)
export INPUT_COMMIT := $(value COMMIT)
export INPUT_REPOSITORY := $(value REPOSITORY)
export INPUT_SKILL_PATH := $(value SKILL_PATH)
export INPUT_FRESH := $(value FRESH)
export INPUT_WORK := $(value WORK)
export INPUT_BASE := $(value BASE)
export INPUT_PUSH_REMOTE := $(value PUSH_REMOTE)
export INPUT_REASON := $(value REASON)
export INPUT_SIGNATURE := $(value SIGNATURE)

skills/inspect:
	@$(THIRD_PARTY_SKILLS) inspect "$$INPUT_SKILL" --commit="$$INPUT_COMMIT" \
		--repository="$$INPUT_REPOSITORY" --path="$$INPUT_SKILL_PATH" $${INPUT_FRESH:+--fresh}

skills/review:
	@$(THIRD_PARTY_SKILLS) review "$$INPUT_WORK"

# Set REASON to propose a skill that was stopped or not passed by the review.
skills/propose:
	@$(THIRD_PARTY_SKILLS) propose $$INPUT_WORK --base="$${INPUT_BASE:-origin/main}" \
		--push-remote="$$INPUT_PUSH_REMOTE" --reason="$$INPUT_REASON" \
		--signature="$$INPUT_SIGNATURE"

skills/verify:
	@$(THIRD_PARTY_SKILLS) verify

skills/outdated:
	@$(THIRD_PARTY_SKILLS) outdated

skills/test:
	@python3 -B -m unittest discover -s $(THIRD_PARTY_SKILLS_DIR)

# Kept apart from skills/test because it calls Claude with the current login.
skills/test-reviewer:
	@python3 -B $(DIR)third-party-skills/check_reviewer.py

VSCODE_CONFIG_DIR=${HOME}/Library/Application\ Support/Code/User
VSCODE_CONFIG_FILES=settings.json keybindings.json snippets

vscode: vscode/extensions
	$(foreach config,$(VSCODE_CONFIG_FILES),ln -nis $(DIR)vscode/$(config) $(VSCODE_CONFIG_DIR)/$(config);)

vscode/dump:
	code --list-extensions > $(DIR)vscode/extensions.txt

vscode/extensions:
	@while read -r line; do \
		code --install-extension $$line; \
	done < $(DIR)vscode/extensions.txt

brew:
	which brew || bash -c "$$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/master/install.sh)"
	brew update
	brew bundle install

brew/dump:
	brew bundle dump --force --brews --casks --taps
