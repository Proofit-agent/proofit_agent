"""#111: 재평가 전후 요건 판단 변화. 메모리 저장소와 총괄로 작업물 추가 재평가 콜백까지 확인한다."""
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace

from backend.app.agents.experience import experience_agent
from backend.app.agents.fake import FAKE_AGENTS
from backend.app.graph.orchestrator import memory_checkpointer
from backend.app.graph.reassessment import reassessment_agent
from backend.app.services.judgment_changes import judgment_changes
from backend.app.services.outbox import MemoryOutbox
from backend.app.services.postings import SavedPostings
from backend.app.services.profiles import MemoryProfiles, Profile
from backend.tests.test_postings import JOB, NOW
from contracts import (Decision, Event, EventType, Evidence, EvidenceKind, MatchStatus, Posting, Requirement,
                       RequirementLevel, RequirementMatch, hash_evidence)


def match(key, status, note=""):
    return RequirementMatch(requirement_id=key, status=status, note=note)


def posting(*keys):
    return Posting(posting_id="p", version=1, company="c", position="p", raw_text="x",
                   requirements=[Requirement(requirement_id=k, text=f"{k} 요건", level=RequirementLevel.REQUIRED)
                                 for k in keys])


def add(profiles, key, text):
    item = Evidence(evidence_id=key, version="1", kind=EvidenceKind.COMMIT, author_id="me",
                    title=key, excerpt=text, location="survey.py:1")
    ids = profiles.add_evidence("s", "A", [item])
    return SimpleNamespace(evidence_ids=ids, evidence_hash=hash_evidence(profiles.get("s", "A").evidence))


def work_event(session_id, user_id, posting_id, version, added):
    return Event(event_id=f"work-{version}-{added.evidence_hash}", type=EventType.EVIDENCE_ADDED,
                 session_id=session_id, user_id=user_id, posting_id=posting_id, posting_version=version,
                 evidence_ids=added.evidence_ids, evidence_hash=added.evidence_hash, received_at=NOW)


class ChangesTest(unittest.TestCase):
    def test_status_change_lists_only_changed_requirements(self):
        before = {"decision": Decision.HOLD, "done_posting": posting("a", "b"),
                  "matches": [match("a", MatchStatus.UNVERIFIED), match("b", MatchStatus.CONFIRMED)]}
        after = {"decision": Decision.ACTION, "done_posting": posting("a", "b"),
                 "matches": [match("a", MatchStatus.CONFIRMED, "커밋에서 확인"), match("b", MatchStatus.CONFIRMED)]}
        changes = judgment_changes(before, after)
        self.assertEqual((changes["decision_before"], changes["decision_after"]), ("HOLD", "ACTION"))
        self.assertEqual(changes["requirements"], [{
            "requirement_id": "a", "text": "a 요건", "level": "required", "before": "unverified",
            "after": "confirmed", "note": "커밋에서 확인", "posting_changed": False}])

    def test_added_and_removed_requirements_with_posting_edit(self):
        before = {"decision": Decision.ACTION, "done_posting": posting("a", "old"),
                  "matches": [match("a", MatchStatus.CONFIRMED), match("old", MatchStatus.PARTIAL, "일부")]}
        after = {"decision": Decision.ACTION, "done_posting": posting("a", "new"),
                 "changed_requirement_ids": ["new", "old"],
                 "matches": [match("a", MatchStatus.CONFIRMED), match("new", MatchStatus.UNVERIFIED)]}
        rows = judgment_changes(before, after)["requirements"]
        self.assertEqual([(r["requirement_id"], r["before"], r["after"], r["posting_changed"]) for r in rows],
                         [("new", None, "unverified", True), ("old", "partial", None, True)])
        self.assertEqual(rows[1]["text"], "old 요건")  # 빠진 요건은 이전 공고 문구로 보인다
        self.assertEqual(rows[1]["note"], "일부")

    def test_no_change_and_silent_are_quiet(self):
        same = {"decision": Decision.HOLD, "matches": [match("a", MatchStatus.UNVERIFIED)]}
        self.assertIsNone(judgment_changes(same, dict(same)))
        self.assertIsNone(judgment_changes(same, {**same, "decision": Decision.SILENT}))
        # 이미 처리한 사건이라 SILENT였던 보류 대화가 다시 HOLD여도 바뀐 것이 아니다
        held = {**same, "decision": Decision.SILENT, "held": True}
        self.assertIsNone(judgment_changes(held, same))
        self.assertEqual(judgment_changes(same, {**same, "decision": Decision.ACTION})["requirements"], [])
        self.assertIsNotNone(judgment_changes({}, same))  # 처음 평가는 판단이 생긴 것이다(알림은 호출하는 쪽이 거른다)


class ReassessCallbackTest(unittest.TestCase):
    def test_after_event_sees_state_before_and_after_work(self):
        profiles = MemoryProfiles()
        profiles.put("s", "A", Profile(confirmed_author_ids=["me"]))
        agents = replace(FAKE_AGENTS, experience=experience_agent(profiles),
                         fit=reassessment_agent(profiles, {"survey": ["응답 집계"]}))
        service = SavedPostings(agents, profiles, MemoryOutbox(), memory_checkpointer(),
                                SimpleNamespace(valid=lambda sid: True, lock=threading.RLock()), now=lambda: NOW)
        self.assertEqual(service.receive("s", "A", JOB).decision, Decision.HOLD)
        seen = []
        works = SimpleNamespace(event=work_event)
        unrelated = add(profiles, "memo", "회의 기록")
        service.reassess("s", "A", works, unrelated,
                         after_event=lambda *args: seen.append(judgment_changes(args[1], args[2])))
        self.assertEqual(seen, [None])
        added = add(profiles, "personal", "응답 집계")
        result = service.reassess("s", "A", works, added,
                                  after_event=lambda e, before, after, r: seen.append((e, judgment_changes(before, after), r)))
        event, changes, response = seen[1]
        self.assertEqual((event.posting_id, response), ("job", result["job"]))
        self.assertEqual(changes["decision_after"], "ACTION")
        [row] = changes["requirements"]
        self.assertEqual((row["requirement_id"], row["before"], row["after"]), ("survey", "unverified", "partial"))


if __name__ == "__main__":
    unittest.main()
