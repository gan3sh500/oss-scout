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
    r"\bi'?m working on (it|this)\b",
    r"\bwork on this issue\b",
    r"\bassign (it|this|the issue) to me\b",
    r"\bleave it to me\b",
    r"\bwaiting for (maintainer )?approval\b",
    r"\bonce (a )?maintainer (approves|adds|confirms)\b",
    r"\bif (the )?maintainers? agree\b",
]
_SELF_CLAIM_RE = re.compile("|".join(SELF_CLAIM_PATTERNS), re.IGNORECASE)

FEATURE_TITLE_RE = re.compile(
    r"^(\[?(feature|rfc|request|tracking|question|docs?)\]?[:\s]|add |support |implement )",
    re.IGNORECASE,
)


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


def analyze_governance_texts(
    contributing: str | None,
    agents: str | None,
    pr_template: str | None,
    has_vouched_file: bool,
) -> dict[str, Any]:
    """Extract governance signals from repo documentation files."""
    combined = "\n".join(t for t in (contributing, agents, pr_template) if t)
    low = combined.lower()

    vouch_gated = has_vouched_file or ("vouch" in low and ("auto-closed" in low or "automatically closed" in low))
    issue_first = any(
        p in low
        for p in (
            "open an issue first",
            "open an issue to discuss",
            "issue first",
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
    if vouch_gated:
        warnings.append("PRs from non-vouched contributors may be auto-closed; open an issue first.")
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
        "vouch_gated": vouch_gated,
        "issue_first": issue_first,
        "ai_policy": ai_policy,
        "requires_benchmarks": requires_benchmarks,
        "max_pr_lines": max_pr_lines,
        "warnings": warnings,
    }


def classify_pr_title(title: str) -> str:
    t = title.strip()
    low = t.lower()
    if re.match(r"^(\[fix\]|fix(\(|:|\s))", low) or "prevent " in low or "bug" in low:
        return "fix"
    if re.match(r"^(\[perf\]|perf(\(|:|\s))", low) or "optimi" in low or "fuse " in low or "faster" in low:
        return "perf"
    if re.match(r"^(\[docs?\]|docs?(\(|:|\s))", low):
        return "docs"
    if re.match(r"^(\[test\]|\[ci\]|test(\(|:|\s)|ci(\(|:|\s))", low):
        return "test/ci"
    if re.match(r"^(\[feat\]|feat(\(|:|\s)|add |support )", low):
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

    body = issue.get("body") or ""
    comments = issue.get("comments") or []
    body_claims = detect_self_claims(body)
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
            reasons.append(f"Issue body contains self-claim phrase(s): {body_claims[:3]}")
        if comment_claims:
            reasons.append(f"Comment(s) contain claim phrase(s) by {[c['author'] for c in comment_claims]}")
    elif linked_prs:
        verdict = "YELLOW"
        reasons.append(f"{len(linked_prs)} closed/merged linked PR(s) in timeline — check why previous attempt closed.")
    elif len(comments) > 5:
        verdict = "YELLOW"
        reasons.append(f"Active discussion ({len(comments)} comments) — read thread carefully before coding.")
    else:
        verdict = "GREEN"
        reasons.append("No linked PRs in timeline and no self-claim phrases detected.")

    if author_pr_count is not None:
        if author_pr_count == 0:
            reasons.append("Reporter has 0 prior PRs in this repo (likely a bug reporter, not preparing a PR).")
        else:
            reasons.append(f"Reporter has {author_pr_count} prior PR(s) in this repo — verify they aren't fixing it.")

    return {
        "number": issue.get("number"),
        "title": issue.get("title", ""),
        "author": (issue.get("author") or {}).get("login", "unknown"),
        "comment_count": len(comments),
        "linked_prs": linked_prs,
        "body_claims": body_claims,
        "comment_claims": comment_claims,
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


def cmd_governance(repo: str, as_json: bool) -> int:
    contributing = _gh_file_text(repo, "CONTRIBUTING.md")
    agents = _gh_file_text(repo, "AGENTS.md")
    pr_template = _gh_file_text(repo, ".github/pull_request_template.md") or _gh_file_text(
        repo, ".github/PULL_REQUEST_TEMPLATE.md"
    )
    has_vouched = _gh_path_exists(repo, ".github/VOUCHED.td")
    result = {"repo": repo, **analyze_governance_texts(contributing, agents, pr_template, has_vouched)}

    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== Governance: {repo} ===")
    print(f"  CONTRIBUTING.md : {'yes' if result['has_contributing'] else 'no'}")
    print(f"  AGENTS.md       : {'yes' if result['has_agents_md'] else 'no'}")
    print(f"  PR template     : {'yes' if result['has_pr_template'] else 'no'}")
    print(f"  Vouch-gated     : {'YES' if result['vouch_gated'] else 'no'}")
    print(f"  Issue-first     : {'YES' if result['issue_first'] else 'no'}")
    print(f"  AI policy       : {result['ai_policy']}")
    print(f"  Benchmarks req  : {'YES' if result['requires_benchmarks'] else 'no'}")
    if result["max_pr_lines"]:
        print(f"  PR size limit   : {result['max_pr_lines']} lines")
    if result["warnings"]:
        print("  Notes:")
        for w in result["warnings"]:
            print(f"    - {w}")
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
        "number,title,author,body,comments,state,labels",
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

    result = {"repo": repo, **analyze_issue_data(issue, timeline, author_pr_count)}
    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"=== {repo}#{number}: [{result['verdict']}] {result['title']} ===")
    print(f"  Author: {result['author']} | Comments: {result['comment_count']} | Linked PRs: {len(result['linked_prs'])}")
    for pr in result["linked_prs"]:
        print(f"    Linked PR #{pr['number']} [{pr['state']}] {pr['title']}")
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
        "number,title,author,body,comments,createdAt,labels",
    )
    candidates: list[dict[str, Any]] = []
    for iss in issues:
        if not include_features and FEATURE_TITLE_RE.search(iss.get("title", "")):
            continue
        # Quick pre-filter on body/comments before calling timeline API
        body_claims = detect_self_claims(iss.get("body") or "")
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
        print(f"  [{c['verdict']:6s}] #{c['number']} [{c['createdAt']}, {c['comment_count']}c] {c['title']}")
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
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
