from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from typing import Any

SELF_CLAIM_PATTERNS = [
    r"\bpr myself\b",
    r"\bdo this pr\b",
    r"\bprovide the pr\b",
    r"\bsend the pr\b",
    r"\bopen (a|the) pr\b",
    r"\bsubmit (a|the) pr\b",
    r"\bi have a (minimal )?fix\b",
    r"\bmy fix is ready\b",
    r"\bbranch in my fork\b",
    r"\bi'?ll take this\b",
    r"\blike to take this\b",
    r"\btake this (one )?(on|up)\b",
    r"\bpick this (one )?up\b",
    r"\bsend a fix\b",
    r"\bi'?ll fix (it|this)\b",
    r"\bi'?ll prepare a fix\b",
    r"\bprepare a (minimal )?fix\b",
    r"\bprepared a (minimal )?(fix|patch)\b",
    r"\bfix provided in a pr\b",
    r"\bi'?m working on (it|this)\b",
    r"\bwork on this issue\b",
    r"\bassign (it|this|the issue) to me\b",
    r"\bleave it to me\b",
    r"\bwaiting for (maintainer )?approval\b",
    r"\bonce (a )?maintainer (approves|adds|confirms)\b",
    r"\bif (the )?maintainers? agree\b",
    r"\bi'?d like to propose\b",
    r"\bproposed implementation roadmap\b",
    r"\bstarted working on\b",
    r"\bcurrently working locally\b",
]
_SELF_CLAIM_RE = re.compile("|".join(SELF_CLAIM_PATTERNS), re.IGNORECASE)

FEATURE_TITLE_RE = re.compile(
    r"^(?:(?:\[(?!bug\b)[^\]]+\]\s*)*?|(?:[a-z0-9_.\-/ ]+:\s*))(\[?(feature|feat|rfc|roadmap|request|tracking|question|docs?)\]?[:\s]|add |support |implement |build for |host )",
    re.IGNORECASE,
)

SYNTHETIC_REPRO_RE = re.compile(
    r"(?:1e3[0-8]|1e2[0-9]|3\.4e38|65504|finfo\([^)]*\)\.(?:max|min|tiny)|float\(['\"](?:inf|-inf|nan)['\"]\))",
    re.IGNORECASE,
)


def detect_synthetic_repro(text: str) -> list[str]:
    """Detect extreme/synthetic numeric literals in issue repros that may indicate unreachable diverged states."""
    if not text:
        return []
    seen: list[str] = []
    for m in SYNTHETIC_REPRO_RE.finditer(text):
        tok = m.group(0).strip()
        if tok.lower() not in {s.lower() for s in seen}:
            seen.append(tok)
    return seen


def _gh_json(*args: str) -> Any:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _gh_file_text(repo: str, path: str) -> str | None:
    proc = subprocess.run(
        ["gh", "api", f"repos/{repo}/contents/{path}", "--jq", ".content"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return base64.b64decode(proc.stdout.strip()).decode("utf-8", errors="replace")
    except Exception:
        return None


def _gh_path_exists(repo: str, path: str) -> bool:
    proc = subprocess.run(
        ["gh", "api", f"repos/{repo}/contents/{path}"],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def detect_self_claims(text: str) -> list[str]:
    """Return unique matched self-claim phrases from issue body and comments."""
    if not text:
        return []
    matches = _SELF_CLAIM_RE.findall(text)
    # Use finditer for full matched spans
    seen: list[str] = []
    for m in _SELF_CLAIM_RE.finditer(text):
        phrase = m.group(0).strip()
        low = phrase.lower()
        if low not in {s.lower() for s in seen}:
            seen.append(phrase)
    _ = matches
    return seen


HARD_RULE_RE = re.compile(
    r"(?:blacklist|declined without merge|public warning|do not approve or merge|closed without review|"
    r"no busywork|no fp16-only|not accepted|automatically closed|auto-closed|reachability)",
    re.IGNORECASE,
)

MAINTENANCE_MODE_RE = re.compile(
    r"(?:maintenance mode|minimizing new feature development|no longer actively maintained|"
    r"this repository is archived|deprecated in favor of|consolidating [a-z0-9 ]+ development in other repositories)",
    re.IGNORECASE,
)


def extract_hard_rules(texts: list[str | None]) -> list[str]:
    """Extract lines describing blacklist, warning, auto-close, or decline policies."""
    rules: list[str] = []
    seen: set[str] = set()
    for text in texts:
        if not text:
            continue
        for raw_line in text.splitlines():
            line = re.sub(r"\s+", " ", raw_line).strip(" -*>#")
            if len(line) < 20:
                continue
            if HARD_RULE_RE.search(line):
                snippet = line[:200] + ("..." if len(line) > 200 else "")
                key = snippet.lower()
                if key not in seen:
                    seen.add(key)
                    rules.append(snippet)
            if len(rules) >= 6:
                return rules
    return rules


def extract_title_identifiers(title: str) -> list[str]:
    """Extract distinctive snake_case or CamelCase identifiers from an issue title for unlinked PR search."""
    tokens = re.findall(r"`?([A-Za-z_][A-Za-z0-9_]{6,})`?", title)
    out: list[str] = []
    stop = {"through", "without", "between", "default", "returns", "instead", "support", "failure", "failing", "warning"}
    for t in tokens:
        if ("_" in t or re.search(r"[a-z][A-Z]", t)) and t.lower() not in stop:
            if t.lower() not in {x.lower() for x in out}:
                out.append(t)
    return out[:3]


def extract_issue_identifiers(title: str, body: str = "") -> list[str]:
    """Extract distinctive symbols from title AND backticked symbols in the leading body text."""
    out = list(extract_title_identifiers(title))
    seen = {x.lower() for x in out}
    stop = {"through", "without", "between", "default", "returns", "instead", "support", "failure", "failing", "warning", "float32", "bfloat16", "float16", "cuda_launch_blocking"}
    if body:
        for tok in re.findall(r"`([A-Za-z_][A-Za-z0-9_]{7,})`", body[:1500]):
            if ("_" in tok or re.search(r"[a-z][A-Z]", tok)) and tok.lower() not in stop:
                if tok.lower() not in seen:
                    seen.add(tok.lower())
                    out.append(tok)
            if len(out) >= 5:
                break
    return out


def analyze_governance_texts(
    contributing: str | None,
    agents: str | None,
    pr_template: str | None,
    has_vouched_file: bool,
    readme: str | None = None,
) -> dict[str, Any]:
    """Extract governance signals from repo documentation files."""
    combined = "\n".join(t for t in (contributing, agents, pr_template) if t)
    low = combined.lower()
    readme_head = (readme or "")[:4000]
    maintenance_mode = bool(MAINTENANCE_MODE_RE.search(readme_head) or MAINTENANCE_MODE_RE.search(combined))

    vouch_gated = has_vouched_file or ("vouch" in low and ("auto-closed" in low or "automatically closed" in low))
    has_blacklist_policy = "blacklist" in low or "closed without review" in low
    hard_rules = extract_hard_rules([contributing, agents, pr_template])
    issue_first = vouch_gated or any(
        p in low
        for p in (
            "open an issue first",
            "open an issue to discuss",
            "issue first",
            "before submitting a pr",
            "before opening a pr",
            "please open an issue",
            "wait for a maintainer",
            "explicit approval from a maintainer",
            "/peft-triage",
        )
    )

    ai_forbid = any(
        p in low
        for p in (
            "do not include tool or assistant identities",
            "do not add `co-authored-by`",
            "do not add co-authored-by",
            "generated-by notices",
        )
    )
    ai_require = any(
        p in low
        for p in (
            "llm disclosure",
            "ai disclosure",
            "disclose",
            "llm-generated",
            "ai-assisted",
        )
    )
    if ai_forbid:
        ai_policy = "forbid_notices_and_trailers"
    elif ai_require:
        ai_policy = "require_disclosure"
    else:
        ai_policy = "unspecified"

    requires_benchmarks = bool(
        pr_template and any(k in pr_template.lower() for k in ("benchmark", "before/after", "ncu"))
    )
    size_match = re.search(r"exceeds?\s+(\d+)\s+(changed\s+)?lines", low)
    max_pr_lines = int(size_match.group(1)) if size_match else None

    warnings: list[str] = []
    if maintenance_mode:
        warnings.append("Repo README/docs indicate MAINTENANCE MODE or deprecation — maintainers may decline non-critical PRs.")
    if vouch_gated:
        warnings.append("PRs from non-vouched contributors may be auto-closed; open an issue first.")
    if has_blacklist_policy:
        warnings.append("Repo has an explicit review-blacklist policy! Verify reachability & hard rules before opening any PR.")
    if issue_first:
        warnings.append("Repo requests issue-first alignment before opening a PR.")
    if ai_policy == "forbid_notices_and_trailers":
        warnings.append("Repo explicitly forbids AI/assistant notices and Co-Authored-By trailers in commits/PRs.")
    elif ai_policy == "require_disclosure":
        warnings.append("Repo expects transparent AI/LLM usage disclosure.")
    if requires_benchmarks:
        warnings.append("PR template requires same-hardware before/after benchmark numbers for kernel/perf changes.")

    return {
        "has_contributing": contributing is not None,
        "has_agents_md": agents is not None,
        "has_pr_template": pr_template is not None,
        "maintenance_mode": maintenance_mode,
        "vouch_gated": vouch_gated,
        "has_blacklist_policy": has_blacklist_policy,
        "issue_first": issue_first,
        "ai_policy": ai_policy,
        "requires_benchmarks": requires_benchmarks,
        "max_pr_lines": max_pr_lines,
        "hard_rules": hard_rules,
        "warnings": warnings,
    }


def classify_pr_title(title: str) -> str:
    t = title.strip()
    low = t.lower()
    # Strip leading "<scope>:" prefix (e.g., "finegrained-fp8: fix ...") while keeping ci/docs/fix/feat/perf tags
    if re.match(r"^(\[docs?\]|docs?(\(|:|\s))", low):
        return "docs"
    if re.match(r"^(\[test\]|\[ci\]|test(\(|:|\s)|ci(\(|:|\s))", low):
        return "test/ci"
    scoped = re.sub(r"^[a-z0-9_.\-/ ]+:\s+", "", low, count=1)
    for text in (low, scoped):
        if re.match(r"^(\[fix\]|fix(\(|:|\s)|do not |avoid |skip |prevent )", text) or "bug" in text:
            return "fix"
        if re.match(r"^(\[perf\]|perf(\(|:|\s)|optimi|fuse |faster|widen |reduce |pipeline )", text):
            return "perf"
        if re.match(r"^(\[feat\]|feat(\(|:|\s)|add |support |implement |update for )", text):
            return "feat"
    return "other"


def analyze_issue_data(
    issue: dict[str, Any],
    timeline: list[dict[str, Any]],
    author_pr_count: int | None = None,
) -> dict[str, Any]:
    """Compute a GREEN/YELLOW/RED verdict for whether an issue is safe to pick up."""
    linked_prs: list[dict[str, Any]] = []
    seen_pr_nums: set[int] = set()
    for ev in timeline:
        if ev.get("event") == "cross-referenced":
            src = (ev.get("source") or {}).get("issue") or {}
            if src.get("pull_request") is not None:
                num = src.get("number")
                if num not in seen_pr_nums:
                    seen_pr_nums.add(num)
                    linked_prs.append(
                        {
                            "number": num,
                            "state": src.get("state"),
                            "title": src.get("title", ""),
                        }
                    )

    title = issue.get("title") or ""
    body = issue.get("body") or ""
    comments = issue.get("comments") or []
    assignees = [a.get("login", "unknown") for a in (issue.get("assignees") or []) if isinstance(a, dict)]
    body_claims = detect_self_claims(title + "\n" + body)
    synthetic_hits = detect_synthetic_repro(body)
    comment_claims: list[dict[str, Any]] = []
    for c in comments:
        hits = detect_self_claims(c.get("body") or "")
        if hits:
            comment_claims.append(
                {
                    "author": (c.get("author") or {}).get("login", "unknown"),
                    "matches": hits,
                }
            )

    open_prs = [p for p in linked_prs if (p.get("state") or "").lower() == "open"]
    reasons: list[str] = []
    if open_prs:
        verdict = "RED"
        reasons.append(f"{len(open_prs)} open linked PR(s) already exist in timeline.")
    elif body_claims or comment_claims:
        verdict = "RED"
        if body_claims:
            reasons.append(f"Issue title/body contains self-claim phrase(s): {body_claims[:3]}")
        if comment_claims:
            reasons.append(f"Comment(s) contain claim phrase(s) by {[c['author'] for c in comment_claims]}")
    elif assignees:
        verdict = "YELLOW"
        reasons.append(f"Issue is assigned to {assignees} — check with assignee before coding or opening a PR.")
    elif linked_prs:
        verdict = "YELLOW"
        reasons.append(f"{len(linked_prs)} closed/merged linked PR(s) in timeline — check why previous attempt closed.")
    elif synthetic_hits:
        verdict = "YELLOW"
        reasons.append(
            f"Extreme/synthetic repro values detected ({synthetic_hits[:3]}) — verify reachability on realistic non-diverged inputs before fixing."
        )
    elif len(comments) > 5:
        verdict = "YELLOW"
        reasons.append(f"Active discussion ({len(comments)} comments) — read thread carefully before coding.")
    else:
        verdict = "GREEN"
        reasons.append("No linked PRs in timeline, no assignees, and no self-claim phrases detected.")

    if assignees and verdict == "RED":
        reasons.append(f"Also assigned to {assignees}.")

    if synthetic_hits and verdict != "YELLOW":
        reasons.append(
            f"Note: extreme/synthetic repro values detected ({synthetic_hits[:3]}) — check reachability policy."
        )

    if author_pr_count is not None:
        if author_pr_count == 0:
            reasons.append("Reporter has 0 prior PRs in this repo (likely a bug reporter, not preparing a PR).")
        else:
            reasons.append(f"Reporter has {author_pr_count} prior PR(s) in this repo — verify they aren't fixing it.")

    return {
        "number": issue.get("number"),
        "title": title,
        "author": (issue.get("author") or {}).get("login", "unknown"),
        "assignees": assignees,
        "comment_count": len(comments),
        "linked_prs": linked_prs,
        "body_claims": body_claims,
        "comment_claims": comment_claims,
        "synthetic_repro_signals": synthetic_hits,
        "author_prior_prs": author_pr_count,
        "verdict": verdict,
        "reasons": reasons,
    }


def analyze_roadmap_data(
    roadmap_doc: str | None,
    milestones: list[dict[str, Any]],
    rfcs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Summarize roadmap docs, open milestones, and active RFC/tracking issues."""
    open_milestones = [
        {
            "title": m.get("title", ""),
            "open_issues": m.get("open_issues", 0),
            "closed_issues": m.get("closed_issues", 0),
            "due_on": (m.get("due_on") or "")[:10] or None,
        }
        for m in milestones
    ]
    rfc_items = [
        {
            "number": r.get("number"),
            "title": r.get("title", ""),
            "comments": len(r.get("comments") or []),
            "updatedAt": (r.get("updatedAt") or "")[:10],
        }
        for r in rfcs
    ]
    rfc_items.sort(key=lambda x: x["comments"], reverse=True)

    guidance: list[str] = []
    if roadmap_doc:
        guidance.append("Repo has a ROADMAP document — check whether your idea aligns with stated priorities.")
    if open_milestones:
        guidance.append("Open milestones show near-term release focus; fixes blocking a milestone get fastest review.")
    if rfc_items:
        guidance.append(
            "Active RFC/tracking issues reveal where maintainers want design alignment BEFORE code — read them first."
        )
    if not (roadmap_doc or open_milestones or rfc_items):
        guidance.append(
            "No explicit roadmap or open RFCs found — infer maintainer priorities from `oss-scout pulse` (recent merges)."
        )

    return {
        "has_roadmap_doc": roadmap_doc is not None,
        "roadmap_excerpt": (roadmap_doc[:600].strip() if roadmap_doc else None),
        "open_milestones": open_milestones,
        "rfc_and_tracking_issues": rfc_items,
        "alignment_guidance": guidance,
    }


def cmd_roadmap(repo: str, limit: int, as_json: bool) -> int:
    roadmap_doc = (
        _gh_file_text(repo, "ROADMAP.md")
        or _gh_file_text(repo, "docs/ROADMAP.md")
        or _gh_file_text(repo, "docs/source/roadmap.md")
    )
    try:
        milestones = _gh_json("api", f"repos/{repo}/milestones?state=open&per_page=10")
    except Exception:
        milestones = []
    try:
        rfcs = _gh_json(
            "issue",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--search",
            "roadmap OR RFC OR tracking",
            "--limit",
            str(limit),
            "--json",
            "number,title,comments,updatedAt",
        )
    except Exception:
        rfcs = []

    result = {"repo": repo, **analyze_roadmap_data(roadmap_doc, milestones, rfcs)}
    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== Roadmap & Priorities: {repo} ===")
    print(f"  ROADMAP doc     : {'yes' if result['has_roadmap_doc'] else 'no'}")
    if result["open_milestones"]:
        print("  Open milestones :")
        for m in result["open_milestones"][:5]:
            due = f" (due {m['due_on']})" if m["due_on"] else ""
            print(f"    - {m['title']}{due}: {m['open_issues']} open / {m['closed_issues']} closed")
    else:
        print("  Open milestones : none")
    if result["rfc_and_tracking_issues"]:
        print("  Open RFC / roadmap / tracking issues (by engagement):")
        for r in result["rfc_and_tracking_issues"][:10]:
            print(f"    #{r['number']} [{r['updatedAt']}, {r['comments']}c] {r['title']}")
    else:
        print("  Open RFC / tracking issues: none")
    print("  How to use this for judgment:")
    for g in result["alignment_guidance"]:
        print(f"    - {g}")
    return 0


QUIZ_QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "silent_claim",
        "topic": "Redundancy & Etiquette",
        "question": (
            "You find a fresh bug issue with 0 comments. You skim the repro at the top and start coding a PR. "
            "What critical check did you skip?"
        ),
        "options": [
            "Checking the issue timeline API for linked PRs AND reading the bottom of the issue body for author self-claims.",
            "Checking how many GitHub stars the repository has.",
            "Asking the issue author to benchmark it on a larger GPU first.",
        ],
        "answer": 0,
        "explanation": (
            "Zero comments does NOT mean unclaimed. Many issues already have an open PR linked via GitHub's "
            "timeline, and many reporters write 'I have a fix on my fork, waiting for maintainer approval' at "
            "the bottom of the issue body. Coding blindly snipes their work or creates a duplicate PR."
        ),
    },
    {
        "id": "architecture_boundary",
        "topic": "Architecture Fit",
        "question": (
            "You wrote a custom Triton kernel that speeds up one layer of a model in a core library whose "
            "modeling files are pure PyTorch (with external Hub/plugin kernel hooks). Where should your PR go?"
        ),
        "options": [
            "Drop the Triton kernel directly into the core modeling file so every user gets it automatically.",
            "Put the kernel in the companion kernel/plugin repo and wire it through the library's official hook.",
            "Fork the model into a new duplicate model class inside the core library.",
        ],
        "answer": 1,
        "explanation": (
            "Core libraries stay pure PyTorch on purpose to keep maintenance, device portability, and CI sane. "
            "Aligned contributors respect repo boundaries and put custom kernels in the companion Hub/plugin repo."
        ),
    },
    {
        "id": "governance_ai_policy",
        "topic": "Governance & AI Policy",
        "question": (
            "You used an AI coding assistant to help find a bug and draft a fix. How should you handle AI "
            "disclosure across different open-source repos?"
        ),
        "options": [
            "Always add a 'Generated by AI' footer and Co-Authored-By trailer to every commit and PR.",
            "Never mention AI anywhere in any repo.",
            "Check each repo's CONTRIBUTING.md and AGENTS.md first — some require disclosure, while others explicitly forbid AI notices/trailers.",
        ],
        "answer": 2,
        "explanation": (
            "Repos have opposite policies! For example, huggingface/kernels expects LLM disclosure in the PR "
            "template, whereas fla-org/flash-linear-attention's AGENTS.md explicitly forbids tool/assistant "
            "identities and Co-Authored-By trailers. Always run `oss-scout governance <repo>` first."
        ),
    },
    {
        "id": "honest_impact_gate",
        "topic": "Impact & Benchmarks",
        "question": (
            "Your fused kernel is 5x faster than eager PyTorch in a standalone micro-benchmark, but only +6% "
            "faster end-to-end on the real model and 0.95x (slower) vs torch.compile. What is the aligned move?"
        ),
        "options": [
            "Open the PR anyway and highlight the 5x micro-benchmark in the title.",
            "Do not open the PR yet — either optimize until it meaningfully beats torch.compile E2E (or unblocks VRAM), or drop it.",
            "Disable torch.compile in the benchmark script so the table looks better.",
        ],
        "answer": 1,
        "explanation": (
            "Every merged kernel adds permanent maintenance burden. Maintainers care about real end-to-end wins "
            "over modern baselines (like torch.compile) or major VRAM savings — killing low-impact work yourself "
            "is one of the strongest signals of senior engineering judgment."
        ),
    },
    {
        "id": "pull_vs_push",
        "topic": "Roadmap & Maintainer Pull",
        "question": (
            "You want your first contribution in a busy, vouch-gated repo to get reviewed and merged quickly. "
            "Which approach has the highest maintainer alignment?"
        ),
        "options": [
            "Open a 900-line unsolicited refactor cleaning up code style across 15 files.",
            "Check open roadmaps/milestones/RFCs and recent merges, pick a real bug or maintainer-requested item, open a concise issue first, and wait for approval.",
            "Open 5 cold PRs on different issues at once to maximize the chance one gets merged.",
        ],
        "answer": 1,
        "explanation": (
            "Unsolicited bulk refactors and multi-issue spam drain maintainer review bandwidth. Responding to "
            "real pull (maintainer requests, milestone blockers, crisp public-API bugs) with a minimal, tested "
            "diff after issue-first alignment earns trust and vouching."
        ),
    },
    {
        "id": "synthetic_reachability",
        "topic": "Reachability & Real-World Bugs",
        "question": (
            "An unclaimed bug report reproduces a kernel NaN using extreme synthetic inputs (e.g., dt_bias=1e37 "
            "and g=-1e37 canceling each other out) on a hot path. Should you immediately open a PR adding extra masks?"
        ),
        "options": [
            "Yes — any reproducible NaN is automatically worth patching on the hot path.",
            "Check reachability first: if the defect can only trigger on already-diverged synthetic magnitudes, maintainers often reject hot-path guards as non-issues.",
            "Fix it silently without mentioning the input magnitudes in the PR.",
        ],
        "answer": 1,
        "explanation": (
            "High-performance kernel repos follow reachability policies: they let already-diverged states surface "
            "rather than paying hot-path masking/branch overhead for impossible inputs like 1e37. Always check whether "
            "a bug is reachable on real, non-diverged model inputs before opening a PR."
        ),
    },
]


def evaluate_quiz_answers(answers: list[int]) -> dict[str, Any]:
    """Grade answers to QUIZ_QUESTIONS and return score + per-question feedback."""
    results = []
    score = 0
    for q, ans in zip(QUIZ_QUESTIONS, answers):
        correct = ans == q["answer"]
        if correct:
            score += 1
        results.append(
            {
                "id": q["id"],
                "topic": q["topic"],
                "correct": correct,
                "expected": q["answer"],
                "explanation": q["explanation"],
            }
        )
    return {"score": score, "total": len(QUIZ_QUESTIONS), "results": results}


def cmd_quiz(repo: str | None, as_json: bool) -> int:
    if as_json:
        payload: dict[str, Any] = {"questions": QUIZ_QUESTIONS}
        if repo:
            contributing = _gh_file_text(repo, "CONTRIBUTING.md")
            agents = _gh_file_text(repo, "AGENTS.md")
            pr_template = _gh_file_text(repo, ".github/pull_request_template.md") or _gh_file_text(
                repo, ".github/PULL_REQUEST_TEMPLATE.md"
            )
            has_vouched = _gh_path_exists(repo, ".github/VOUCHED.td")
            payload["repo_context"] = {
                "repo": repo,
                "governance": analyze_governance_texts(contributing, agents, pr_template, has_vouched),
            }
        print(json.dumps(payload, indent=2))
        return 0

    print("=== OSS Scout: Maintainer Alignment Quiz ===")
    print("Answer 5 short real-world scenarios to calibrate your OSS contribution judgment.\n")

    answers: list[int] = []
    for idx, q in enumerate(QUIZ_QUESTIONS, 1):
        print(f"[{idx}/{len(QUIZ_QUESTIONS)}] ({q['topic']}) {q['question']}")
        for opt_idx, opt in enumerate(q["options"], 1):
            print(f"  {opt_idx}. {opt}")
        while True:
            try:
                raw = input("Your choice (1-3): ").strip()
            except EOFError:
                raw = "1"
            if raw in ("1", "2", "3"):
                choice = int(raw) - 1
                break
            print("Please enter 1, 2, or 3.")
        answers.append(choice)
        if choice == q["answer"]:
            print("  -> Correct!")
        else:
            print(f"  -> Not quite (best answer: {q['answer'] + 1}).")
        print(f"  Why: {q['explanation']}\n")

    graded = evaluate_quiz_answers(answers)
    print(f"=== Score: {graded['score']}/{graded['total']} ===")
    if graded["score"] == graded["total"]:
        print("Solid alignment instincts — you're ready to scout and contribute with low noise.")
    else:
        print("Review the 'Why' notes above before opening your next issue or PR.")

    if repo:
        print(f"\nNow checking live governance & roadmap signals for {repo} so you can apply this directly:")
        cmd_governance(repo, as_json=False)
        cmd_roadmap(repo, limit=10, as_json=False)
    return 0


def cmd_readiness(repo: str, issue: int | None) -> int:
    """Interactive pre-submission alignment check grounded in a specific repo (and optional issue)."""
    print(f"=== Pre-Contribution Readiness Check: {repo} ===\n")
    cmd_governance(repo, as_json=False)
    print()
    cmd_roadmap(repo, limit=8, as_json=False)
    if issue is not None:
        print()
        cmd_check_issue(repo, issue, as_json=False)

    prompts = [
        (
            "Did you verify no open PR exists in the timeline, unlinked PRs, OR adjacent upstream repos?",
            "Stop and search `gh pr list --search <keywords>` plus sibling repos before writing code.",
        ),
        (
            "Does your change fit this repo's architecture boundary and roadmap/policy (not a 'won't fix' or companion-repo feature)?",
            "Align on an issue first or move the change to the right companion repo.",
        ),
        (
            "Have you matched this repo's exact workflow (issue-first/vouch gate, AI-disclosure policy, PR template benchmarks)?",
            "Re-read the Governance output above before pushing commits or opening a PR.",
        ),
        (
            "If you were on call for CI in this repo, would you happily own and maintain this diff long-term?",
            "Shrink the diff, add a tight regression test, or skip if E2E impact doesn't justify the complexity.",
        ),
    ]
    print("\n=== Self-Check Questions (answer honestly: y/n) ===")
    gaps = 0
    for idx, (question, advice) in enumerate(prompts, 1):
        try:
            ans = input(f"{idx}. {question} [y/n]: ").strip().lower()
        except EOFError:
            ans = "n"
        if ans not in ("y", "yes"):
            gaps += 1
            print(f"   -> Hold up: {advice}")
        else:
            print("   -> Good.")

    print()
    if gaps == 0:
        print("All 4 alignment checks passed — good to proceed cleanly!")
    else:
        print(f"{gaps} alignment gap(s) flagged — resolve those before opening an issue or PR.")
    return 0


def cmd_governance(repo: str, as_json: bool) -> int:
    contributing = (
        _gh_file_text(repo, "CONTRIBUTING.md")
        or _gh_file_text(repo, "docs/contributing/README.md")
        or _gh_file_text(repo, ".github/CONTRIBUTING.md")
    )
    agents = _gh_file_text(repo, "AGENTS.md")
    pr_template = (
        _gh_file_text(repo, ".github/pull_request_template.md")
        or _gh_file_text(repo, ".github/PULL_REQUEST_TEMPLATE.md")
        or _gh_file_text(repo, ".github/PULL_REQUEST_TEMPLATE/default.md")
    )
    readme = _gh_file_text(repo, "README.md")
    has_vouched = _gh_path_exists(repo, ".github/VOUCHED.td")
    result = {"repo": repo, **analyze_governance_texts(contributing, agents, pr_template, has_vouched, readme=readme)}

    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== Governance: {repo} ===")
    print(f"  CONTRIBUTING.md : {'yes' if result['has_contributing'] else 'no'}")
    print(f"  AGENTS.md       : {'yes' if result['has_agents_md'] else 'no'}")
    print(f"  PR template     : {'yes' if result['has_pr_template'] else 'no'}")
    if result["maintenance_mode"]:
        print("  Maintenance mode: YES (see README!)")
    print(f"  Vouch-gated     : {'YES' if result['vouch_gated'] else 'no'}")
    print(f"  Blacklist policy: {'YES' if result['has_blacklist_policy'] else 'no'}")
    print(f"  Issue-first     : {'YES' if result['issue_first'] else 'no'}")
    print(f"  AI policy       : {result['ai_policy']}")
    print(f"  Benchmarks req  : {'YES' if result['requires_benchmarks'] else 'no'}")
    if result["max_pr_lines"]:
        print(f"  PR size limit   : {result['max_pr_lines']} lines")
    if result["warnings"]:
        print("  Notes:")
        for w in result["warnings"]:
            print(f"    - {w}")
    if result["hard_rules"]:
        print("  Hard rules / decline & blacklist policies (from repo docs):")
        for hr in result["hard_rules"]:
            print(f"    ! {hr}")
    return 0


def cmd_pulse(repo: str, limit: int, as_json: bool) -> int:
    prs = _gh_json(
        "pr",
        "list",
        "--repo",
        repo,
        "--state",
        "merged",
        "--limit",
        str(limit),
        "--json",
        "number,title,createdAt,mergedAt,author",
    )
    cats = Counter()
    merge_hours: list[float] = []
    for pr in prs:
        cats[classify_pr_title(pr["title"])] += 1
        try:
            c = datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00"))
            m = datetime.fromisoformat(pr["mergedAt"].replace("Z", "+00:00"))
            merge_hours.append((m - c).total_seconds() / 3600.0)
        except Exception:
            pass
    merge_hours.sort()
    median_h = round(merge_hours[len(merge_hours) // 2], 1) if merge_hours else None

    result = {
        "repo": repo,
        "sample_size": len(prs),
        "categories": dict(cats.most_common()),
        "median_hours_to_merge": median_h,
        "recent_prs": [{"number": p["number"], "title": p["title"]} for p in prs[:10]],
    }
    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== Maintainer Pulse: {repo} (last {len(prs)} merged PRs) ===")
    print(f"  Median time to merge: {median_h} h")
    print("  Categories:", ", ".join(f"{k}={v}" for k, v in cats.most_common()))
    print("  Recent merges:")
    for p in prs[:10]:
        print(f"    #{p['number']} {p['title']}")
    return 0


def cmd_check_issue(repo: str, number: int, as_json: bool) -> int:
    issue = _gh_json(
        "issue",
        "view",
        str(number),
        "--repo",
        repo,
        "--json",
        "number,title,author,assignees,body,comments,state,labels",
    )
    timeline = _gh_json("api", f"repos/{repo}/issues/{number}/timeline")
    author = (issue.get("author") or {}).get("login")
    author_pr_count = None
    if author and not author.startswith("app/"):
        try:
            author_prs = _gh_json(
                "pr",
                "list",
                "--repo",
                repo,
                "--author",
                author,
                "--state",
                "all",
                "--limit",
                "10",
                "--json",
                "number",
            )
            author_pr_count = len(author_prs)
        except Exception:
            author_pr_count = None

    # Also search ALL open PRs by distinctive identifiers from title + leading body to catch unlinked PRs
    unlinked_open_prs: list[dict[str, Any]] = []
    issue_ids = extract_issue_identifiers(issue.get("title", ""), issue.get("body", "") or "")
    if issue_ids:
        try:
            search_q = " OR ".join(issue_ids[:4])
            open_prs = _gh_json(
                "pr",
                "list",
                "--repo",
                repo,
                "--state",
                "open",
                "--search",
                search_q,
                "--limit",
                "15",
                "--json",
                "number,title",
            )
            for pr in open_prs:
                pt = pr.get("title", "").lower()
                if any(tok.lower() in pt for tok in issue_ids):
                    unlinked_open_prs.append({"number": pr["number"], "state": "open", "title": pr["title"]})
        except Exception:
            pass

    analysis = analyze_issue_data(issue, timeline, author_pr_count)
    linked_nums = {p["number"] for p in analysis["linked_prs"]}
    extra_unlinked = [p for p in unlinked_open_prs if p["number"] not in linked_nums]
    if extra_unlinked:
        analysis["unlinked_open_prs"] = extra_unlinked
        if analysis["verdict"] != "RED":
            analysis["verdict"] = "RED"
        analysis["reasons"].insert(
            0, f"{len(extra_unlinked)} potential unlinked open PR(s) match issue identifier(s) {issue_ids}."
        )
    else:
        analysis["unlinked_open_prs"] = []

    result = {"repo": repo, **analysis}
    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== {repo}#{number}: [{result['verdict']}] {result['title']} ===")
    assignee_str = f" | Assignees: {', '.join(result['assignees'])}" if result["assignees"] else ""
    print(
        f"  Author: {result['author']}{assignee_str} | Comments: {result['comment_count']} | "
        f"Linked PRs: {len(result['linked_prs'])} | Unlinked open PRs: {len(result['unlinked_open_prs'])}"
    )
    for pr in result["linked_prs"]:
        print(f"    Linked PR #{pr['number']} [{pr['state']}] {pr['title']}")
    for pr in result["unlinked_open_prs"]:
        print(f"    Unlinked open PR #{pr['number']} {pr['title']}")
    for r in result["reasons"]:
        print(f"  - {r}")
    return 0


def cmd_scan(repo: str, limit: int, include_features: bool, as_json: bool) -> int:
    issues = _gh_json(
        "issue",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--limit",
        str(limit),
        "--json",
        "number,title,author,assignees,body,comments,createdAt,labels",
    )
    candidates: list[dict[str, Any]] = []
    for iss in issues:
        if not include_features and FEATURE_TITLE_RE.search(iss.get("title", "")):
            continue
        # Quick pre-filter on title/body/comments before calling timeline API
        body_claims = detect_self_claims((iss.get("title") or "") + "\n" + (iss.get("body") or ""))
        if body_claims:
            continue
        if any(detect_self_claims(c.get("body") or "") for c in (iss.get("comments") or [])):
            continue
        num = iss["number"]
        timeline = _gh_json("api", f"repos/{repo}/issues/{num}/timeline")
        analysis = analyze_issue_data(iss, timeline)
        if analysis["verdict"] in ("GREEN", "YELLOW"):
            analysis["createdAt"] = (iss.get("createdAt") or "")[:10]
            candidates.append(analysis)

    result = {"repo": repo, "scanned": len(issues), "candidates": candidates}
    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== Scan: {repo} (scanned {len(issues)}, {len(candidates)} candidate(s)) ===")
    for c in candidates:
        asg = f" (assigned: {', '.join(c['assignees'])})" if c.get("assignees") else ""
        print(f"  [{c['verdict']:6s}] #{c['number']} [{c['createdAt']}, {c['comment_count']}c]{asg} {c['title']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="oss-scout",
        description="Pre-contribution scout for large OSS repos (governance, pulse, redundancy checks).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gov = sub.add_parser("governance", help="Inspect repo CONTRIBUTING.md, AGENTS.md, vouch & AI policies.")
    p_gov.add_argument("repo", help="GitHub repo (owner/name)")
    p_gov.add_argument("--json", action="store_true")

    p_road = sub.add_parser("roadmap", help="Scan ROADMAP docs, open milestones, and RFC/tracking issues.")
    p_road.add_argument("repo", help="GitHub repo (owner/name)")
    p_road.add_argument("--limit", type=int, default=15)
    p_road.add_argument("--json", action="store_true")

    p_pulse = sub.add_parser("pulse", help="Analyze recently merged PRs to see maintainer priorities.")
    p_pulse.add_argument("repo", help="GitHub repo (owner/name)")
    p_pulse.add_argument("--limit", type=int, default=25)
    p_pulse.add_argument("--json", action="store_true")

    p_check = sub.add_parser("check-issue", help="Run 4-layer redundancy & self-claim check on one issue.")
    p_check.add_argument("repo", help="GitHub repo (owner/name)")
    p_check.add_argument("number", type=int)
    p_check.add_argument("--json", action="store_true")

    p_scan = sub.add_parser("scan", help="Scan recent open issues for unclaimed bugs with zero open PRs.")
    p_scan.add_argument("repo", help="GitHub repo (owner/name)")
    p_scan.add_argument("--limit", type=int, default=20)
    p_scan.add_argument("--include-features", action="store_true")
    p_scan.add_argument("--json", action="store_true")

    p_quiz = sub.add_parser("quiz", help="Interactive 5-question test that teaches maintainer alignment.")
    p_quiz.add_argument("--repo", default=None, help="Optional GitHub repo (owner/name) to inspect after the quiz.")
    p_quiz.add_argument("--json", action="store_true")

    p_ready = sub.add_parser("readiness", help="Interactive pre-PR alignment check grounded in a live repo.")
    p_ready.add_argument("repo", help="GitHub repo (owner/name)")
    p_ready.add_argument("--issue", type=int, default=None, help="Optional issue number to check.")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "governance":
            return cmd_governance(args.repo, args.json)
        if args.cmd == "roadmap":
            return cmd_roadmap(args.repo, args.limit, args.json)
        if args.cmd == "pulse":
            return cmd_pulse(args.repo, args.limit, args.json)
        if args.cmd == "check-issue":
            return cmd_check_issue(args.repo, args.number, args.json)
        if args.cmd == "scan":
            return cmd_scan(args.repo, args.limit, args.include_features, args.json)
        if args.cmd == "quiz":
            return cmd_quiz(args.repo, args.json)
        if args.cmd == "readiness":
            return cmd_readiness(args.repo, args.issue)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
