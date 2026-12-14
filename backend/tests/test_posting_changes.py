import json
from pathlib import Path
from unittest import TestCase

from backend.app.agents.posting_changes import changed_requirement_ids
from contracts import Posting, Requirement, RequirementLevel

EXAMPLES = Path(__file__).resolve().parents[2] / "data" / "examples"


class PostingChangesTest(TestCase):
    @classmethod
    def setUpClass(cls):
        requirements = json.loads((EXAMPLES / "jobs" / "requirements.json").read_text(encoding="utf-8"))
        expected = json.loads((EXAMPLES / "expected" / "expected.json").read_text(encoding="utf-8"))
        cls.expected_changes = expected["posting_changes"]
        cls.postings = {}
        for name, rows in requirements["postings"].items():
            raw_text = (EXAMPLES / "jobs" / name).read_text(encoding="utf-8")
            header = dict(line.split(": ", 1) for line in raw_text.split("---", 2)[1].strip().splitlines())
            cls.postings[name] = Posting(
                posting_id=header["posting_id"],
                version=int(header["version"]),
                company=header["company"],
                position=header["position"],
                raw_text=raw_text,
                requirements=[Requirement.model_validate(row) for row in rows],
            )

    def test_example_transitions_follow_answer_key(self):
        for change in self.expected_changes:
            with self.subTest(before=change["from"], after=change["to"]):
                self.assertEqual(
                    changed_requirement_ids(self.postings[change["from"]], self.postings[change["to"]]),
                    change["changed_requirement_ids"],
                )

    def test_duplicate_and_older_version_have_no_changes(self):
        v2 = self.postings["learning-agent-junior-v2.md"]
        v3 = self.postings["learning-agent-junior-v3.md"]
        self.assertEqual(changed_requirement_ids(v2, v2.model_copy(deep=True)), [])
        self.assertEqual(changed_requirement_ids(v3, v2), [])

    def test_same_version_with_missing_requirements_is_not_duplicate(self):
        v2 = self.postings["learning-agent-junior-v2.md"]
        missing = self.postings["learning-agent-junior-v2-missing.md"]
        self.assertEqual(missing.version, v2.version)
        self.assertEqual(missing.requirements, [])
        self.assertEqual(
            changed_requirement_ids(v2, missing), [requirement.requirement_id for requirement in v2.requirements],
        )

    def test_first_posting_returns_all_ids_in_current_order(self):
        posting = self.postings["learning-agent-junior-v2.md"]
        self.assertEqual(
            changed_requirement_ids(None, posting), [requirement.requirement_id for requirement in posting.requirements],
        )

    def test_text_normalization_and_change_order(self):
        base = self.postings["learning-agent-junior-v1.md"]
        same = Requirement(requirement_id="same", level=RequirementLevel.REQUIRED, text="Python 개발")
        edited = Requirement(requirement_id="edited", level=RequirementLevel.REQUIRED, text="API 개발")
        removed_first = Requirement(requirement_id="removed-1", level=RequirementLevel.REQUIRED, text="Docker")
        removed_second = Requirement(requirement_id="removed-2", level=RequirementLevel.REQUIRED, text="배포")
        added = Requirement(requirement_id="added", level=RequirementLevel.PREFERRED, text="데이터 분석")
        previous = base.model_copy(update={"requirements": [removed_first, same, edited, removed_second]})
        current = base.model_copy(update={"requirements": [
            added,
            same.model_copy(update={"text": " Ｐｙｔｈｏｎ\n\t개발 "}),
            edited.model_copy(update={"text": "API 운영"}),
        ]})
        self.assertEqual(changed_requirement_ids(previous, current), ["added", "edited", "removed-1", "removed-2"])
