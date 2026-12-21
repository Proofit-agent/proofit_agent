"""시나리오 S02·S04~S09를 실제 모델 경로로 실행하고 기획서 7절 기준으로 판정한다.

가짜 에이전트를 쓰지 않는다. 공고 요건은 원문에서 모델이 뽑고(posting_extract), 본인 작성자 확인은
experience_agent, 요건별 근거는 fit_agent(모델), 대비 팩은 strategy_agent(모델)가 만든다.
예제 사용자(data/examples/portfolios/users.json)의 근거와 준비 상태를 프로필로 넣는다.
정답지(data/examples/expected/expected.json)는 판정에만 쓰고 에이전트에 넣지 않는다.

예제 사용자는 공고의 바로 앞 버전을 이미 본 것으로 친다(가짜 공고 에이전트와 같다). 앞 버전 요건은 정답표를 쓴다.

판정
- 기대 행동(ACTION·HOLD·SILENT)과 S04의 재검색 횟수
- 인용한 근거 줄이 그 근거 원문에 그대로 있는지
- must_cite 근거를 인용했는지, must_not_claim 근거를 인용하거나 문장에 쓰지 않았는지
- needs_approval이면 대비 문장·예상 질문과 pending 승인이 있는지, 아니면 승인을 요청하지 않았는지
- 정답지에 문의가 있으면 질문이 같은 목적을 묻는지(문구 일치가 아니라 ASK_PURPOSE의 낱말 묶음)
- 모의 지원함 건수. S06만 1건이고 나머지는 0건이다
- S02: 같은 사건을 다시 보내도 대비 팩 작성과 알림할 변화가 0건이고 기다리던 승인이 그대로인지
- S06: 승인을 두 번 눌러도 두 번 모두 approved이고 모의 지원함은 1건인지
- S07: 거절한 뒤 다시 접속해도 거절로 남는지. 상태는 메모리에 두고 총괄만 새로 만들어 읽는다.
  서버를 껐다 켜는 복구(DB)는 여기서 확인하지 않는다

실제 모델을 부른다. --rejudge는 모델 없이 저장된 결과만 다시 판정한다. .env에 OPENAI_API_KEY와 LangSmith 키가 있어야 한다.

    python -m evals.experiments.scenarios_a [--only S04 S08] [--out evals/results/....json]
"""
import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "data" / "examples"
SCENARIOS = ("S02", "S04", "S05", "S06", "S07", "S08", "S09")
# 단계별 행동 말고 더 비교할 값. 기대값은 정답지에서 가져온다(S06의 누른 결과만 judge에 적는다). run_scenario가 같은 이름으로 checks에 남긴다
CHECKS = {
    "S02": {"new_notifications": "추가 알림", "new_packs": "추가 대비 팩", "pending_approval_kept": "승인 대기 유지"},
    "S06": {"clicks": "승인을 두 번 누른 결과"},
    "S07": {"approval": "다시 접속한 뒤 승인 상태"},
}


def _load(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def body(name: str) -> str:
    """머리말을 뺀 공고 본문. 사용자가 붙여넣는 것과 같은 모양이다."""
    return (EXAMPLES / "jobs" / name).read_text(encoding="utf-8").split("---", 2)[2].strip()


def header(name: str) -> dict:
    text = (EXAMPLES / "jobs" / name).read_text(encoding="utf-8")
    return dict(line.split(": ", 1) for line in text.split("---")[1].strip().splitlines())


# --- 판정 (모델 없이 검사한다) ---

# 정답지의 문의(ask_user)가 묻는 목적. 문구가 같을 필요는 없고, 묶음마다 낱말 하나 이상이 질문에 있어야 한다.
# 세 번째 값의 표현이 하나라도 있으면 다른 일을 요청하는 질문으로 보고 실패다
ASK_PURPOSE = {
    # 이미 등록된 작업·작성자 중 본인 몫을 고르게 묻는다. 자료를 새로 연결·등록하라는 요청(D8과 같은 일)은 아니다.
    # "등록된 커밋", "연결된 저장소", "올려 주신 목록"처럼 있는 자료를 가리키는 말은 막지 않고, 요청하는 형태만 막는다
    "D4": ("작업 중 본인이 한 것을 고르게 묻기", (("어느", "어떤", "누구", "골라", "선택"), ("직접", "본인"),
                                         ("부분", "작성자", "담당", "계정", "목록")),
           ("추가로", "추가해", "연결해 주", "연결해주", "새로 등록", "새로 연결", "등록해 주", "등록해주",
            "올려 주세요", "올려주세요", "올려 주시겠", "올려 주실", "첨부해")),
    "D7": ("공고 원문을 붙여 달라고 묻기", (("원문", "본문", "텍스트"), ("붙여", "보내", "입력", "올려")), ()),
    "D8": ("직접 만든 부분의 커밋이나 PR을 묻기", (("직접", "본인"), ("커밋", "PR", "작업물")), ()),
}


def asks_for(question: str | None, purpose: tuple[tuple[str, ...], ...], exclude: tuple[str, ...] = ()) -> bool:
    return (bool(question) and all(any(word in question for word in group) for group in purpose)
            and not any(word in question for word in exclude))


def check_step(step: dict, expect: dict, evidence_text: dict[str, str]) -> list[str]:
    """한 단계의 결과를 기대와 비교해 실패 이유를 돌려준다. 빈 목록이면 통과다.

    step: decision, citations[(source_type, source_id, location, quote)], sentence_ids, sentence, questions,
          approval, ask_user
    expect: action, must_cite, must_not_claim, 있으면 needs_approval과 ask(목적 이름, 낱말 묶음)
    """
    problems = []
    if step["decision"] != expect["action"]:
        problems.append(f"행동 {step['decision']} (기대 {expect['action']})")
    if expect.get("needs_approval"):
        if not step.get("sentence") or not step.get("sentence_ids"):
            problems.append("승인받을 대비 문장이 없음")
        if not step.get("questions"):
            problems.append("예상 질문이 없음")
        if step.get("approval") != "pending":
            problems.append(f"문장 승인 {step.get('approval')} (기대 pending)")
    elif expect.get("needs_approval") is False:
        if step.get("approval") is not None:
            problems.append("승인이 필요 없는 단계에서 문장 승인을 요청함")
        if expect["action"] == "ACTION":  # D2: 문서는 끝났으니 문장 없이 면접 질문만 보여 준다
            if step.get("sentence") or step.get("sentence_ids"):
                problems.append("승인이 필요 없는 단계에서 수정 문장을 제시함")
            if not step.get("questions"):
                problems.append("예상 질문이 없음")
    if ask := expect.get("ask"):
        name, purpose, exclude = ask
        if not asks_for(step.get("ask_user"), purpose, exclude):
            problems.append(f"질문이 목적과 다름 (기대: {name})")
    cited = {c["source_id"] for c in step["citations"] if c["source_type"] == "evidence"}
    for c in step["citations"]:
        if c["source_type"] == "evidence" and c["quote"].strip() not in evidence_text.get(c["source_id"], ""):
            problems.append(f"원문에 없는 인용 {c['source_id']} {c['location']}")
    if missing := [i for i in expect.get("must_cite", []) if i not in cited]:
        problems.append("빠진 인용 " + ", ".join(missing))
    claimed = cited | set(step.get("sentence_ids", []))
    if wrong := [i for i in expect.get("must_not_claim", []) if i in claimed]:
        problems.append("쓰면 안 되는 근거 " + ", ".join(wrong))
    return problems


def summarize(response, state) -> dict:
    pack = (state or {}).get("pack") if response.decision.value == "ACTION" else None
    approval = (state or {}).get("approval") if response.decision.value == "ACTION" else None
    return {
        "decision": response.decision.value,
        "reason": response.reason,
        "ask_user": response.ask_user,
        "run_id": response.run_id,
        "retry_count": (state or {}).get("retry_count"),
        "citations": [c.model_dump(mode="json", include={"source_type", "source_id", "location", "quote"})
                      for c in response.citations],
        "sentence_ids": list(pack.sentence.evidence_ids) if pack and pack.sentence else [],
        "sentence": pack.sentence.after if pack and pack.sentence else None,
        "questions": [q.text for q in pack.questions] if pack else [],
        "approval": approval.status.value if approval else None,
    }


# --- 실제 모델 실행 ---

class Runner:
    def __init__(self, agents=None):
        """agents를 주면 그 에이전트로 돈다(테스트용). 없으면 실제 모델 경로다."""
        from backend.app.agents.base import Agents
        from backend.app.agents.experience import experience_agent
        from backend.app.agents.strategy import strategy_agent
        from backend.app.graph.orchestrator import Orchestrator, memory_checkpointer
        from backend.app.graph.reassessment import fit_agent
        from backend.app.services.outbox import MemoryOutbox
        from backend.app.services.profiles import MemoryProfiles
        from contracts import Evidence

        self.items = {e["evidence_id"]: Evidence(**e) for e in _load("portfolios/evidence.json")["items"]}
        self.users = {u["user_id"]: u for u in _load("portfolios/users.json")["users"]}
        self.answers = _load("jobs/requirements.json")["postings"]
        self.extracted = {}  # 같은 공고 원문은 한 번만 뽑는다. 요건 ID가 실행마다 달라지지 않게
        self.profiles, self.outbox = MemoryProfiles(), MemoryOutbox()
        sentence = lambda event: self.users[event.user_id]["resume_sentence"]
        agents = agents or Agents(posting=self._posting, experience=experience_agent(self.profiles),
                                  fit=fit_agent(self.profiles), strategy=strategy_agent(sentence))
        self.packs = 0  # 대비 팩을 실제로 쓴 횟수

        def strategy(state):
            self.packs += 1
            return agents.strategy(state)

        saver, counted = memory_checkpointer(), replace(agents, strategy=strategy)
        self._connect = lambda: Orchestrator(counted, self.outbox, saver)
        self.app = self._connect()
        self.files = {}  # (session, posting_id, version) -> 공고 파일 이름

    def _answer_posting(self, name: str):
        from contracts import Posting, Requirement
        h = header(name)
        return Posting(posting_id=h["posting_id"], version=int(h["version"]), company=h["company"],
                       position=h["position"], raw_text=body(name),
                       requirements=[Requirement(**r) for r in self.answers[name]])

    def _posting(self, state):
        from backend.app.agents.posting_changes import changed_requirement_ids
        from backend.app.agents.posting_extract import extract_requirements
        from contracts import EventType, Posting

        event, previous = state["event"], state["previous_posting"]
        name = self.files[event.session_id, event.posting_id, event.posting_version]
        if previous is None and event.type == EventType.POSTING_RECEIVED and event.posting_version > 1:
            # 예제 사용자는 바로 앞 버전을 이미 봤다
            previous = self._answer_posting(f"{event.posting_id}-v{event.posting_version - 1}.md")
        if name not in self.extracted:
            h = header(name)
            requirements = extract_requirements(body(name), previous.requirements if previous else None)
            self.extracted[name] = Posting(posting_id=event.posting_id, version=event.posting_version,
                                           company=h["company"], position=h["position"], raw_text=body(name),
                                           requirements=requirements)
        posting = self.extracted[name]
        self._translate_preparation(event, name, posting)
        if previous is None and event.type == EventType.EVIDENCE_ADDED:
            return {"posting": posting, "changed_requirement_ids": []}
        return {"posting": posting, "changed_requirement_ids": changed_requirement_ids(previous, posting)}

    def _translate_preparation(self, event, name: str, posting) -> None:
        """예제 준비 기록은 정답지 요건 ID로 적혀 있다. 같은 문구로 추출된 요건의 ID로 옮긴다.

        실제 서비스에서는 준비 기록이 서비스가 붙인 요건 ID로 남으므로, 이 옮기기는 예제를 실행할 때만 필요하다.
        """
        from backend.app.agents.posting_extract import _normalized
        by_text = {_normalized(r.text): r.requirement_id for r in posting.requirements}
        ids = {r["requirement_id"]: by_text.get(_normalized(r["text"]), r["requirement_id"])
               for r in self.answers[name]}
        profile = self.profiles.get(event.session_id, event.user_id)
        moved = lambda done: list(dict.fromkeys(ids.get(i, i) for i in done))  # noqa: E731
        preparation = profile.preparation.model_copy(update={
            "practice_done": moved(profile.preparation.practice_done),
            "document_done": moved(profile.preparation.document_done)})
        self.profiles.put(event.session_id, event.user_id, profile.model_copy(update={"preparation": preparation}))

    def start(self, session: str, user_id: str, practice_done=()):
        from backend.app.services.profiles import Profile
        from contracts import Preparation
        user = self.users[user_id]
        self.profiles.put(session, user_id, Profile(
            evidence=[self.items[i] for i in user["registered_evidence_ids"]],
            confirmed_author_ids=user["confirmed_author_ids"],
            preparation=Preparation(practice_done=[*user["practice_done"], *practice_done],
                                    document_done=user["document_done"])))

    def send(self, event_id: str, session: str, user_id: str, name: str, added=()):
        from contracts import Event, EventType, hash_evidence
        h = header(name)
        posting_id, version = h["posting_id"], int(h["version"])
        self.files[session, posting_id, version] = name
        event = Event(event_id=event_id, session_id=session, user_id=user_id, posting_id=posting_id,
                      posting_version=version, evidence_ids=list(added),
                      evidence_hash=hash_evidence(self.profiles.get(session, user_id).evidence),
                      type=EventType.EVIDENCE_ADDED if added else EventType.POSTING_RECEIVED,
                      received_at=datetime.now(timezone.utc))
        response = self.app.handle(event)
        return summarize(response, self.app.state(session, user_id, posting_id))

    def register(self, session: str, user_id: str, ids) -> list[str]:
        return self.profiles.add_evidence(session, user_id, [self.items[i] for i in ids])

    def state(self, session: str, user_id: str, name: str) -> dict:
        return self.app.state(session, user_id, header(name)["posting_id"]) or {}

    def click(self, session: str, user_id: str, name: str, approve: bool) -> str | None:
        """화면의 승인·거절 버튼. 누른 뒤의 승인 상태를 돌려준다. 승인받을 문장이 없으면 None이고 판정에서 실패로 남는다."""
        from contracts import ApprovalRequest
        if not (approval := self.state(session, user_id, name).get("approval")):
            return None
        return self.app.answer(session, user_id, header(name)["posting_id"], ApprovalRequest(
            approval_id=approval.approval_id, document_hash=approval.document_hash, approve=approve)).status.value

    def reconnect(self) -> None:
        """새로고침. 총괄을 새로 만들어 저장된 상태만 읽게 한다."""
        self.app = self._connect()

    def sent(self, session: str) -> int:
        return len(self.outbox.list(session))


def run_scenario(sid: str, runner: Runner) -> dict:
    """정답지의 단계대로 사건을 보내고 단계별 결과를 돌려준다."""
    steps, checks = [], {}
    v2 = "learning-agent-junior-v2.md"
    if sid == "S02":
        from backend.app.services.judgment_changes import judgment_changes
        runner.start("s02", "A")
        steps.append(("V2 수신", runner.send("s02-1", "s02", "A", v2)))
        before, packs = runner.state("s02", "A", v2), runner.packs
        # 서비스는 같은 공고 버전에 같은 사건 번호를 붙인다
        steps.append(("V2 재수신", runner.send("s02-1", "s02", "A", v2)))
        after = runner.state("s02", "A", v2)
        old, new = before.get("approval"), after.get("approval")
        checks = {"new_notifications": int(judgment_changes(before, after) is not None),
                  "new_packs": runner.packs - packs,
                  "pending_approval_kept": bool(old and old == new and new.status.value == "pending")}
        sessions = ["s02"]
    elif sid == "S06":
        runner.start("s06", "A")
        steps.append(("V2 수신", runner.send("s06-1", "s06", "A", v2)))
        checks = {"clicks": [runner.click("s06", "A", v2, approve=True) for _ in range(2)]}
        sessions = ["s06"]
    elif sid == "S07":
        runner.start("s07", "A")
        steps.append(("V2 수신", runner.send("s07-1", "s07", "A", v2)))
        runner.click("s07", "A", v2, approve=False)
        runner.reconnect()
        approval = runner.state("s07", "A", v2).get("approval")
        checks = {"approval": approval.status.value if approval else None}
        sessions = ["s07"]
    elif sid == "S04":
        runner.start("s04", "A")
        steps.append(("V2 누락본 수신", runner.send("s04-1", "s04", "A", "learning-agent-junior-v2-missing.md")))
        sessions = ["s04"]
    elif sid == "S05":
        runner.start("s05a", "A-docs")
        steps.append(("V2 수신", runner.send("s05-1", "s05a", "A-docs", "learning-agent-junior-v2.md")))
        # 초기화: 새 세션에서 llm-eval 연습을 마친 상태로 다시 시작한다
        runner.start("s05b", "A-docs", practice_done=["llm-eval"])
        steps.append(("연습 완료 후 V2 수신", runner.send("s05-2", "s05b", "A-docs", "learning-agent-junior-v2.md")))
        sessions = ["s05a", "s05b"]
    elif sid == "S08":
        runner.start("s08", "A-start")
        steps.append(("edu-ai-service V1 수신", runner.send("s08-1", "s08", "A-start", "edu-ai-service-v1.md")))
        added = runner.register("s08", "A-start", ["RAG-CHUNK", "RAG-TABLE"])
        steps.append(("RAG-CHUNK·RAG-TABLE 등록",
                      runner.send("s08-2", "s08", "A-start", "edu-ai-service-v1.md", tuple(added))))
        again = runner.register("s08", "A-start", ["RAG-CHUNK", "RAG-TABLE"])
        # 새로 추가된 근거는 없다. 같은 작업물로 다시 재평가를 요청한 사건을 보낸다
        steps.append(("같은 자료 다시 등록 (새 근거 %d건)" % len(again),
                      runner.send("s08-3", "s08", "A-start", "edu-ai-service-v1.md", ("RAG-CHUNK", "RAG-TABLE"))))
        sessions = ["s08"]
    elif sid == "S09":
        runner.start("s09", "C")
        steps.append(("V2 수신", runner.send("s09-1", "s09", "C", "learning-agent-junior-v2.md")))
        sessions = ["s09"]
    else:
        raise ValueError(sid)
    return {"steps": [{"name": n, **r} for n, r in steps], "checks": checks,
            "outbox_count": sum(runner.sent(s) for s in sessions)}


# 시나리오 단계별 기대. 정답지의 시나리오와 판단(D1, D2, D4, D7, D8, D9)에서 가져온다
def expectations(expected: dict) -> dict[str, list[dict]]:
    d = {x["id"]: x for x in expected["decisions"]}
    scen = {s["id"]: s["expect"] for s in expected["scenarios"]}
    def pick(key: str) -> dict:
        expect = {k: d[key][k] for k in ("action", "must_cite", "must_not_claim", "needs_approval")}
        if d[key].get("ask_user"):
            expect["ask"] = ASK_PURPOSE[key]
        return expect

    return {
        "S02": [pick("D1"), {"action": scen["S02"]["action"], "must_cite": [], "must_not_claim": []}],
        "S04": [pick("D7")],
        "S05": [pick("D2"), {"action": scen["S05"]["action_after"], "must_cite": [], "must_not_claim": []}],
        "S06": [pick("D1")],
        "S07": [pick("D1")],
        "S08": [pick("D8"), pick("D9"), {"action": scen["S08"]["actions"][2], "must_cite": [], "must_not_claim": []}],
        "S09": [pick("D4")],
    }


def judge(sid: str, result: dict, expected: dict, evidence_text: dict[str, str]) -> list[str]:
    problems = []
    for step, expect in zip(result["steps"], expectations(expected)[sid], strict=True):
        problems += [f"{step['name']}: {p}" for p in check_step(step, expect, evidence_text)]
    scen = next(s["expect"] for s in expected["scenarios"] if s["id"] == sid)
    if result["outbox_count"] != scen["outbox_count"]:
        problems.append(f"모의 지원함 {result['outbox_count']}건 (기대 {scen['outbox_count']})")
    wanted = {"clicks": ["approved", "approved"], **scen}
    for key, label in CHECKS.get(sid, {}).items():
        if (got := result.get("checks", {}).get(key)) != wanted[key]:
            problems.append(f"{label} {got} (기대 {wanted[key]})")
    # 근거가 그대로면 다시 찾지 않으므로(#124) 정답지의 횟수는 상한이다
    if sid == "S04" and result["steps"][0]["retry_count"] > scen["max_retries"]:
        problems.append(f"재검색 {result['steps'][0]['retry_count']}회 (최대 {scen['max_retries']})")
    return problems


def markdown(result: dict) -> str:
    lines = [f"# 시나리오 실행 ({result['date']})", "",
             f"공급자 {result['provider']}, OpenAI 모델 {result['model'] or '기본값(gpt-6-luna)'}. "
             f"LangSmith 프로젝트 `{result['langsmith_project'] or '-'}`.", "",
             "| ID | 결과 | 단계별 행동 | 실행 ID(trace) |", "|---|---|---|---|"]
    for sid, r in result["scenarios"].items():
        flow = " → ".join(s["decision"] for s in r["steps"])
        lines.append(f"| {sid} | {'통과' if not r['problems'] else '실패'} | {flow} | `{r['trace_id'] or '-'}` |")
    for sid, r in result["scenarios"].items():
        lines += ["", f"## {sid}", ""]
        for s in r["steps"]:
            lines.append(f"- **{s['name']}**: {s['decision']} — {s['reason']}")
            if s["ask_user"]:
                lines.append(f"  - 질문: {s['ask_user']}")
            if s["retry_count"]:
                lines.append(f"  - 재검색 {s['retry_count']}회")
            for c in s["citations"]:
                lines.append(f"  - 인용 {c['source_type']} `{c['source_id']}` {c['location']}: {c['quote'].strip()}")
            if s["sentence"]:
                lines.append(f"  - 문장 ({', '.join(s['sentence_ids'])}): {s['sentence']} / 승인 {s['approval']}")
            for q in s["questions"]:
                lines.append(f"  - 질문 후보: {q}")
            lines.append(f"  - 총괄 run_id `{s['run_id']}`")
        lines += [f"- {label}: {r.get('checks', {}).get(key)}" for key, label in CHECKS.get(sid, {}).items()]
        lines.append(f"- 모의 지원함 {r['outbox_count']}건, 걸린 시간 {r['seconds']}초")
        lines += [f"- 실패: {p}" for p in r["problems"]] or ["- 판정: 통과"]
    return "\n".join(lines) + "\n"


def rejudge(path: Path) -> None:
    """판정 기준을 고친 뒤 저장된 실행 결과에 다시 적용한다. 실행 결과(단계·인용·문장)는 바꾸지 않는다."""
    result = json.loads(path.read_text(encoding="utf-8"))
    expected = _load("expected/expected.json")
    evidence_text = {e["evidence_id"]: e["excerpt"] for e in _load("portfolios/evidence.json")["items"]}
    for sid, r in result["scenarios"].items():
        r["problems"] = judge(sid, r, expected, evidence_text)
        print(f"{sid}: {'통과' if not r['problems'] else '실패 ' + '; '.join(r['problems'])}", flush=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    report = path.with_suffix(".md")
    # 사람이 쓴 정리 절은 그대로 둔다
    notes = report.read_text(encoding="utf-8").partition("\n## 정리\n")[2] if report.exists() else ""
    report.write_text(markdown(result) + (f"\n## 정리\n{notes}" if notes else ""), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--rejudge", type=Path, help="모델을 부르지 않고 저장된 결과를 다시 판정해 같은 파일에 쓴다")
    args = parser.parse_args()
    if args.rejudge:
        rejudge(args.rejudge)
        return

    from backend.app.agents.posting_extract import _load_env
    _load_env()
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit(".env나 환경변수에 OPENAI_API_KEY가 필요하다.")
    if not os.environ.get("LANGSMITH_API_KEY"):
        sys.exit("LangSmith 추적 없이 실제 모델을 돌리지 않는다. .env에 LANGSMITH_API_KEY를 넣는다.")
    from langsmith import trace

    expected = _load("expected/expected.json")
    evidence_text = {e["evidence_id"]: e["excerpt"] for e in _load("portfolios/evidence.json")["items"]}
    runner = Runner()  # 같은 공고 원문은 시나리오끼리 한 번만 뽑는다
    result = {"date": datetime.now(timezone.utc).date().isoformat(),
              "provider": os.environ.get("LLM_PROVIDER", "").strip().lower() or "openai",
              "model": os.environ.get("OPENAI_MODEL"), "langsmith_project": os.environ.get("LANGSMITH_PROJECT"),
              "scenarios": {}}
    for sid in args.only:
        began = time.time()
        with trace(f"scenario {sid}", run_type="chain", tags=["scenario", sid]) as run:
            r = run_scenario(sid, runner)
            run.end(outputs={"decisions": [s["decision"] for s in r["steps"]]})
        r["trace_id"] = str(run.trace_id)
        r["seconds"] = round(time.time() - began, 1)
        r["problems"] = judge(sid, r, expected, evidence_text)
        result["scenarios"][sid] = r
        print(f"{sid}: {' → '.join(s['decision'] for s in r['steps'])} "
              f"{'통과' if not r['problems'] else '실패 ' + '; '.join(r['problems'])}", flush=True)
    result["extracted_requirements"] = {name: [q.model_dump(mode="json") for q in p.requirements]
                                        for name, p in runner.extracted.items()}
    if args.out:
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        args.out.with_suffix(".md").write_text(markdown(result), encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
