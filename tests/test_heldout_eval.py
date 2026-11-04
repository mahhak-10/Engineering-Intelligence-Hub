import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_heldout_abstention_questions_are_separate_and_balanced():
    heldout = json.loads((ROOT / "evaluation/heldout_abstention_v0.1.json").read_text())
    frozen = json.loads((ROOT / "evaluation/questions.json").read_text())
    questions = heldout["questions"]
    assert len(questions) == 30
    assert sum(question["answerable"] for question in questions) == 20
    assert sum(not question["answerable"] for question in questions) == 10
    assert not ({q["id"] for q in questions} & {q["id"] for q in frozen})
    for question in questions:
        if question["answerable"]:
            assert question["expected_sources"]
            assert question["reference_answer"]
            assert all((ROOT / path).is_file() for path in question["expected_sources"])
        else:
            assert question["expected_sources"] == []
            assert question["unanswerable_reason"]
