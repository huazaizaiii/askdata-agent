import json
from pathlib import Path
import pytest
from askdata.agents.offline import parse
from askdata.harness.contracts import Rejected

CASES = json.loads(Path(__file__).with_name("cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["question"] for c in CASES])
def test_question(case):
    context = {"coverage": {"start": "2025-01-01", "end": "2026-03-29"}}
    expected = case["expected"]
    if expected is None:
        with pytest.raises(Rejected):
            parse(case["question"], context)
    else:
        plan, _ = parse(case["question"], context)
        assert expected.items() <= plan.model_dump().items()
