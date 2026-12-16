"""데모가 기대는 내부 함수(fake._user, posting_extract._load_env)와 출력 경로가 깨지지 않았는지 본다."""
import io
import unittest
from contextlib import redirect_stdout
from dataclasses import replace

from backend.app.agents.fake import FAKE_AGENTS
from backend.app.demo import demo_agents, main, run
from backend.tests.test_strategy import FakeLLM, draft


def output(fn, *args) -> str:
    with redirect_stdout(io.StringIO()) as out:
        fn(*args)
    return out.getvalue()


class DemoTest(unittest.TestCase):
    def test_fake_demo_runs_to_approval(self):
        text = output(main, [])
        self.assertIn("ACTION", text)
        self.assertIn("approved, 모의 지원함 1건", text)

    def test_real_strategy_path_is_wired(self):
        """--real-strategy 경로를 모델 대신 정해진 답으로 끝까지 돌린다."""
        llm = FakeLLM(draft())
        text = output(run, demo_agents(True, llm))
        self.assertEqual(len(llm.calls), 1)
        self.assertIn(draft().after, text)
        self.assertIn("approved, 모의 지원함 1건", text)

    def test_pack_without_sentence_has_nothing_to_approve(self):
        """#31 리뷰: 문장 없는 팩이면 승인이 없으므로 승인 단계 없이 끝난다."""
        def questions_only(state):
            pack = FAKE_AGENTS.strategy(state)["pack"]
            return {"pack": pack.model_copy(update={"sentence": None})}

        text = output(run, replace(FAKE_AGENTS, strategy=questions_only))
        self.assertIn("승인할 문장 없음", text)
        self.assertNotIn("모의 지원함", text)


if __name__ == "__main__":
    unittest.main()
