import json
import unittest
from pathlib import Path

from pydantic import ValidationError

from contracts import (AgentResponse, AgentState, Approval, ApprovalRequest, Event, Evidence, PortfolioReview,
                       PrepPack, hash_evidence, suggestion_id)

SAMPLES = json.loads((Path(__file__).parent / "samples.json").read_text(encoding="utf-8"))


class ContractsTest(unittest.TestCase):
    def test_samples_match_and_survive_json(self):
        cases = [(Event, d) for d in SAMPLES["events"].values()]
        cases += [(AgentResponse, d) for d in SAMPLES["responses"].values()]
        cases += [(PrepPack, SAMPLES["pack"]), (Approval, SAMPLES["approval"]),
                  (ApprovalRequest, SAMPLES["approval_request"]), (PortfolioReview, SAMPLES["portfolio_review"])]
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

    def test_wrong_portfolio_suggestions_are_rejected(self):
        """#33: 제안은 공고 요건과 확인된 본인 근거만 인용한다."""
        review = SAMPLES["portfolio_review"]
        lead, undocumented, trim, new_work, back_up = review["suggestions"]

        def with_suggestion(matches=None, **changes):
            s = {**lead, **changes}
            s["suggestion_id"] = suggestion_id(s["kind"], s["requirement_ids"], s.get("document_location"))
            return {"suggestions": [s], **({"matches": matches} if matches else {})}

        def status(requirement_id, value, **more):
            return [{**m, "status": value, **more} if m["requirement_id"] == requirement_id else m
                    for m in review["matches"]]

        for label, case in {
            "확인 안 된 근거": with_suggestion(evidence_ids=["TEAM-README"]),
            "근거 없는 앞세우기": with_suggestion(evidence_ids=[]),
            "없는 요건": with_suggestion(requirement_ids=["no-such-requirement"]),
            "근거 없는 요건을 앞세움": with_suggestion(requirement_ids=["vector-db"]),
            "미확인 요건을 덧붙임": with_suggestion(requirement_ids=["rag-pipeline", "vector-db"]),
            "본인 진술만 있는 요건(P1)": with_suggestion(matches=status("rag-pipeline", "self_reported")),
            "제출용 문서를 근거로 인용(P1)": with_suggestion(
                evidence_ids=["PORTFOLIO-DOC"],
                matches=status("rag-pipeline", "partial", evidence_ids=["RAG-CHUNK", "PORTFOLIO-DOC"])),
            "근거가 있는 요건에 새 작업물": with_suggestion(kind="new_work", evidence_ids=[]),
            "요건을 붙인 줄일 것": with_suggestion(kind="trim", evidence_ids=[], document_location="프로젝트 3"),
            "위치 없는 줄일 것": with_suggestion(kind="trim", requirement_ids=[], evidence_ids=[]),
            "빈 위치": with_suggestion(kind="trim", requirement_ids=[], evidence_ids=[], document_location=" "),
            "앞세우기에 문서 위치": with_suggestion(document_location="프로젝트 1"),
            "같은 근거 두 번": with_suggestion(evidence_ids=["RAG-CHUNK", "RAG-CHUNK"]),
            "본인 진술만 있는 요건을 앞세움": with_suggestion(requirement_ids=["learning-science"],
                                                  evidence_ids=["TIL-LEARNING"]),
            "본인 진술만 있는 요건에 새 작업물": with_suggestion(kind="new_work", requirement_ids=["learning-science"],
                                                   evidence_ids=[]),
            "자료로 확인된 요건에 증명 보강": with_suggestion(kind="back_up"),
            "근거 없는 요건에 증명 보강": {"suggestions": [{**back_up, "requirement_ids": ["vector-db"],
                                                   "suggestion_id": suggestion_id("back_up", ["vector-db"])}]},
            "근거 없는 증명 보강": {"suggestions": [{**back_up, "evidence_ids": []}]},
            "다른 요건의 근거로 증명 보강": {"suggestions": [{**back_up, "evidence_ids": ["RAG-CHUNK"]}]},
            "문서 없이 줄일 것": {"document_id": None, "suggestions": [trim]},
            "정리 문서 없이 정리되지 않은 경험": {"document_id": None, "suggestions": [undocumented]},
            "같은 제안 두 번": {"suggestions": [lead, lead]},
            "직접 만든 ID": {"suggestions": [{**lead, "suggestion_id": "sg-mine"}]},
            "같은 요건 두 번": {"matches": [*review["matches"], review["matches"][0]]},
            "이미 정리된 경험": {"matches": [{**m, "documented_ids": ["PORTFOLIO-DOC"]} for m in review["matches"]]},
        }.items():
            with self.subTest(label):
                self.assertRejected(PortfolioReview, review, **case)
        documented = [{**m, "documented_ids": ["PORTFOLIO-DOC"]} for m in review["matches"]]
        PortfolioReview.model_validate({**review, "matches": documented, "suggestions": [lead, trim, new_work]})
        PortfolioReview.model_validate({**review, "document_id": None, "suggestions": [lead, new_work, back_up]})
        other_documented = [{**m, "documented_ids": ["NOTION-NOTE"]} if m["requirement_id"] == "vector-db" else m
                            for m in review["matches"]]  # 붙여넣은 문서는 없지만 다른 정리 문서는 받음
        PortfolioReview.model_validate({**review, "document_id": None, "matches": other_documented,
                                        "suggestions": [undocumented]})
        PortfolioReview.model_validate({**review, **with_suggestion(kind="emphasize", document_location="프로젝트 1")})
        til_documents_other = [{**m, "documented_ids": ["TIL-LEARNING"]} if m["requirement_id"] == "rag-pipeline" else m
                               for m in review["matches"]]  # #40: 다른 요건의 정리한 곳이 된 본인 기록도 근거다
        PortfolioReview.model_validate({**review, "matches": til_documents_other, "suggestions": [back_up]})

    def test_suggestion_id_ignores_version_text_and_chosen_evidence(self):
        """거절한 제안을 다시 내지 않으려면, 같은 대상이면 모델이 문구나 근거를 다르게 골라도 같은 ID여야 한다."""
        review = SAMPLES["portfolio_review"]
        lead = review["suggestions"][0]
        newer = PortfolioReview.model_validate({**review, "posting_version": 2, "suggestions": [
            {**lead, "text": "다른 문구", "evidence_ids": ["RAG-TABLE"]}]})
        self.assertEqual(newer.suggestions[0].suggestion_id, lead["suggestion_id"])
        self.assertEqual(suggestion_id("lead", ["rag-pipeline", "rag-pipeline"]), lead["suggestion_id"])
        self.assertNotEqual(suggestion_id("emphasize", ["rag-pipeline"]), lead["suggestion_id"])
        self.assertNotEqual(suggestion_id("trim", [], "프로젝트 3"), suggestion_id("trim", [], "프로젝트 4"))

    def test_evidence_hash_changes_only_with_content(self):
        def ev(i, version="v1", kind="commit"):
            return Evidence(evidence_id=i, version=version, kind=kind, author_id="author-01",
                            title="t", excerpt="e", location="l")
        base = hash_evidence([ev("a"), ev("b")])
        self.assertEqual(base, hash_evidence([ev("b"), ev("a")]))
        self.assertNotEqual(base, hash_evidence([ev("a")]))
        self.assertNotEqual(base, hash_evidence([ev("a"), ev("b", "v2")]))
        self.assertEqual(base, hash_evidence([ev("a"), ev("b"), ev("resume", kind="portfolio")]))  # 제출용 포트폴리오는 근거가 아니다
        self.assertNotEqual(base, hash_evidence([ev("a"), ev("b"), ev("notion-log", kind="til")]))  # 본인 기록은 근거다

    def test_readme_lists_every_state_value(self):
        readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
        section = readme.split("## 누가 무엇을 채우나")[1].split("##")[0]
        table = "\n".join(line for line in section.splitlines() if line.startswith("|"))
        for name in AgentState.__annotations__:
            self.assertEqual(table.count(f"`{name}`"), 1, name)


if __name__ == "__main__":
    unittest.main()
