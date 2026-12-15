"""모델 대신 정해진 답을 내는 가짜로 시험한다. 실제로 요청하지 않는다."""
import unittest

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from backend.app.agents.fit_search import Quote, find_support, search
from contracts import Evidence, MatchStatus, Requirement

RAG = Requirement(requirement_id="rag", text="RAG 자료 전처리", level="required")
EVAL = Requirement(requirement_id="eval", text="LLM 평가 경험", level="required")


def evidence(key, excerpt, kind="commit"):
    return Evidence(evidence_id=key, version="1", kind=kind, author_id="me", title=key, excerpt=excerpt, location="x")


CHUNK = evidence("chunk", "feat: 제목 기준 청킹\n    return split(doc)")
NOTE = evidence("note", "오늘 LLM 평가 지표를 공부했다", kind="til")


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


def item(requirement_id, *quotes, status="confirmed"):
    return {"requirement_id": requirement_id, "status": status, "note": "이유",
            "quotes": [{"evidence_id": e, "text": t} for e, t in quotes]}


class FitSearchTest(unittest.TestCase):
    def run_model(self, *responses, requirements=(RAG,), items=(CHUNK, NOTE)):
        self.model = FakeModel(responses=list(responses), seen=[])
        return find_support(list(requirements), list(items), self.model)

    def test_tools_search_and_read_only_given_evidence(self):
        found = self.run_model(call("search_evidence", query="청킹 전처리"), call("read_evidence", evidence_id="chunk"),
                               call("read_evidence", evidence_id="other"),
                               answer(item("rag", ("chunk", "feat: 제목 기준 청킹"))))
        tool_results = [m[-1].content for m in self.model.seen[1:]]
        self.assertEqual(tool_results, ["[chunk] feat: 제목 기준 청킹",
                                        "[chunk] commit | chunk\nfeat: 제목 기준 청킹\n    return split(doc)",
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

    def test_no_checked_quote_means_unverified(self):
        found = self.run_model(answer(item("rag", ("chunk", "지어낸 줄"))))[0]
        self.assertEqual((found.match.status, found.match.evidence_ids), (MatchStatus.UNVERIFIED, []))

    def test_til_only_is_self_reported(self):
        found = self.run_model(answer(item("eval", ("note", "오늘 LLM 평가 지표를 공부했다"))), requirements=(EVAL,))
        self.assertEqual(found[0].match.status, MatchStatus.SELF_REPORTED)

    def test_missing_and_unknown_requirements(self):
        found = self.run_model(answer(item("other", ("chunk", "feat: 제목 기준 청킹"))), requirements=(RAG, EVAL))
        self.assertEqual([(s.match.requirement_id, s.match.status) for s in found],
                         [("rag", MatchStatus.UNVERIFIED), ("eval", MatchStatus.UNVERIFIED)])

    def test_unverified_answer_with_quotes_is_partial(self):
        """인용은 확인됐는데 모델이 unverified라고 하면 근거가 있으므로 일부 확인으로 본다."""
        found = self.run_model(answer(item("rag", ("chunk", "feat: 제목 기준 청킹"), status="unverified")))
        self.assertEqual(found[0].match.status, MatchStatus.PARTIAL)

    def test_no_model_call_without_requirements_or_evidence(self):
        self.assertEqual(find_support([], [CHUNK], FakeModel(responses=[])), [])
        team = evidence("readme", "팀 README", kind="team_doc")
        found = find_support([RAG], [team], FakeModel(responses=[]))
        self.assertEqual(found[0].match.status, MatchStatus.UNVERIFIED)

    def test_search_ranks_lines_with_more_words(self):
        items = [evidence("a", "청킹 함수"), evidence("b", "제목 기준 청킹 함수"), evidence("c", "배포")]
        self.assertEqual([(e.evidence_id, line) for e, line in search(items, "제목 청킹")],
                         [("b", "제목 기준 청킹 함수"), ("a", "청킹 함수")])
        self.assertEqual(search(items, "!"), [])


if __name__ == "__main__":
    unittest.main()
