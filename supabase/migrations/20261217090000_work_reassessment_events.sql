-- 결과 목록 저장 전 중단돼도 현재 작업이 시작한 공고별 사건을 대화 체크포인트와 대조한다.
alter table proofit_private.work_reassessments
    add column if not exists events jsonb not null default '{}';
