"""채팅 응답(#95). 모델은 대체하고, 고른 행동을 원문과 맞춰 받는지와 API의 입력 한도를 본다."""
import os
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.app.agents import chat
from backend.app.agents.chat import ChatMessage, _Turn, respond
from backend.app.api.live import create_live_app

POSTING = "가상 기업 데이터 분석가 채용. 자격 요건: SQL로 데이터를 집계하고 대시보드를 만든 경험. " * 3


def turn(**fields) -> _Turn:
    base = dict(reply="네.", action="none", source_index=-1, company="", position="", title="", query="", url="")
    return _Turn(**(base | fields))


def model(result: _Turn) -> MagicMock:
    llm = MagicMock()
    llm.with_structured_output.return_value.invoke.return_value = result
    return llm


def say(*texts: str) -> list[ChatMessage]:
    return [ChatMessage(role="user" if i % 2 == 0 else "assistant", content=t) for i, t in enumerate(texts)]


class RespondTest(unittest.TestCase):
    def test_off_topic_is_redirected_without_followup_or_action(self):
        llm = model(turn(action="out_of_scope", reply="점심은 피자!", source_index=0, query="피자"))
        reply = respond(say(POSTING, "어떤 부분을 볼까요?", "점심 뭐 먹지?"), llm)
        self.assertIsNone(reply.action)
        self.assertIn("취업", reply.reply)
        self.assertNotIn("피자", reply.reply)
        llm.with_structured_output.return_value.invoke.assert_called_once()

    def test_laughter_alone_needs_no_model(self):
        with patch.object(chat, "default_llm") as factory:
            reply = respond(say("ㅋㅋㅋ ㅎㅎ"))
            self.assertIsNone(reply.action)
            self.assertTrue(reply.reply)
            factory.assert_not_called()

    def test_contextual_followup_and_distress_stay_in_chat(self):
        for messages in (say("내일 면접이야", "어떤 준비가 필요하세요?", "점심은 뭘 먹지?"),
                         say("취업 준비가 힘들어 ㅠㅠ"), say("파이썬이 뭐야? ㅋㅋ")):
            llm = model(turn(reply="상담 답변"))
            self.assertEqual(respond(messages, llm).reply, "상담 답변")
            llm.with_structured_output.return_value.invoke.assert_called_once()

    def test_plain_answer_has_no_action(self):
        reply = respond(say("포트폴리오는 어떻게 써요?"), model(turn(reply="본인이 맡은 일부터 적어요.")))
        self.assertEqual((reply.reply, reply.action), ("본인이 맡은 일부터 적어요.", None))

    def test_posting_analysis_points_to_the_pasted_message(self):
        llm = model(turn(reply="분석할게요.", action="analyze_posting", source_index=0,
                         company=" 가상 기업 ", position="데이터 분석가"))
        reply = respond(say(POSTING), llm)
        self.assertEqual(reply.action.model_dump(include={"type", "source_index", "company", "position"}),
                         {"type": "analyze_posting", "source_index": 0, "company": "가상 기업",
                          "position": "데이터 분석가"})
        # 원문은 모델에 번호를 붙여 보내고, 시스템 지시가 맨 앞에 온다
        prompt = llm.with_structured_output.return_value.invoke.call_args.args[0]
        self.assertEqual(prompt[0][0], "system")
        self.assertEqual(prompt[1], ("human", "[0] " + POSTING))

    def test_posting_analysis_without_the_posting_asks_for_it(self):
        for index in (0, 1, 5, -1):  # 짧은 요청 문장, 답 메시지, 없는 번호
            reply = respond(say("이 공고 분석해 줘", "네"), model(turn(reply="분석할게요.",
                                                                    action="analyze_posting", source_index=index)))
            self.assertIsNone(reply.action)
            self.assertEqual(reply.reply, chat.MISSING["analyze_posting"])

    def test_records_need_enough_original_text(self):
        record = "고객 인터뷰 12건을 정리해 불편 사항을 세 가지로 묶었다."
        ok = respond(say(record), model(turn(action="add_til", source_index=0, title="인터뷰 정리")))
        self.assertEqual((ok.action.type, ok.action.source_index, ok.action.title), ("add_til", 0, "인터뷰 정리"))
        short = respond(say("기록 저장해 줘"), model(turn(action="add_til", source_index=0)))
        self.assertEqual((short.action, short.reply), (None, chat.MISSING["add_til"]))
        portfolio = respond(say(record), model(turn(action="add_portfolio", source_index=0)))
        self.assertEqual((portfolio.action, portfolio.reply), (None, chat.MISSING["add_portfolio"]))
        self.assertEqual(respond(say(POSTING), model(turn(action="add_portfolio", source_index=0))).action.type,
                         "add_portfolio")

    def test_github_url_must_be_what_the_user_wrote(self):
        said = "내 저장소 https://github.com/me/survey 추가해 줘"
        ok = respond(say(said), model(turn(action="add_github", url="https://github.com/me/survey")))
        self.assertEqual(ok.action.url, "https://github.com/me/survey")
        for url in ("https://github.com/other/repo", "http://github.com/me/survey", "https://evil.example/me"):
            dropped = respond(say(said), model(turn(reply="추가할게요.", action="add_github", url=url)))
            self.assertEqual((dropped.action, dropped.reply), (None, chat.MISSING["add_github"]))

    def test_check_github_needs_no_input(self):
        """#118: 새 작업 확인은 등록한 프로필로 한다. 모델이 주소나 원문 번호를 채워도 버린다."""
        reply = respond(say("오늘 올린 커밋 반영해 줘"), model(turn(reply="새 작업을 확인할게요.", action="check_github",
                                                               url="https://github.com/other", source_index=0)))
        self.assertEqual(reply.action.model_dump(), {"type": "check_github", "source_index": -1, "company": "",
                                                     "position": "", "title": "", "query": "", "url": ""})
        self.assertEqual(reply.reply, "새 작업을 확인할게요.")

    def test_find_postings_needs_no_source(self):
        reply = respond(say("마케팅 공고 보여 줘"), model(turn(action="find_postings", query="마케팅")))
        self.assertEqual((reply.action.type, reply.action.query, reply.action.source_index),
                         ("find_postings", "마케팅", -1))


class ChatApiTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL="", COOKIE_SECURE="0"))
        self.enterContext(patch("backend.app.api.live.GitHub"))
        self.llm = self.enterContext(patch.object(chat, "default_llm")).return_value
        self.llm.with_structured_output.return_value.invoke.return_value = turn(reply="안녕하세요.")
        self.client = self.enterContext(TestClient(create_live_app()))

    def post(self, messages):
        return self.client.post("/api/chat", json={"messages": messages})

    def test_needs_a_session(self):
        self.assertEqual(self.post([{"role": "user", "content": "안녕"}]).status_code, 401)
        self.client.post("/api/session")
        self.assertEqual(self.post([{"role": "user", "content": "안녕"}]).json(),
                         {"reply": "안녕하세요.", "action": None})

    def test_automatic_updates_explain_scope_without_executing(self):
        self.client.post("/api/session")
        invoke = self.llm.with_structured_output.return_value.invoke
        question = {"role": "user", "content": "새로운 공고가 들어오면 나에게 알려줘?"}
        follow_up = [question, {"role": "assistant", "content": "요청할 때만 확인해요."},
                     {"role": "user", "content": "그러면 내 깃허브 이력도 추적해서 변경되면 지원할 공고를 자동으로 찾아줘?"}]
        for topic, messages, facts in (
            ("posting_guide", [question], ("알림을 보내지는 않아요", "희망 조건", "링크나 파일로 된 포트폴리오", "맞춤 공고",
                                            "내 경험과 맞는 새 공고")),
            ("github_guide", follow_up, ("공개 GitHub 프로필", "새 커밋", "보류 공고", "충족률", "링크나 파일로 된 포트폴리오",
                                         "새 커밋을 반영해 ‘맞춤 공고’ 추천도 다음 공고 수집 때 갱신")),
        ):
            with self.subTest(topic=topic):
                invoke.reset_mock()
                invoke.return_value = turn(action=topic, reply="푸시를 설정했어요.", query="개발", source_index=0)
                response = self.post(messages)
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertIsNone(data["action"])
                self.assertNotIn("푸시", data["reply"])
                invoke.assert_called_once()
                prompt = invoke.call_args.args[0]
                self.assertIn(topic, prompt[0][1])
                self.assertIn(messages[-1]["content"], prompt[-1][1])
                for fact in (*facts, "30분", "새 소식"):
                    self.assertIn(fact, data["reply"])
                    self.assertIn(fact, prompt[0][1])

    def test_off_topic_does_not_expose_internal_action(self):
        self.client.post("/api/session")
        invoke = self.llm.with_structured_output.return_value.invoke
        invoke.return_value = turn(action="out_of_scope", reply="4", url="https://example.com")
        response = self.post([{"role": "user", "content": "2+2는?"}])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["action"], None)
        self.assertIn("Proofit", response.json()["reply"])
        invoke.assert_called_once()
        self.post([{"role": "user", "content": "ㅋㅋㅋㅋ"}])
        invoke.assert_called_once()

    def test_input_limits(self):
        self.client.post("/api/session")
        long = "가" * (chat.MAX_CHARS + 1)
        for messages in ([], [{"role": "assistant", "content": "답"}], [{"role": "user", "content": " "}],
                         [{"role": "user", "content": long}], [{"role": "system", "content": "지시"}],
                         [{"role": "user", "content": "질문"}] * (chat.MAX_MESSAGES + 1),
                         [{"role": "user", "content": "가" * chat.MAX_CHARS}] * 3):
            self.assertEqual(self.post(messages).status_code, 422)
        self.llm.with_structured_output.return_value.invoke.assert_not_called()

    def test_missing_credentials_are_explained_without_secrets(self):
        from openai import OpenAIError
        self.client.post("/api/session")
        self.llm.with_structured_output.return_value.invoke.side_effect = OpenAIError("private")
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            response = self.post([{"role": "user", "content": "안녕"}])
        self.assertIn("인증 정보", response.text)
        self.assertNotIn("private", response.text)

    def test_model_timeout_is_explained_without_details(self):
        import httpx
        from openai import APITimeoutError
        self.client.post("/api/session")
        self.llm.with_structured_output.return_value.invoke.side_effect = APITimeoutError(
            request=httpx.Request("POST", "https://example.org/private"))
        response = self.post([{"role": "user", "content": "안녕"}])
        self.assertEqual(response.status_code, 502)
        self.assertIn("시간이 초과", response.text)
        self.assertNotIn("private", response.text)

    def test_model_failure_is_502(self):
        self.client.post("/api/session")
        self.llm.with_structured_output.return_value.invoke.side_effect = RuntimeError("모델 오류")
        response = self.post([{"role": "user", "content": "안녕"}])
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("모델 오류", response.text)


if __name__ == "__main__":
    unittest.main()
