# Next Steps

Your Forge project is ready. The next step is mandatory: run `/forge-bootstrap` to configure your project interactively.

## Step 1: Configure your project (required)

Run `/forge-bootstrap` now. It will ask you:

- Which language the AI should communicate with you in
- Which language project documentation should be written in (defaults to English)
- Whether you prefer a business or creative working style
- Your name and how you want to be addressed
- Your stack configuration (or migrate an existing project)

This step is required before any work begins — it sets up language preferences, communication style, and project bindings.

## Step 2: Start creating

After configuration, tell the AI agent what you want to build. Describe your idea in your own words — a website, a game, a blog, a tool — and the system will set everything up and start creating with you.

## Alternative: Bring your existing project

If you already have a project elsewhere and want to move it into Forge, tell the AI agent:

> I want to bring my existing project into Forge.

The system will guide you through the process — it detects your project type, migrates the code (including `.env` and git-ignored files), optionally transfers git history, and verifies the build.

The fixed branch model is described in `packages/forge/docs/branch-model.md` in the Forge package — branches, sessions, integration, releases, and outbound rules.

## Adopt the fixed branch model

This repository is not on the fixed branch model yet. To adopt it, run by hand:

```sh
git add -A && git commit -m "chore: scaffold lingua-live with Forge"
pnpm exec forge flow.install
```
