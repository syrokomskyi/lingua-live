# lingua-live

A TypeScript TurboRepo workshop powered by the Werkstatt engine.

## Prerequisites

- Node.js 24+
- pnpm 10+
- jq (for pre-user-prompt hook)
- On Windows: Git Bash or WSL (for shell scripts)

## Setup

### 1. Configure npm token

Edit `.npmrc` and replace `YOUR_NPM_TOKEN` with a valid npm read token.

### 2. Install dependencies

```sh
pnpm install
```

### 3. Install git guards (recommended)

Git guards prevent AI agents from running destructive git commands (`git stash`, `git reset --hard`, `git checkout --`, `git restore`, `git clean -f`):

```sh
bash scripts/setup-git-guards.sh
```

This installs a shell function into your shell profile (`~/.zshenv` for zsh, `~/.bashrc` for bash/Git Bash). Restart your shell or run `source scripts/git-guard.sh`.

> **Windows**: Git guards require Git Bash (included with Git for Windows). Run `bash scripts/setup-git-guards.sh` from Git Bash. If bash is not in PATH, the pre-user-prompt hook wrapper prints a one-time warning. Install `jq` via `winget install jqlang.jq` or `choco install jq`.

### 4. Verify the workshop

```sh
pnpm exec forge doctor
```

## Stack

- Engine: @warpgogol/forge
- Plugin: @warpgogol/forge-typescript
- Stack profile: typescript
- Skills: <!-- forge:skills-count -->41 skills (34 fo + 4 shared + 3 meta)<!-- /forge:skills-count --> (rendered by `forge skill.doc-sync`)
