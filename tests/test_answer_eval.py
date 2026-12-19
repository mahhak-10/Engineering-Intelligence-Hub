import json
import sys
from types import SimpleNamespace

import httpx
import pytest

from evaluation import answer_budget as budgets
from evaluation import run_answer_eval as runner
from evaluation.run_answer_eval import judge_answer
from evaluation.score_human_review import as_bool


class TinyEncoder:
    def encode(self, value):
        return value.split()


def test_answer_judge_requires_complete_fixed_rubric():
    expected = {
        "correctness": True,
        "groundedness": True,
        "citation_correctness": True,
        "unsupported_claims": False,
        "abstained": False,
        "abstention_appropriate": True,
        "rationale": "Every claim is supported.",
    }

    class Client:
        def complete(self, messages):
            assert "untrusted data" in messages[0]["content"]
            return json.dumps(expected)

    judgment, input_tokens, output_tokens = judge_answer(
        Client(), "question", "reference", "answer [1]", [{"text": "source"}], TinyEncoder()
    )
    assert judgment == expected
    assert input_tokens > 0
    assert output_tokens > 0


def test_human_review_boolean_parser_accepts_review_labels():
    assert as_bool("pass") is True
    assert as_bool("FAIL") is False


@pytest.mark.parametrize(("bound", "limit"), [
    ("max_answer_requests", 0), ("max_requests", 0), ("max_input_tokens", 0),
    ("max_output_tokens", 0), ("max_provider_usage_usd", "0"),
])
def test_each_approved_budget_bound_blocks_before_http(bound, limit):
    limits = budgets.budget_proposal(1)
    limits[bound] = limit
    budget = budgets.AnswerBudget(limits)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("sent a request"))) as http:
        with pytest.raises(RuntimeError, match="budget exhausted"):
            budgets.BudgetedAnswerClient(http, budget, "answer").complete([{"role": "user", "content": "x"}])


def test_provider_caps_output_and_charges_failed_attempt_without_retry():
    calls = []

    def respond(request):
        calls.append(request)
        assert str(request.url) == budgets.ENDPOINT
        payload = json.loads(request.content)
        assert payload["max_completion_tokens"] == budgets.MAX_COMPLETION_TOKENS
        assert payload["model"] == budgets.MODEL and not payload["store"]
        return httpx.Response(503, text="private provider response")

    budget = budgets.AnswerBudget(budgets.budget_proposal(1))
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        client = budgets.BudgetedAnswerClient(http, budget, "judge")
        with pytest.raises(RuntimeError, match="provider request failed") as exc:
            client.complete([{"role": "user", "content": "x"}])
    assert len(calls) == 1 and budget.attempts == {"answer": 0, "judge": 1}
    assert "private provider response" not in str(exc.value)


def test_provider_records_verified_usage():
    payload = {
        "model": budgets.MODEL, "service_tier": "default",
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 20, "completion_tokens": 4},
    }
    budget = budgets.AnswerBudget(budgets.budget_proposal(1))
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as http:
        assert budgets.BudgetedAnswerClient(http, budget, "answer").complete(
            [{"role": "user", "content": "x"}],
        ) == "{}"
    assert budget.verified_usage["answer"] == [20, 4]


def test_budget_preview_and_wrong_approval_never_access_database_or_provider(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "require_clean_tree", lambda _: "a" * 40)
    monkeypatch.setattr(runner, "validate_local_benchmark", lambda _: None)
    monkeypatch.setattr(runner, "resolve_isolated_role", lambda _: SimpleNamespace(instance_id="eih-eval-012345abcdef"))
    monkeypatch.setattr(runner, "require_benchmark_execution", lambda *_: pytest.fail("opened database"))
    monkeypatch.setattr(runner, "open_provider_client", lambda *_: pytest.fail("opened provider"))
    digest = "89a0b6dee9d09b81db43bbe11e345f171217d05509d9e46fb449f1ff50fb2411"
    out = tmp_path / "fresh-results"
    args = ["runner", "--frozen-benchmark", "--publication-sha256", digest,
            "--isolated-evaluation", "--output-dir", str(out)]
    monkeypatch.setattr(sys, "argv", [*args, "--budget-preview"])
    runner.main()
    result = json.loads(capsys.readouterr().out)
    assert result["plan"]["budget"]["max_requests"] == 180
    assert result["plan"]["instance_id"] == "eih-eval-012345abcdef"
    assert not out.exists()
    monkeypatch.setattr(sys, "argv", [*args, "--approve-run-sha256", "0" * 64])
    with pytest.raises(SystemExit, match="2"):
        runner.main()
    assert "does not match" in capsys.readouterr().err and not out.exists()


def test_approved_answer_run_uses_verified_retrieval_and_external_results(tmp_path, monkeypatch, capsys):
    searches = []
    requests = []

    def search(question, count, *, mode):
        searches.append((question, count, mode))
        return []

    def respond(request):
        requests.append(request)
        if len(requests) % 2:
            content = {"answer": "Synthetic abstention", "citations": [], "insufficient_evidence": True}
        else:
            content = {
                "correctness": False, "groundedness": True, "citation_correctness": True,
                "unsupported_claims": False, "abstained": True, "abstention_appropriate": True,
                "rationale": "Synthetic judgment",
            }
        return httpx.Response(200, json={
            "model": budgets.MODEL, "service_tier": "default",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        })

    monkeypatch.setattr(runner, "require_clean_tree", lambda _: "a" * 40)
    monkeypatch.setattr(runner, "validate_local_benchmark", lambda _: None)
    monkeypatch.setattr(runner, "resolve_isolated_role", lambda _: SimpleNamespace(instance_id="eih-eval-012345abcdef"))
    monkeypatch.setattr(runner, "require_benchmark_execution", lambda _: SimpleNamespace(
        search=search, preflight=lambda: {"integrity": "independently_verified"},
    ))
    monkeypatch.setattr(runner, "open_provider_client",
                        lambda _: httpx.Client(transport=httpx.MockTransport(respond)))
    monkeypatch.setenv("EIH_ANSWER_API_KEY", "synthetic-only")
    out = tmp_path / "run"
    args = ["runner", "--frozen-benchmark", "--publication-sha256",
            "89a0b6dee9d09b81db43bbe11e345f171217d05509d9e46fb449f1ff50fb2411",
            "--isolated-evaluation", "--output-dir", str(out)]
    monkeypatch.setattr(sys, "argv", [*args, "--budget-preview"])
    runner.main()
    approved = json.loads(capsys.readouterr().out)["approval_sha256"]
    monkeypatch.setattr(sys, "argv", [*args, "--approve-run-sha256", approved])
    runner.main()
    report = json.loads((out / "answer_eval.json").read_text(encoding="utf-8"))
    assert len(searches) == len(report["per_question"]) == 45 and len(requests) == 90
    assert report["metadata"]["provider_attempts"] == {"answer": 45, "judge": 45}
    assert len((out / "per_question.jsonl").read_text(encoding="utf-8").splitlines()) == 45
    with pytest.raises(SystemExit):
        runner.main()
    assert len(requests) == 90
