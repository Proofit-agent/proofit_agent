"""모델 대신 정해진 답을 내는 가짜로 시험한다. 실제로 요청하지 않는다."""
import unittest
from unittest import mock

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from backend.app.agents.base import AgentFailure
from backend.app.agents.fit_search import NEARBY, FitSearchError, Quote, document_only_ids, find_support, search
from backend.tests.test_retrieval import FakeEmbeddings
from contracts import Evidence, MatchStatus, Requirement, RequirementLevel

RAG = Requirement(requirement_id="rag", text="RAG 자료 전처리", level="required")
EVAL = Requirement(requirement_id="eval", text="LLM 평가 경험", level="required")


def evidence(key, excerpt, kind="commit"):
    return Evidence(evidence_id=key, version="1", kind=kind, author_id="me", title=key, excerpt=excerpt, location="x")


CHUNK = evidence("chunk", "feat: 제목 기준 청킹\n    return split(doc)")
NOTE = evidence("note", "오늘 LLM 평가 지표를 공부했다", kind="til")
DOC = evidence("resume", "## 프로젝트\n제목 기준으로 문서를 나눠 검색 품질을 높였다", kind="portfolio")  # 제출용 포트폴리오


class FakeModel(FakeMessagesListChatModel):
    """도구를 부르는 답을 차례로 낸다. 모델이 받은 메시지를 남긴다."""
    seen: list = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(messages)
        return super()._generate(messages, *args, **kwargs)


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def answer(*items):
    return call("_Answer", requirements=list(items))


def review(*approved, missing=()):
    """인용 확인 단계의 답. approved 번호만 모든 작업의 직접 근거라고 답한다. missing은 작업이 빠진 요건 번호다."""
    return call("_Review", scopes=[{"requirement": n, "missing": ["빠진 작업"] if n in missing else []} for n in range(20)],
                verdicts=[{"index": n, "direct": list(range(9)) if n in approved else [], "supporting": [],
                           "contradicted": [], "others": []} for n in range(40)])


APPROVE_ALL = review(*range(20))


def item(requirement_id, *quotes, status="confirmed", documented=()):
    return {"requirement_id": requirement_id, "status": status, "note": "이유",
            "tasks": [requirement_id],
            "quotes": [{"evidence_id": e, "text": t} for e, t in quotes],
            "documented": [{"evidence_id": e, "text": t} for e, t in documented]}


def full_answer(requirements, *items):
    """요건마다 하나씩 답한다. items에 없는 요건은 미확인이라고 답한다."""
    given = {i["requirement_id"] for i in items}
    return answer(*items, *(item(r.requirement_id, status="unverified") for r in requirements
                            if r.requirement_id not in given))


class FitSearchTest(unittest.TestCase):
    def run_model(self, *responses, requirements=(RAG,), items=(CHUNK, NOTE), documents=(), reviewed=APPROVE_ALL):
        """responses 뒤에 인용 확인 답(reviewed)을 붙인다. 남은 인용이 없으면 확인 단계는 불리지 않는다."""
        self.model = FakeModel(responses=[*responses, reviewed], seen=[])
        return find_support(list(requirements), list(items), self.model, list(documents))

    def test_tools_search_and_read_only_given_evidence(self):
        found = self.run_model(call("search_evidence", query="청킹 전처리"), call("read_evidence", evidence_id="chunk"),
                               call("read_evidence", evidence_id="other"),
                               answer(item("rag", ("chunk", "feat: 제목 기준 청킹"))))
        tool_results = [m[-1].content for m in self.model.seen[1:4]]  # 마지막은 인용 확인 단계
        self.assertEqual(tool_results, ["[chunk] feat: 제목 기준 청킹",
                                        "[chunk] commit | 제목(인용 불가): chunk\nfeat: 제목 기준 청킹\n    return split(doc)",
                                        "그런 근거는 없다."])
        self.assertEqual(found[0].match.status, MatchStatus.CONFIRMED)
        self.assertEqual(found[0].quotes, [Quote("chunk", "feat: 제목 기준 청킹")])

    def test_quotes_must_be_one_original_line(self):
        """고쳐 쓴 줄, 두 줄을 합친 것, 없는 근거는 버린다. 공백·전각 차이는 원문 줄로 바꿔 돌려준다."""
        found = self.run_model(answer(item(
            "rag", ("chunk", "feat: 제목 기준으로 청킹"), ("chunk", "feat: 제목 기준 청킹 return split(doc)"),
            ("teammate", "feat: 제목 기준 청킹"), ("chunk", "return  split(doc)"))))[0]
        self.assertEqual(found.quotes, [Quote("chunk", "    return split(doc)")])
        self.assertIn("3개", found.match.note)

    def test_id_prefix_copied_from_tool_output_is_removed(self):
        """도구 출력의 [ID]를 붙여 옮긴 줄은 떼고 확인한다. 제목 머리줄이나 다른 근거의 ID는 원문이 아니다."""
        found = self.run_model(answer(item(
            "rag", ("chunk", "[chunk] feat: 제목 기준 청킹"), ("chunk", "[chunk] commit | 제목(인용 불가): chunk"),
            ("chunk", "[note] feat: 제목 기준 청킹"))))[0]
        self.assertEqual(found.quotes, [Quote("chunk", "feat: 제목 기준 청킹")])
        self.assertIn("2개", found.match.note)

    def test_no_checked_quote_means_unverified(self):
        found = self.run_model(answer(item("rag", ("chunk", "지어낸 줄"))))[0]
        self.assertEqual((found.match.status, found.match.evidence_ids), (MatchStatus.UNVERIFIED, []))

    def test_til_only_is_self_reported(self):
        found = self.run_model(answer(item("eval", ("note", "오늘 LLM 평가 지표를 공부했다"))), requirements=(EVAL,))
        self.assertEqual(found[0].match.status, MatchStatus.SELF_REPORTED)

    def test_missing_requirement_is_asked_again(self):
        """요건 일부만 담은 답이면 빠진 요건만 한 번 더 묻고 합친다. 이미 받은 답은 바꾸지 않는다."""
        found = self.run_model(answer(item("rag", ("chunk", "feat: 제목 기준 청킹"))),
                               answer(item("eval", ("note", "오늘 LLM 평가 지표를 공부했다")), item("rag", status="unverified")),
                               requirements=(RAG, EVAL))
        self.assertEqual([(s.match.requirement_id, s.match.status) for s in found],
                         [("rag", MatchStatus.CONFIRMED), ("eval", MatchStatus.SELF_REPORTED)])
        self.assertEqual(len(self.model.seen), 3)  # 첫 답, 다시 물은 답, 인용 확인
        again = self.model.seen[1]
        self.assertIn('"eval"', again[-1].content)
        self.assertNotIn('"rag"', again[-1].content)
        self.assertGreater(len(again), len(self.model.seen[0]))  # 읽은 근거가 남은 대화에 이어서 묻는다

    def test_requirement_missing_twice_is_a_failure(self):
        """다시 물어도 빠지면 미확인으로 두지 않고 실패로 알린다. 모르는 요건 ID는 답으로 세지 않는다."""
        other = answer(item("other", ("chunk", "feat: 제목 기준 청킹")))
        for first in (other, answer()):
            with self.subTest(first=first), self.assertRaises(FitSearchError):
                self.run_model(first, other, requirements=(RAG, EVAL))
            self.assertEqual(len(self.model.seen), 2)

    def test_unverified_answer_stays_unverified(self):
        """#32 리뷰(P1): 모델이 unverified라고 답하면 원문에 있는 줄을 붙였어도 올리지 않는다."""
        found = self.run_model(answer(item("rag", ("chunk", "feat: 제목 기준 청킹"), status="unverified")))[0]
        self.assertEqual((found.match.status, found.match.evidence_ids, found.quotes), (MatchStatus.UNVERIFIED, [], []))
        self.assertEqual(len(self.model.seen), 1)  # 남은 인용이 없어 확인 단계를 부르지 않는다

    def test_unrelated_quote_is_dropped_by_review(self):
        """#32 리뷰(P1): 원문에 있어도 요건과 무관한 줄이면 confirmed라도 버리고 미확인이다."""
        readme = evidence("readme-fix", "docs: update README title")
        found = self.run_model(answer(item("rag", ("readme-fix", "docs: update README title"))),
                               items=(CHUNK, readme), reviewed=review())[0]
        self.assertEqual((found.match.status, found.match.evidence_ids), (MatchStatus.UNVERIFIED, []))
        asked = self.model.seen[-1][-1].content
        self.assertIn("RAG 자료 전처리", asked)
        self.assertIn("docs: update README title", asked)

    def test_review_replaces_background_only_with_verified_first_line(self):
        log = evidence("log", "feat: 요청별 서버 로그 기록\n원인 파악이 어렵다")
        req = Requirement(requirement_id="ops", text="로그와 비용 관리", level="required")
        response = answer(item("ops", ("log", "원인 파악이 어렵다")))
        found = self.run_model(response, requirements=(req,), items=(log,), reviewed=review(1))[0]
        self.assertEqual(found.quotes, [Quote("log", "feat: 요청별 서버 로그 기록")])
        self.assertEqual(found.match.status, MatchStatus.PARTIAL)
        self.assertNotIn("이유", found.match.note)
        rejected = self.run_model(response, requirements=(req,), items=(log,), reviewed=review())[0]
        self.assertEqual(rejected.match.status, MatchStatus.UNVERIFIED)
        self.assertEqual(rejected.quotes, [])

    def test_complementary_commits_reviewed_for_each_requirement(self):
        table = evidence("table", "feat: 표 행 복원\n헤더가 누락됨")
        quotes = (("chunk", "return split(doc)"), ("table", "헤더가 누락됨"))
        rag, other = self.run_model(answer(item("rag", *quotes, status="partial"), item("eval", *quotes)),
                                    requirements=(RAG, EVAL), items=(CHUNK, table), reviewed=review(4, 5))
        self.assertEqual(rag.quotes, [Quote("chunk", "feat: 제목 기준 청킹"), Quote("table", "feat: 표 행 복원")])
        self.assertEqual(rag.match.status, MatchStatus.PARTIAL)
        self.assertEqual(other.match.status, MatchStatus.UNVERIFIED)
        self.assertEqual(other.quotes, [])

    def test_dropped_source_lowers_confirmed_only_when_a_task_loses_its_evidence(self):
        """#146: 커밋 하나가 검토에서 빠져도 필수 작업의 직접 근거가 남으면 확인됨이다. 작업 하나가 근거를 잃으면 일부다."""
        table = evidence("table", "feat: 표 행 복원\n헤더가 누락됨")
        quotes = (("chunk", "feat: 제목 기준 청킹"), ("table", "feat: 표 행 복원"))
        one = item("rag", *quotes)
        two = {**one, "tasks": ["청킹", "표 복원"]}
        for claim, grades, status in ((one, ((0,), ()), MatchStatus.CONFIRMED), (two, ((0,), ()), MatchStatus.PARTIAL),
                                      (two, ((0,), (1,)), MatchStatus.CONFIRMED)):
            with self.subTest(tasks=claim["tasks"], grades=grades):
                reviewed = call("_Review", scopes=[{"requirement": 0, "missing": []}], verdicts=[
                    {"index": n, "direct": list(d), "supporting": [], "contradicted": [], "others": []} for n, d in enumerate(grades)])
                found = self.run_model(answer(claim), items=(CHUNK, table), reviewed=reviewed)[0]
                self.assertEqual(found.match.status, status)
                self.assertEqual(found.match.evidence_ids, ["chunk", "table"] if grades[1] else ["chunk"])

    def test_no_fallback_from_fabricated_quote_or_til(self):
        note = evidence("til", "청킹 구현\n학습 중", kind="til")
        found = self.run_model(answer(item("rag", ("chunk", "없는 줄"), ("til", "학습 중"))),
                               items=(CHUNK, note), reviewed=review(1, 2))[0]
        self.assertEqual(found.quotes, [])
        self.assertEqual(found.match.status, MatchStatus.UNVERIFIED)

    def test_review_keeps_only_approved_quotes(self):
        found = self.run_model(answer(item("rag", ("chunk", "feat: 제목 기준 청킹"), ("chunk", "return split(doc)"))),
                               reviewed=review(0))[0]
        self.assertEqual(found.quotes, [Quote("chunk", "feat: 제목 기준 청킹")])
        self.assertEqual(found.match.status, MatchStatus.CONFIRMED)

    def test_model_note_is_replaced_when_quotes_are_dropped(self):
        """#32 리뷰(P1): 인용을 버렸으면 모델이 쓴 성과 문구가 note에 남지 않는다. 다 확인되면 모델 note를 쓴다."""
        claim = {"requirement_id": "rag", "status": "confirmed", "note": "색인을 구현해 90% 개선했다",
                 "tasks": ["청킹"],
                 "quotes": [{"evidence_id": "chunk", "text": "벡터 색인을 구현했다"}]}
        found = self.run_model(call("_Answer", requirements=[claim]))[0]
        self.assertEqual(found.match.status, MatchStatus.UNVERIFIED)
        self.assertNotIn("90%", found.match.note)
        self.assertIn("1개", found.match.note)
        partly = {**claim, "quotes": [*claim["quotes"], {"evidence_id": "chunk", "text": "feat: 제목 기준 청킹"}]}
        found = self.run_model(call("_Answer", requirements=[partly]))[0]
        self.assertEqual(found.match.evidence_ids, ["chunk"])
        self.assertNotIn("90%", found.match.note)
        kept = {**claim, "note": "제목 기준 청킹을 했다", "quotes": [{"evidence_id": "chunk", "text": "feat: 제목 기준 청킹"}]}
        self.assertEqual(self.run_model(call("_Answer", requirements=[kept]))[0].match.note, "제목 기준 청킹을 했다")

    def test_note_number_must_be_in_kept_quotes(self):
        """#32 Codex 리뷰(P1): 인용이 모두 확인돼도 note의 수치가 인용 줄에 없으면 서버 문구로 바꾼다."""
        made_up = {"requirement_id": "rag", "status": "confirmed", "note": "제목 기준 청킹으로 검색 품질을 90% 높였다",
                   "tasks": ["청킹"],
                   "quotes": [{"evidence_id": "chunk", "text": "feat: 제목 기준 청킹"}]}
        found = self.run_model(call("_Answer", requirements=[made_up]))[0]
        self.assertEqual((found.match.status, found.match.evidence_ids), (MatchStatus.CONFIRMED, ["chunk"]))
        self.assertNotIn("90", found.match.note)
        cost = evidence("cost", "토큰/문항 5,667 → 2,236")
        quoted = {**made_up, "note": "토큰을 5667에서 2,236으로 줄였다",
                  "quotes": [{"evidence_id": "cost", "text": "토큰/문항 5,667 → 2,236"}]}
        found = self.run_model(call("_Answer", requirements=[quoted]), items=(cost,))[0]
        self.assertEqual(found.match.note, "토큰을 5667에서 2,236으로 줄였다")  # 인용 줄에 있는 수치는 그대로 쓴다

    def test_malformed_review_is_an_agent_failure(self):
        with self.assertRaises(FitSearchError):
            self.run_model(answer(item("rag", ("chunk", "feat: 제목 기준 청킹"))), reviewed=AIMessage(content="몰라요"))

    def test_no_answer_is_an_agent_failure(self):
        """모델이 답을 내지 않으면 모두 미확인으로 바꾸지 않고 실패로 알린다. 총괄이 HOLD로 다시 보내게 한다."""
        from langgraph.errors import GraphRecursionError

        self.assertTrue(issubclass(FitSearchError, AgentFailure))
        for result in ({"messages": []}, GraphRecursionError("한도")):
            with self.subTest(type(result).__name__):
                agent = mock.Mock(**{"invoke.side_effect" if isinstance(result, Exception) else
                                     "invoke.return_value": result})
                with mock.patch("deepagents.create_deep_agent", return_value=agent):
                    with self.assertRaises(FitSearchError):
                        find_support([RAG], [CHUNK], FakeModel(responses=[]))

    def test_no_model_call_without_requirements_or_evidence(self):
        self.assertEqual(find_support([], [CHUNK], FakeModel(responses=[])), [])
        team = evidence("readme", "팀 README", kind="team_doc")
        found = find_support([RAG], [team], FakeModel(responses=[]))
        self.assertEqual(found[0].match.status, MatchStatus.UNVERIFIED)

    def test_documented_ids_come_from_checked_document_lines(self):
        """제출용 포트폴리오의 줄과 같은 인용만 documented_ids에 넣는다. 포트폴리오는 근거나 상태에 쓰지 않는다."""
        found = self.run_model(
            call("search_documents", query="청킹 문서"), call("read_document", document_id="resume"),
            answer(item("rag", ("chunk", "feat: 제목 기준 청킹"),
                        documented=[("resume", "제목 기준으로 문서를 나눠 검색 품질을 높였다"),
                                    ("resume", "지어낸 줄"), ("chunk", "feat: 제목 기준 청킹")]),
                   item("eval", ("resume", "제목 기준으로 문서를 나눠 검색 품질을 높였다"),
                        documented=[("resume", "제목 기준으로 문서를 나눠 검색 품질을 높였다")])),
            requirements=(RAG, EVAL), documents=(DOC,))
        tool_results = [m[-1].content for m in self.model.seen[1:3]]
        self.assertEqual(tool_results[0], "[resume] 제목 기준으로 문서를 나눠 검색 품질을 높였다")
        self.assertTrue(tool_results[1].startswith("[resume] portfolio | 제목(인용 불가): resume"))
        rag, eval_ = (s.match for s in found)
        self.assertEqual((rag.status, rag.evidence_ids, rag.documented_ids),
                         (MatchStatus.CONFIRMED, ["chunk"], ["resume"]))
        # 제출용 포트폴리오를 근거처럼 인용해도 근거로 쓰지 않는다. 적혀 있는 위치로만 남는다
        self.assertEqual((eval_.status, eval_.evidence_ids, eval_.documented_ids),
                         (MatchStatus.UNVERIFIED, [], ["resume"]))

    def test_document_tools_only_with_documents(self):
        """포트폴리오 문서도 본인 기록도 없으면 문서 도구도 없다. 팀 문서는 정리한 곳으로 받지 않는다."""
        found = self.run_model(call("search_documents", query="청킹"), answer(item("rag", documented=[
            ("readme", "팀 README")])), items=(CHUNK,), documents=(evidence("readme", "팀 README", kind="team_doc"),))
        self.assertNotIn("[readme]", self.model.seen[1][-1].content)
        self.assertEqual(found[0].match.documented_ids, [])

    def test_own_record_is_a_documented_place(self):
        """#37: TIL·노션 기록 같은 본인 기록도 정리한 곳이다. 근거로 인용하면 본인 진술이고, 정리 위치에도 남는다."""
        log = evidence("notion-log", "## RAG 작업 일지\n제목 기준 청킹으로 문서를 나눴다", kind="til")
        found = self.run_model(
            call("search_documents", query="청킹"),
            answer(item("rag", ("chunk", "feat: 제목 기준 청킹"), documented=[("notion-log", "제목 기준 청킹으로 문서를 나눴다")]),
                   item("eval", ("notion-log", "제목 기준 청킹으로 문서를 나눴다"))),
            requirements=(RAG, EVAL), items=(CHUNK, log))
        self.assertIn("[notion-log] 제목 기준 청킹으로 문서를 나눴다", self.model.seen[1][-1].content)
        rag, eval_ = (s.match for s in found)
        self.assertEqual((rag.status, rag.evidence_ids, rag.documented_ids),
                         (MatchStatus.CONFIRMED, ["chunk"], ["notion-log"]))
        self.assertEqual((eval_.status, eval_.evidence_ids), (MatchStatus.SELF_REPORTED, ["notion-log"]))

    def test_list_shows_every_given_evidence(self):
        """검색어가 원문 낱말과 달라도 어떤 근거가 있는지 볼 수 있다. 넘겨받은 근거만 보인다."""
        self.run_model(call("list_evidence"), answer(item("rag")))
        self.assertEqual(self.model.seen[1][-1].content,
                         "[chunk] commit | 제목(인용 불가): chunk | 첫 줄: feat: 제목 기준 청킹\n"
                         "[note] til | 제목(인용 불가): note | 첫 줄: 오늘 LLM 평가 지표를 공부했다")

    def test_search_with_embeddings_finds_different_words(self):
        """#42: 임베딩을 넘기면 벡터+BM25로 찾는다. 낱말이 겹치지 않아도 뜻이 가까운 근거의 줄을 보여 준다."""
        deploy = evidence("deploy", "fix: 컨테이너 시작 순서 고침")
        self.assertEqual(search([CHUNK, deploy], "docker 운영"), [])
        found = search([CHUNK, deploy], "docker 운영", FakeEmbeddings())
        self.assertEqual(found[0], (deploy, "fix: 컨테이너 시작 순서 고침"))
        self.model = FakeModel(responses=[call("search_evidence", query="전처리 경험"), answer(item("rag"))], seen=[])
        find_support([RAG], [deploy, CHUNK], self.model, embeddings=FakeEmbeddings())
        # 벡터로만 찾은 줄은 낱말이 겹치지 않는다고 표시한다(#44 리뷰)
        shown = self.model.seen[1][-1].content.splitlines()
        self.assertEqual(shown[:3], ["낱말이 겹치는 줄은 없다.", NEARBY, "[chunk] feat: 제목 기준 청킹"])

    def test_lines_found_only_by_vector_are_marked(self):
        """관계없는 검색어에도 벡터는 가장 가까운 조각을 돌려준다. 낱말이 겹치는 줄을 먼저, 나머지는 표시 뒤에 둔다."""
        deploy = evidence("deploy", "fix: 컨테이너 시작 순서 고침")
        self.model = FakeModel(responses=[call("search_evidence", query="청킹 docker"), answer(item("rag"))], seen=[])
        find_support([RAG], [CHUNK, deploy], self.model, embeddings=FakeEmbeddings())
        shown = self.model.seen[1][-1].content.splitlines()
        self.assertEqual(shown[0], "[chunk] feat: 제목 기준 청킹")
        self.assertEqual(shown[1], NEARBY)
        self.assertIn("[deploy] fix: 컨테이너 시작 순서 고침", shown[2:])
        self.run_model(call("search_evidence", query="청킹"), answer(item("rag")))  # BM25만 쓰면 표시가 없다
        self.assertNotIn(NEARBY, self.model.seen[1][-1].content)

    def test_search_ignores_one_trailing_letter(self):
        """조사나 어미가 붙은 검색어도 찾는다. 두 글자 낱말은 그대로 찾는다."""
        self.assertEqual([e.evidence_id for e, _ in search([CHUNK, NOTE], "청킹을 평가한")], ["chunk", "note"])
        self.assertEqual(search([CHUNK], "청킹x"), search([CHUNK], "청킹"))
        self.assertEqual(search([evidence("a", "배포")], "배"), [])

    def test_search_ranks_lines_with_more_words(self):
        items = [evidence("a", "청킹 함수"), evidence("b", "제목 기준 청킹 함수"), evidence("c", "배포")]
        self.assertEqual([(e.evidence_id, line) for e, line in search(items, "제목 청킹")],
                         [("b", "제목 기준 청킹 함수"), ("a", "청킹 함수")])
        self.assertEqual(search(items, "!"), [])


if __name__ == "__main__":
    unittest.main()


class DocumentOnlyTest(unittest.TestCase):
    """S05: 제출 자료처럼 문서만 갖추면 되는 요건을 가린다."""

    def ask(self, *verdicts):
        model = FakeModel(responses=[call("_DocumentAnswer", requirements=[
            {"requirement_id": i, "document_only": d} for i, d in verdicts])], seen=[])
        docs = Requirement(requirement_id="project-docs", text="이력서와 프로젝트 자료 제출", level=RequirementLevel.REQUIRED)
        found = document_only_ids([docs, RAG], model)
        return found, model

    def test_keeps_only_asked_requirements_marked_document_only(self):
        found, model = self.ask(("project-docs", True), ("rag", False), ("other", True))
        self.assertEqual(found, {"project-docs"})
        self.assertIn("이력서와 프로젝트 자료 제출", str(model.seen[0][-1].content))

    def test_no_requirements_no_model_call(self):
        model = FakeModel(responses=[], seen=[])
        self.assertEqual(document_only_ids([], model), set())
        self.assertEqual(model.seen, [])
