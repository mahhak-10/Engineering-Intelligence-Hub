import json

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
