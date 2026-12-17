-- Vercel의 서로 다른 인스턴스에서 등록·실행·상태 조회가 이어지게 한다.
create table if not exists proofit_private.work_reassessments (
    session_id text not null references proofit_private.sessions(session_id) on delete cascade,
    user_id text not null,
    generation bigint not null default 1,
    running boolean not null default true,
    failed boolean not null default false,
    results jsonb not null default '{}',
    primary key (session_id, user_id)
);
alter table proofit_private.work_reassessments enable row level security;
