import json
import unittest
from pathlib import Path

from pydantic import ValidationError

from contracts import (AgentResponse, AgentState, Approval, ApprovalRequest, Event, Evidence, PrepPack,
                       hash_evidence)

SAMPLES = json.loads((Path(__file__).parent / "samples.json").read_text(encoding="utf-8"))


class ContractsTest(unittest.TestCase):
    def test_samples_match_and_survive_json(self):
        cases = [(Event, d) for d in SAMPLES["events"].values()]
        cases += [(AgentResponse, d) for d in SAMPLES["responses"].values()]
        cases += [(PrepPack, SAMPLES["pack"]), (Approval, SAMPLES["approval"]),
                  (ApprovalRequest, SAMPLES["approval_request"])]
        for model, data in cases:
            with self.subTest(model.__name__):
                self.assertEqual(model.model_validate(data).model_dump(mode="json"), data)

    def assertRejected(self, model, data, **changes):
        with self.assertRaises(ValidationError):
            model.model_validate({**data, **changes})

    def test_wrong_events_are_rejected(self):
        event = SAMPLES["events"]["작업물 추가"]
        self.assertRejected(Event, event, evidence_ids=[])
        self.assertRejected(Event, event, type="posting_received")
        self.assertRejected(Event, event, received_at="2026-12-17T10:00:00")  # 시간대 없음
        self.assertRejected(Event, event, postingId="edu-ai-service")  # 없는 이름

    def test_wrong_responses_are_rejected(self):
        r = SAMPLES["responses"]
        self.assertRejected(AgentResponse, r["ACTION"], citations=[])
        self.assertRejected(AgentResponse, r["ACTION"], pack_id=None)
        self.assertRejected(AgentResponse, r["SILENT"], pack_id="pack-001")
        self.assertRejected(AgentResponse, r["SILENT"], approval_status="pending")
        self.assertRejected(AgentResponse, r["HOLD"], ask_user=None)

    def test_pack_allows_questions_only_or_sentence_only(self):
        pack = SAMPLES["pack"]
        PrepPack.model_validate({**pack, "sentence": None})
        PrepPack.model_validate({**pack, "questions": []})
        self.assertRejected(PrepPack, pack, sentence=None, questions=[])
        self.assertRejected(PrepPack, pack, questions=pack["questions"][:2])

    def test_gap_requirement_needs_gap_and_old_packs_still_read(self):
        pack = SAMPLES["pack"]
        self.assertRejected(PrepPack, pack, gap=None)  # 가리키는 요건만 있고 보완점이 없다
        self.assertRejected(PrepPack, pack, gap_requirement_id="no-such-requirement")  # 팩에 없는 요건
        old = {k: v for k, v in pack.items() if k != "gap_requirement_id"}
        old["matches"] = [{k: v for k, v in m.items() if k != "documented_ids"} for m in pack["matches"]]
        read = PrepPack.model_validate(old)  # 새 값이 없는 이전 형식도 읽힌다
        self.assertIsNone(read.gap_requirement_id)
        self.assertEqual([m.documented_ids for m in read.matches], [[], []])

    def test_evidence_hash_changes_only_with_content(self):
        def ev(i, version="v1", kind="commit"):
            return Evidence(evidence_id=i, version=version, kind=kind, author_id="author-01",
                            title="t", excerpt="e", location="l")
        base = hash_evidence([ev("a"), ev("b")])
        self.assertEqual(base, hash_evidence([ev("b"), ev("a")]))
        self.assertNotEqual(base, hash_evidence([ev("a")]))
        self.assertNotEqual(base, hash_evidence([ev("a"), ev("b", "v2")]))
        self.assertEqual(base, hash_evidence([ev("a"), ev("b"), ev("notion", kind="portfolio")]))  # 정리 문서는 근거가 아니다

    def test_readme_lists_every_state_value(self):
        readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
        section = readme.split("## 누가 무엇을 채우나")[1].split("##")[0]
        table = "\n".join(line for line in section.splitlines() if line.startswith("|"))
        for name in AgentState.__annotations__:
            self.assertEqual(table.count(f"`{name}`"), 1, name)


if __name__ == "__main__":
    unittest.main()
