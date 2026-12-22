-- 이력서 원문은 작업물, 추천 이력, 그래프 체크포인트에 넣지 않는다.
create table if not exists proofit_private.saved_resumes (
    session_id text primary key references proofit_private.sessions(session_id) on delete cascade,
    revision uuid not null,
    body text not null check (char_length(body) between 1 and 20000),
    reports jsonb not null default '{}',
    refreshed_at timestamptz
);
-- cron에서 시간 내에 끝내지 못한 세션은 다음 주기에 이어서 처리한다.
alter table proofit_private.saved_resumes add column if not exists check_requested_at timestamptz;
alter table proofit_private.saved_resumes enable row level security;
revoke all on proofit_private.saved_resumes from public;
