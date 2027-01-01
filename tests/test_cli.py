from oss_scout.cli import (
    FEATURE_TITLE_RE,
    QUIZ_QUESTIONS,
    analyze_governance_texts,
    analyze_issue_data,
    analyze_roadmap_data,
    classify_pr_title,
    detect_self_claims,
    detect_synthetic_repro,
    evaluate_quiz_answers,
    extract_issue_identifiers,
    extract_title_identifiers,
)


def test_detect_self_claims():
    assert detect_self_claims("I have a fix ready and can open a PR if approved.")
    assert detect_self_claims("I'd like to provide the PR myself once a maintainer adds /peft-triage approved.")
    assert detect_self_claims("I'd like to take this and send a fix.")
    assert detect_self_claims("I'd like to take this on. I'll prepare a fix with a regression test.")
    assert detect_self_claims("prepared a patch widening the optional FA4 import guard")
    assert detect_self_claims("I reproduced this. No PR yet.") == []


def test_feature_title_filter():
    assert FEATURE_TITLE_RE.search("[NPU] [Roadmap] Ascend Q1 tracking")
    assert FEATURE_TITLE_RE.search("gpt-oss-triton-kernels: add MoE weight gradient")
    assert FEATURE_TITLE_RE.search("[Feature] Add new backend")
    assert FEATURE_TITLE_RE.search("[Bug] Support for X crashes") is None


def test_analyze_governance_fla_style():
    gov = analyze_governance_texts(
        contributing="No FP16-only numerical fixes; repeat submissions after a warning are blacklisted and closed without review.",
        agents="Do not include tool or assistant identities in branch names, commit messages, PR titles/bodies.",
        pr_template="## Benchmark / NCU\nInclude before/after table.\nExceeds 500 changed lines",
        has_vouched_file=False,
    )
    assert gov["vouch_gated"] is False
    assert gov["has_blacklist_policy"] is True
    assert len(gov["hard_rules"]) >= 1
    assert gov["ai_policy"] == "forbid_notices_and_trailers"
    assert gov["requires_benchmarks"] is True
    assert gov["max_pr_lines"] == 500
    assert extract_title_identifiers("[Fix] Respect ssm_state_indices in fused_recurrent_precond_kda_fwd") == [
        "ssm_state_indices",
        "fused_recurrent_precond_kda_fwd",
    ]


def test_analyze_governance_kernels_style():
    gov = analyze_governance_texts(
        contributing="Always open an issue first. PRs from contributors who are not vouched are automatically closed. Fill out the LLM disclosure.",
        agents=None,
        pr_template=None,
        has_vouched_file=True,
    )
    assert gov["vouch_gated"] is True
    assert gov["issue_first"] is True
    assert gov["ai_policy"] == "require_disclosure"
    assert gov["maintenance_mode"] is False


def test_maintenance_mode_and_body_identifiers():
    gov = analyze_governance_texts(
        contributing="",
        agents=None,
        pr_template=None,
        has_vouched_file=False,
        readme="> We are minimizing new feature development in torchao, and consolidating quantization development in other repositories.",
    )
    assert gov["maintenance_mode"] is True
    ids = extract_issue_identifiers(
        "[Bug] `min_p_sampling_from_probs`: admits zero-prob tokens",
        "`MinPSamplingFromProbKernel` filters candidates with >= pivot.",
    )
    assert "min_p_sampling_from_probs" in ids
    assert "MinPSamplingFromProbKernel" in ids


def test_analyze_issue_data_verdicts():
    # Open linked PR -> RED
    res = analyze_issue_data(
        {"number": 1, "title": "Bug", "author": {"login": "u"}, "body": "breaks", "comments": []},
        [{"event": "cross-referenced", "source": {"issue": {"number": 2, "state": "open", "pull_request": {}}}}],
    )
    assert res["verdict"] == "RED"

    # Self-claim in body -> RED
    res = analyze_issue_data(
        {"number": 3, "title": "Bug", "author": {"login": "u"}, "body": "I have a fix ready.", "comments": []},
        [],
    )
    assert res["verdict"] == "RED"

    # Unclaimed, 0 PRs -> GREEN
    res = analyze_issue_data(
        {"number": 4, "title": "Bug", "author": {"login": "u"}, "body": "Crash repro.", "comments": []},
        [],
        author_pr_count=0,
    )
    assert res["verdict"] == "GREEN"

    # Synthetic extreme values (1e37) -> YELLOW reachability warning
    res = analyze_issue_data(
        {"number": 5, "title": "Bug", "author": {"login": "u"}, "body": "g = -1e37; b = 1e37", "comments": []},
        [],
        author_pr_count=0,
    )
    assert res["verdict"] == "YELLOW"
    assert detect_synthetic_repro("g = -1e37; b = 1e37") == ["1e37"]

    # Assigned issue -> YELLOW (never silently GREEN)
    res_assigned = analyze_issue_data(
        {
            "number": 6,
            "title": "Bug",
            "author": {"login": "u"},
            "assignees": [{"login": "maintainer1"}],
            "body": "Crash repro.",
            "comments": [],
        },
        [],
        author_pr_count=0,
    )
    assert res_assigned["verdict"] == "YELLOW"
    assert res_assigned["assignees"] == ["maintainer1"]

    # Title self-claim ("fix provided in a PR") -> RED
    res_title_claim = analyze_issue_data(
        {"number": 7, "title": "Bug, fix provided in a PR", "author": {"login": "u"}, "body": "details", "comments": []},
        [],
    )
    assert res_title_claim["verdict"] == "RED"


def test_classify_pr_title():
    assert classify_pr_title("[Fix] Mask padded lanes") == "fix"
    assert classify_pr_title("finegrained-fp8: fix per-tensor FP8 matmuls") == "fix"
    assert classify_pr_title("mamba-ssm: skip autotune configs that spill") == "fix"
    assert classify_pr_title("[Perf] Fuse forward state updates") == "perf"
    assert classify_pr_title("docs: update README") == "docs"
    assert classify_pr_title("CI: disable Windows dispatch") == "test/ci"
    assert classify_pr_title("Add ZONOS3-Mini") == "feat"
    assert classify_pr_title("rotary: add vectorized ROCm backend") == "feat"


def test_analyze_roadmap_data():
    res = analyze_roadmap_data(
        roadmap_doc="# Roadmap\nQ1 focus on GDN.",
        milestones=[{"title": "v0.7", "open_issues": 3, "closed_issues": 10, "due_on": "2027-02-01T00:00:00Z"}],
        rfcs=[
            {"number": 10, "title": "[RFC] Low engagement", "comments": [], "updatedAt": "2026-12-01T00:00:00Z"},
            {"number": 20, "title": "[RFC] High engagement", "comments": [{}, {}], "updatedAt": "2026-12-31T00:00:00Z"},
        ],
    )
    assert res["has_roadmap_doc"] is True
    assert res["open_milestones"][0]["due_on"] == "2027-02-01"
    assert res["rfc_and_tracking_issues"][0]["number"] == 20
    assert len(res["alignment_guidance"]) == 3


def test_evaluate_quiz_answers():
    perfect = [q["answer"] for q in QUIZ_QUESTIONS]
    graded = evaluate_quiz_answers(perfect)
    assert graded["score"] == len(QUIZ_QUESTIONS)
    assert all(r["correct"] for r in graded["results"])

    wrong = [(q["answer"] + 1) % 3 for q in QUIZ_QUESTIONS]
    graded_wrong = evaluate_quiz_answers(wrong)
    assert graded_wrong["score"] == 0
