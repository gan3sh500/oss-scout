---
name: oss-scout
description: Pre-contribution scouting workflow for large open-source repos. Checks governance/vouch/AI policies, maintainer merge priorities, 4-layer redundancy (timeline PRs, self-claims, adjacent repos, branches), and honest impact gates before writing code or opening issues/PRs.
---

# OSS Scout Skill

Use `oss-scout` (and manual cross-checks) **before writing any code or opening any issue/PR** in a large open-source repository. The goal is high-signal, mergeable contributions with zero maintainer noise.

> **Self-Improvement & Judgment Rule:**
> 1. Always read `skills/oss-scout/LEARNINGS.md` before scouting a repo.
> 2. **`oss-scout` is a signal gatherer, not a decision-maker.** Always present the governance, roadmap, pulse, and redundancy evidence clearly so the engineer can exercise their own judgment.
> 3. Never trust automated `GREEN` verdicts blindly — manually cross-check the thread, adjacent upstream repos, and active branches, and append any false positive or new repo quirk to `skills/oss-scout/LEARNINGS.md`.

## First: Teach & Test Maintainer Alignment (Interactive)

If the user is new to a repo (or hasn't established alignment yet), **don't just dump a checklist — quiz and teach them**:
- Suggest `oss-scout quiz --repo <owner/repo>` (a 5-question interactive diagnostic built from real OSS traps) or walk them through 3–4 short alignment questions directly in chat before coding:
  1. **Architecture Fit**: Does the change belong in this repo or in a companion repo/module? (Explain why core repos keep boundaries clean.)
  2. **Roadmap & Policy Fit**: Does it align with `oss-scout roadmap` (milestones, RFCs) and explicit "won't fix" / deprecation policies — or is it swimming upstream?
  3. **Pull vs. Push**: Is there real maintainer/user pull (an explicit review request, broken public API, failing edge case) rather than an unsolicited speculative change?
  4. **Maintenance Cost vs. User Value**: If you were on call for CI in this repo, would you happily own this diff long-term?
- Before opening any PR/issue, run `oss-scout readiness <owner/repo> [--issue N]` (or ask those 4 readiness questions explicitly) so the engineer makes an informed judgment call.

## Mandatory 5-Step Pre-Contribution Workflow

### 1. Check Governance & Policies First
```bash
oss-scout governance <owner/repo> --json
```
Verify:
- **Vouch / Triage / Blacklist gate**: Does the repo auto-close non-vouched PRs (`.github/VOUCHED.td`), require `/triage approved`, or enforce a **review-blacklist / warning policy** (e.g., FLA's `#2216` FP16/non-real-problem blacklist where repeat warnings get your account permanently auto-closed)? Read every line under `Hard rules / decline & blacklist policies` and make sure your PR **never** violates them.
- **AI-disclosure policy**: Never assume! Some repos explicitly expect AI disclosure; others (e.g., `fla-org/flash-linear-attention` `AGENTS.md`) explicitly **forbid** AI/assistant notices and `Co-Authored-By` trailers in commits/PRs. Follow the repo's exact rule.
- **Required PR evidence**: Check `.github/pull_request_template.md` for mandatory sections (e.g., same-hardware before/after benchmarks, dependent tests, size limits) and "won't fix" policies.

### 2. Scan Roadmaps, RFCs & Maintainer Merge Pulse
```bash
oss-scout roadmap <owner/repo> --json
oss-scout pulse <owner/repo> --limit 25 --json
```
Look at both **stated priorities** (`ROADMAP.md`, open milestones, active RFC/tracking issues) and **revealed priorities** (what actually merged in the last 2–7 days):
- Fast-merging categories (e.g., surgical masking/OOB fixes, specific backend perf PRs) vs. stalled categories.
- **Pull-signal pattern**: When proposing a new module/kernel in a companion repo (e.g., `kernels-community`), check if a maintainer already requested it in a downstream PR/issue (`transformers`) and reference that exact thread.

### 3. Run the 4-Layer Redundancy Check
```bash
oss-scout check-issue <owner/repo> <issue_number> --json
# Or shortlist candidates:
oss-scout scan <owner/repo> --limit 25 --json
```
Always cross-check all 4 layers manually before coding:
1. **Timeline API**: Check `cross-referenced` open/closed PRs (0-comment issues frequently already have an open PR).
2. **Self-claims in body & comments**: Check the *bottom* of issue bodies and comments for *"I have a fix on my fork / I'll open the PR once approved"*. Never snipe another contributor's issue.
3. **Adjacent upstream repos & open PRs**: Search sibling/upstream libraries (e.g., `Liger-Kernel`, `FLA`, `torchtitan`, `finegrained-kernels`, PyTorch core, open FlexAttention PRs) — don't rebuild something already solved upstream.
4. **Source-of-truth & sibling backends**: Check for generated files (`modular_*.py`), sibling backends (`triton_ascend`, `rocm`), and active branches.

### 4. Apply the Honest Impact & Reachability Gate (Be Willing to Kill Work Early)
- **Bug fixes**: Must have a minimal reproduction on `main` using **realistic, reachable inputs** (not impossible diverged synthetic values like `1e37` canceling `-1e37` — kernel repos reject hot-path guards for unreachable diverged states), a surgical diff touching the root cause, and a regression test that fails before and passes after. Prefer public-API bugs over obscure internal-only issues.
- **Performance / kernel PRs**:
  - Benchmark **real end-to-end** (not just isolated micro-ops) and compare against **`torch.compile`** (not just eager).
  - Verify **all modes** (inference, training fwd+bwd, `torch.compile(fullgraph=True)`) and edge cases (`S=0`, `L=1`, non-tile-aligned lengths, non-contiguous strides).
  - If E2E speedup against `torch.compile` is marginal (<10–15%) with no major VRAM win, **do not open the PR**.

### 5. Zero-Noise Submission Etiquette
- Keep issue/PR descriptions concise and written in plain English.
- Clean up noisy intermediate comments.
- Cap open unreviewed issues per repo (avoid opening multiple issues in the same org at once before receiving feedback).
- On repos with `gh pr edit` issues (e.g., classic Projects in FLA), update PR bodies via `gh api -X PATCH`.
