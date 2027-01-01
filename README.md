<p align="center">
  <img src="assets/logo.webp" alt="oss-scout logo" width="420" />
</p>

# oss-scout

A lightweight CLI and reusable **Agent Skill** for contributing to large open-source repositories without generating noise for maintainers.

> **Status: Early / Dogfooding** — We are actively using `oss-scout` on real repos (`huggingface/transformers`, `huggingface/kernels`, `fla-org/flash-linear-attention`, `linkedin/Liger-Kernel`, `huggingface/peft`, `huggingface/diffusers`) and cross-checking every verdict manually to calibrate its heuristics. Treat verdicts as a fast first filter, never a substitute for reading the thread yourself.

## Why this exists

Generic "find a `good first issue` and open a PR" advice breaks down on busy open-source repos:
- Issues with **0 comments** often already have an open PR linked via GitHub's timeline.
- Issue authors frequently write *"I have a fix on my fork, waiting for maintainer approval"* at the bottom of the issue body — opening a PR snipes their work.
- Adjacent upstream repos or open architecture PRs (e.g., `Liger-Kernel`, `FLA`, `torchtitan`, FlexAttention) often already cover what looks missing in the target repo.
- Repo governance rules vary sharply (vouch lists that auto-close PRs, `/triage approved` gates, and **opposite** AI-disclosure policies — some repos require disclosure while others explicitly forbid AI notices/trailers).

## Requirements

- Python 3.10+
- Authenticated [GitHub CLI (`gh`)](https://cli.github.com/) (`gh auth status`)

## Install

```bash
git clone https://github.com/gan3sh500/oss-scout.git
cd oss-scout
pip install -e ".[dev]"
```

## What Maintainer Alignment Actually Looks Like

`oss-scout` gathers signals so **you** can apply engineering judgment — no tool can make that call for you. Before writing code, check four things:

1. **Architecture fit**: Does this belong *inside* this repo, or in a companion repo? (For example, `transformers` keeps core modeling pure PyTorch and routes custom GPU kernels through `kernels-community`; small variants often belong inside an existing module rather than a brand-new package.)
2. **Roadmap & velocity fit**: Does this match what maintainers are actively shipping *now* (`roadmap` + `pulse`), or does it fight an explicit policy or deprecation (e.g., a repo dropping FP16-only fixes or migrating away from a legacy flag)?
3. **Pull vs. push**: The highest-signal contributions respond to **pull** — a maintainer asking for help on a PR review, a broken public API with a minimal repro, or an unblocked bug with zero PRs — rather than unsolicited **push** (speculative refactors or isolated micro-optimizations without real end-to-end impact).
4. **Maintenance cost vs. user value**: Every line merged is code maintainers own forever. Ask honestly: *"If I were on call for CI in this repo, would I happily own this diff?"*

## Commands

```bash
# 0. Take the 5-question interactive quiz to learn what maintainer alignment looks like
oss-scout quiz
oss-scout quiz --repo fla-org/flash-linear-attention

# 1. Run an interactive pre-PR readiness check grounded in a live repo (+ optional issue)
oss-scout readiness fla-org/flash-linear-attention --issue 2457

# 2. Inspect repo governance (vouch gate, issue-first policy, AI-disclosure policy, PR checklist)
oss-scout governance huggingface/kernels
oss-scout governance fla-org/flash-linear-attention

# 3. Check roadmaps, open milestones, and active RFC / tracking issues
oss-scout roadmap fla-org/flash-linear-attention

# 4. See what maintainers actually merge fast (last 25 merged PRs)
oss-scout pulse fla-org/flash-linear-attention --limit 25

# 5. Run the 4-layer redundancy & self-claim check on one issue
oss-scout check-issue fla-org/flash-linear-attention 2459

# 6. Scan recent open issues for genuinely unclaimed bugs (no linked PRs, no self-claims)
oss-scout scan huggingface/peft --limit 25 --json
```

All commands accept `--json` for structured output in AI coding agents.

## Agent Skill

The reusable skill lives in [`skills/oss-scout/SKILL.md`](skills/oss-scout/SKILL.md), paired with a living [`skills/oss-scout/LEARNINGS.md`](skills/oss-scout/LEARNINGS.md) that records verified repo quirks and false positives as we dogfood it.
