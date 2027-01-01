# OSS Scout Learnings (Verified Repo Quirks & Calibration Log)

Append every new repo policy, false positive, or calibration insight discovered while manually cross-checking `oss-scout`.

## Verified Repo Policies (2026-12-31)

- **`huggingface/kernels` & `huggingface/kernels-community`**:
  - Uses `.github/VOUCHED.td` vouch gate — PRs from non-vouched contributors are auto-closed. Always open a concise issue first and wait for maintainer approval.
  - Fastest vouch/pull path: reference an explicit maintainer request on a `huggingface/transformers` PR/issue (e.g., `kernels-community#1449` referencing `transformers#52248`, `kernels-community#1462` referencing `transformers#40170`).
  - Keep descriptions concise and in plain English; fill out LLM disclosure honestly.
- **`huggingface/transformers`**:
  - Many models generate `modeling_*.py` from `modular_*.py` — always edit `modular_*.py` and regenerate.
  - Respect pure-PyTorch vs. Hub-kernel boundaries (`@use_kernel_forward_from_hub` / `kernels-community`).
  - Check open PRs even when issues look empty (e.g., `FlexAttention` PR `#51421` already covered Inkling-2 relative attention; 0-comment bug issues like `#52518`, `#52358`, `#52297` already had same-day open PRs in their timeline).
- **`huggingface/peft`, `huggingface/diffusers`, `huggingface/trl`**:
  - Most recent open bug issues are filed by contributors who already have a fix ready on their fork and are waiting for `/peft-triage approved` or maintainer confirmation. Always read the bottom of the issue body before assuming an issue is unclaimed.
- **`fla-org/flash-linear-attention`**:
  - No vouch gate; merges 6–10 PRs/day (surgical masking/OOB fixes and GDN/KDA perf PRs merge in 1–2 days).
  - **`AGENTS.md` explicitly forbids** AI/assistant identities in branch names, commit messages, PR titles/bodies, or `Co-Authored-By` trailers.
  - **PR template requires** same-hardware before/after benchmark numbers (dense + varlen) even for neutral kernel bug fixes.
  - **Policy `#2216`**: Declines FP16-only numerical fixes.
  - Audit sibling backends (`backends/triton_ascend/`) when patching shared ops (`fla/ops/common/`, `fla/ops/gated_delta_rule/`).
  - `gh pr edit` fails due to classic Projects; use `gh api -X PATCH repos/fla-org/flash-linear-attention/pulls/<N>`.
- **`linkedin/Liger-Kernel`**:
  - Check here before building fused LLM/RL loss or norm kernels (already includes `LigerMHC`, `LigerFusedLinearGRPOLoss`, `LigerFusedLinearCrossEntropy`, `LigerRMSNorm`, etc.).
- **`pytorch/torchtitan`**:
  - Already owns distributed Triton symmetric-MM Muon kernels (`DistMuon` + FlexShard).
- **`pytorch/ao`** (`torchao`):
  - **IN MAINTENANCE MODE** (announced in `README.md` and confirmed by maintainer `jerryzh168` on `#4614`, 2026-12-22): minimizing new features, consolidating primitives into `torch` and workflows into `torchtitan`; maintainers explicitly ask contributors *not* to fix bugs unless they hit them in their own project. Meta CLA required.
- **`sgl-project/sglang`**:
  - Very fast median merge time (~2.2 h), no vouch gate, **but maintainers are currently overloaded on CI & review bandwidth** and actively closing bulk static-scan / speculative defensive PRs (`#55768` comment by `BBuf`, 2026-12-23): only submit focused PRs tied to real serving issues with concrete reproductions.
  - **`AGENTS.md` test policy**: Defaults to **no new committed unit test file per PR** — verify with existing registered tests, `/rerun-test`, or a throwaway script outside the repo; never add fake `sys.modules` stubs or accelerator-specific logic in CPU CI.
  - Most recent 0-comment `[Bug]` issues already have an open PR opened immediately by the reporter (22/25 checked had open linked PRs in timeline). Also check whether older `good first issue` bugs are already fixed on `main` (e.g., `#7433` Kimi-VL already migrated to `VisionAttention`).

## Known Heuristic Limitations (Manual Cross-Check Required)

1. `oss-scout scan` only checks the target repo — it does **not** automatically search adjacent repos (`Liger-Kernel`, `FLA`, `torchtitan`, `finegrained-kernels`) or unlinked PRs whose title doesn't cross-reference the issue. Always run `gh pr list --search <keywords>` manually.
2. Self-claim regexes catch common English phrasings but can miss subtle wording (e.g., *"plan to work on this next week"*) or false-positive on quotes. Always read the issue body & comments yourself before acting on a `GREEN` verdict.

## Dogfooding Calibration Log

- **2026-12-31 (`huggingface/kernels-community`)**:
  1. `Issue-first` returned `no` despite `Vouch-gated: YES` because the PR template uses *"before submitting a PR"* — updated `vouch_gated` to imply `issue_first` and added broader phrases.
  2. `pulse` classified 13/20 PRs as `other` because `kernels-community` uses `<kernel>: <verb>` titles (`finegrained-fp8: fix ...`, `mamba-ssm: skip ...`) — updated `classify_pr_title` to strip leading `<scope>:` prefixes.
  3. `scan` surfaced `#1462` (`gpt-oss-triton-kernels: add MoE weight gradient`) as `GREEN` because `FEATURE_TITLE_RE` only matched `^add ` without `<scope>:` and missed *"started working on"* / *"proposed implementation roadmap"* — fixed both regexes.
- **2026-12-31 (`fla-org/flash-linear-attention#2459` / PR `#2465`)**:
  - **Reachability policy**: FLA rejects hot-path kernel guards for bugs that only trigger on already-diverged synthetic magnitudes (e.g., `#2459` used `g = -1e37, dt_bias = 1e37` canceling out). Added `detect_synthetic_repro()` to `oss-scout check-issue` (downgrading such issues to `YELLOW` with a reachability warning) and added Question #6 (`synthetic_reachability`) to `oss-scout quiz`.
- **2026-12-31 (`fla-org/flash-linear-attention#2267` / `#2251` & blacklist policy)**:
  - **Review blacklist policy**: FLA explicitly warns and then blacklists accounts that submit PRs violating `#2216` / non-real-problem rules (saw `#2332` and `#2133` auto-closed for this). Added `has_blacklist_policy` + `extract_hard_rules()` to `oss-scout governance`.
  - **Unlinked open PRs**: `#2251` was opened *before* `#2267`, so it never appeared in `#2267`'s timeline. Added `extract_title_identifiers()` + open-PR matching to `oss-scout check-issue`.
- **2026-12-31 (`vllm-project/vllm#79367` & `#79457`)**:
  - `scan` marked both as `GREEN` even though commenters wrote *"I'd like to take this and send a fix"* (`#79367`) and *"I'd like to take this on... I'll prepare a fix"* (`#79457`). Added those claim phrases (`like to take this`, `take this on/up`, `pick this up`, `send a fix`, `I'll fix it`, `prepare a fix`) to `SELF_CLAIM_PATTERNS`.
  - Also added `docs/contributing/README.md` (vLLM) and `.github/PULL_REQUEST_TEMPLATE/default.md` (PyTorch) fallback paths to `governance`.
- **2026-12-31 (`sgl-project/sglang`)**:
  - Multi-tag roadmap issues (`[NPU] [Roadmap] ...`) slipped past `FEATURE_TITLE_RE` because it only stripped one prefix and didn't include `roadmap` — updated `FEATURE_TITLE_RE` to skip multiple non-`[Bug]` leading `[Tag]` prefixes and match `roadmap`/`feat`.
  - `#53215` returned `GREEN` because the commenter wrote *"prepared a patch..."* (past tense without *"I have"*) — added `prepared a (minimal )?(fix|patch)` to `SELF_CLAIM_PATTERNS`.
  - Note: GitHub search's `-linked:pr` only filters `Closes #N` keywords, NOT timeline cross-references — `oss-scout`'s timeline API check caught 10+ open PRs that `-linked:pr` missed.
- **2026-12-31 (`flashinfer-ai/flashinfer#11650` & `pytorch/ao`)**:
  - `flashinfer#11650` (title: `min_p_sampling_from_probs`) returned `GREEN` because the unlinked open PR `#10973` (from Dec 16, >100 PRs back) used the C++ kernel name `MinPSamplingFromProbKernel` from the issue body — upgraded `check-issue` to extract backticked body symbols (`extract_issue_identifiers`) and search all open PRs via `--search "id1 OR id2"`.
  - `pytorch/ao` is in **maintenance mode** (banner in `README.md` + `jerryzh168` on `#4614`) — upgraded `governance` to scan `README.md` for maintenance-mode / deprecation notices.
- **2026-12-31 (`allenai/OLMo-core#941` & `#685`)**:
  - `#941` returned `GREEN` even though it was **assigned to `AkshitaB`** (`assignees` was not fetched by `check-issue` or `scan`) — added `assignees` to both commands so assigned issues always downgrade to `YELLOW` and display `(assigned: ...)`.
  - `#685` returned `GREEN` because `"fix provided in a PR"` was in the issue **title**, not the body — `analyze_issue_data` and `scan` now run `detect_self_claims` on `title + body` and match `fix provided in a pr`.
