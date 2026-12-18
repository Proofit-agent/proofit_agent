-- S10: 서버를 다시 시작해도 원래 세션의 승인 대기와 근거가 이어지게 한다.
-- 서버만 DATABASE_URL로 읽고 쓴다. proofit_private는 Data API에 노출하지 않고, 모든 테이블에 RLS를 켠다(정책 없음).
-- 다시 적용해도 안전하다(if not exists, on conflict do nothing).
create schema if not exists proofit_private;
revoke all on schema proofit_private from public;

-- LangGraph 체크포인트. langgraph-checkpoint-postgres의 MIGRATIONS 0~9와 같다(CONCURRENTLY만 뺐다).
-- checkpoint_migrations에 0~9를 넣어 두므로 서버의 PostgresSaver.setup()은 새 버전이 더한 단계만 실행한다.
-- 패키지를 올려 단계가 늘면 backend/tests/test_db.py가 알려 준다.
create table if not exists proofit_private.checkpoint_migrations (
    v integer primary key
);

create table if not exists proofit_private.checkpoints (
    thread_id text not null,
    checkpoint_ns text not null default '',
    checkpoint_id text not null,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb not null,
    metadata jsonb not null default '{}',
    primary key (thread_id, checkpoint_ns, checkpoint_id)
);

create table if not exists proofit_private.checkpoint_blobs (
    thread_id text not null,
    checkpoint_ns text not null default '',
    channel text not null,
    version text not null,
    type text not null,
    blob bytea,
    primary key (thread_id, checkpoint_ns, channel, version)
);

create table if not exists proofit_private.checkpoint_writes (
    thread_id text not null,
    checkpoint_ns text not null default '',
    checkpoint_id text not null,
    task_id text not null,
    idx integer not null,
    channel text not null,
    type text,
    blob bytea not null,
    task_path text not null default '',
    primary key (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);

create index if not exists checkpoints_thread_id_idx on proofit_private.checkpoints (thread_id);
create index if not exists checkpoint_blobs_thread_id_idx on proofit_private.checkpoint_blobs (thread_id);
create index if not exists checkpoint_writes_thread_id_idx on proofit_private.checkpoint_writes (thread_id);

insert into proofit_private.checkpoint_migrations (v)
select generate_series(0, 9)
on conflict do nothing;

-- 게스트 세션. 발급과 초기화는 개인 경험 담당(A)이 만든다. 초기화하면 이 세션의 다른 행도 함께 지운다
-- (backend/app/db/__init__.py의 delete_session).
create table if not exists proofit_private.sessions (
    session_id text primary key,
    created_at timestamptz not null default now(),
    expires_at timestamptz
);

-- 모의 지원함. 같은 승인은 한 번만 들어간다(approval_id).
create table if not exists proofit_private.submissions (
    approval_id text primary key,
    session_id text not null,
    user_id text not null,
    posting_id text not null,
    posting_version integer not null,
    sentence text not null,
    created_at timestamptz not null default now()
);
create index if not exists submissions_session_id_idx on proofit_private.submissions (session_id);

-- 세션의 사용자마다 등록한 근거, 본인으로 고른 작성자, 준비 기록(services/profiles.py의 Profile).
create table if not exists proofit_private.profiles (
    session_id text not null,
    user_id text not null,
    profile jsonb not null,
    updated_at timestamptz not null default now(),
    primary key (session_id, user_id)
);

alter table proofit_private.checkpoint_migrations enable row level security;
alter table proofit_private.checkpoints enable row level security;
alter table proofit_private.checkpoint_blobs enable row level security;
alter table proofit_private.checkpoint_writes enable row level security;
alter table proofit_private.sessions enable row level security;
alter table proofit_private.submissions enable row level security;
alter table proofit_private.profiles enable row level security;
