-- 세션 초기화와 함께 구독과 읽음 기록을 제거한다.
create table proofit_private.greenhouse_watches (
    session_id text references proofit_private.sessions on delete cascade,
    user_id text,
    posting_id text references proofit_private.greenhouse_postings,
    evaluated_version integer not null default 0,
    primary key (session_id, user_id, posting_id)
);

create table proofit_private.greenhouse_alerts (
    id bigint generated always as identity primary key,
    session_id text not null,
    user_id text not null,
    posting_id text not null,
    version integer not null,
    company text not null,
    position text not null,
    reason text not null,
    created_at timestamptz not null default now(),
    read_at timestamptz,
    foreign key (session_id, user_id, posting_id)
        references proofit_private.greenhouse_watches on delete cascade,
    unique (session_id, user_id, posting_id, version)
);

alter table proofit_private.greenhouse_watches enable row level security;
alter table proofit_private.greenhouse_alerts enable row level security;
revoke all on proofit_private.greenhouse_watches, proofit_private.greenhouse_alerts
    from public;
