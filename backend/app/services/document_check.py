"""서류 판정은 공고 대화나 승인 상태를 쓰지 않는다. 변경된 입력만 다시 분석한다."""
import hashlib
import json
import logging
import time
from uuid import uuid4

from backend.app.agents import qualifications
from backend.app.services.profiles import portfolio_document
from contracts import EvidenceKind, RequirementLevel

log = logging.getLogger(__name__)


def snapshot(app, postings, session):
    profile = app.state.profiles.get(session, "guest")
    portfolio = document.excerpt if (document := portfolio_document(profile)) else ""
    jobs = {}
    for job in postings.list(session, "guest"):
        state = app.state.conversation_state(session, "guest", job.posting_id)
        if state.get("done_posting") != job:
            continue
        matches = state.get("matches") or []
        basis = [job.model_dump(mode="json"), portfolio, sorted(profile.confirmed_author_ids),
                 [(e.evidence_id, e.version) for e in profile.evidence if e.kind == EvidenceKind.COMMIT],
                 [m.model_dump(mode="json") for m in matches]]
        stamp = hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()
        jobs[job.posting_id] = (job, matches, stamp)
    return profile, portfolio, jobs


class DocumentCheck:
    def __init__(self, app, store, postings):
        self.app, self.store, self.postings = app, store, postings

    def read(self, session):
        item = self.store.get(session)
        if not item:
            return []
        _, _, jobs = snapshot(self.app, self.postings, session)
        result = []
        for key, (job, _, stamp) in jobs.items():
            report = item.reports.get(key, {})
            current = report.get("stamp") == stamp
            paused = report.get("failed_stamp") == stamp and report.get("failures", 0) >= 3
            result.append({"posting_id": key, "company": job.company, "position": job.position,
                           "assessment": report.get("assessment") if current else None, "paused": paused,
                           "previous": report.get("previous") if current else None})
        return result

    def schedule(self, tasks, session):
        try:
            rows = self.store.enqueue_checks([session])
        except Exception as error:
            log.warning("서류 비교 등록 실패 (%s)", type(error).__name__)
            rows = []
        tasks.add_task(self.run_saved, session, rows)

    def run_saved(self, session, rows):
        complete = self.refresh(session, limit=3 if rows else None, automatic=True)
        if rows:
            try:
                self.store.finish_check(rows[0], complete)
            except Exception as error:
                log.warning("서류 비교 완료 기록 실패 (%s)", type(error).__name__)

    def refresh(self, session, *, limit=None, deadline=None, automatic=False):
        try:
            return self._refresh(session, limit, deadline, automatic)
        except Exception as exc:
            # 저장은 이미 끝났다. 진단 창에서 미완료 공고만 다시 요청할 수 있다.
            log.warning("서류 재판정 중단 (%s)", type(exc).__name__)
            return False

    def _refresh(self, session, limit, deadline, automatic):
        item = self.store.get(session)
        if not item:
            return True
        profile, portfolio, jobs = snapshot(self.app, self.postings, session)
        complete = True
        # 실패 횟수가 적은 공고부터 비교해 앞의 실패가 나머지를 막지 않게 한다.
        def failures(key):
            report = item.reports.get(key, {})
            return report.get("failures", 0) if report.get("failed_stamp") == jobs[key][2] else 0

        for key in sorted(jobs, key=failures):
            job, matches, stamp = jobs[key]
            attempts = failures(key)
            if automatic and attempts >= 3:
                continue
            if item.reports.get(key, {}).get("stamp") == stamp:
                continue
            if limit == 0 or (deadline is not None and time.monotonic() >= deadline):
                return False
            with self.app.state.session_guard(session, "guest"):
                latest = self.store.get(session)
                if not latest or latest.revision != item.revision:
                    return
                old = latest.reports.get(key, {})
                if old.get("stamp") == stamp:
                    continue
                if old.get("pending") == stamp and old.get("until", 0) > time.time():
                    complete = False
                    continue
                # 저장 직후 수동 재시도가 겹쳐도 같은 입력으로 모델을 다시 부르지 않는다.
                # 중단된 서버리스 작업은 2분 뒤 재시도할 수 있다.
                if deadline is not None and time.monotonic() >= deadline:
                    return False
                if limit is not None:
                    limit -= 1
                reqs = [r for r in job.requirements if r.level != RequirementLevel.TECH
                        and qualifications.compare_value(r.text.strip().rstrip("."), []) is None]
                # 추출 입력에 없는 커밋·판정 변화는 assess에서만 반영한다.
                inputs = [item.revision, portfolio, [(r.requirement_id, r.text) for r in reqs]]
                digest = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
                cache = old.get("cache", {})
                if cache.get("digest") != digest:
                    cache = {}
                claim = {"cache": cache, "pending": stamp, "until": int(time.time()) + 120, "id": str(uuid4()),
                         "previous": old.get("summary") or old.get("previous")}
                self.store.publish(session, item.revision, latest.reports | {key: claim})
            try:
                if cache:
                    claims = [qualifications.Claim.model_validate(c) for c in cache["claims"]]
                else:
                    claims = qualifications.extract(reqs, {"resume": item.body, "portfolio": portfolio}) if reqs else []
                    cache = {"digest": digest, "claims": [c.model_dump() for c in claims]}
                assessment = qualifications.assess(job, profile, matches, item.body, claims)
            except Exception as exc:
                log.warning("공고 서류 비교 미완료 (%s)", type(exc).__name__)
                assessment = None
            with self.app.state.session_guard(session, "guest"):
                latest = self.store.get(session)
                if not latest or latest.revision != item.revision:
                    return
                if latest.reports.get(key, {}) != claim:
                    continue
                if assessment is None:
                    complete = False
                    retry = {"previous": claim["previous"], "failed_stamp": stamp, "failures": attempts + 1}
                    self.store.publish(session, item.revision, latest.reports | {key: retry})
                    continue
                now = self.app.state.profiles.get(session, "guest")
                if now.evidence != profile.evidence or now.confirmed_author_ids != profile.confirmed_author_ids:
                    # 낡은 근거로 만든 결과는 버리되, 진행 중 표시를 남겨 다시 비교를 2분 동안 막지 않는다
                    self.store.publish(session, item.revision, latest.reports | {key: {"previous": claim["previous"]}})
                    return
                previous = old.get("summary") or old.get("previous")
                summary = assessment.model_dump(exclude={"findings"})
                report = {"cache": cache, "stamp": stamp, "assessment": assessment.model_dump(mode="json"), "summary": summary,
                          "previous": previous if previous != summary else None}
                self.store.publish(session, item.revision, latest.reports | {key: report})
        return complete
