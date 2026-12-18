-- 계정별 작업 공간은 sessions에 둔다. 브라우저마다 별도 발급한 로그인 키의 해시만 저장한다.
create table if not exists proofit_private.account_logins (
    token_hash text primary key,
    session_id text not null references proofit_private.sessions(session_id) on delete cascade,
    label text not null,
    expires_at timestamptz not null
);
create index if not exists account_logins_session_idx on proofit_private.account_logins(session_id);
alter table proofit_private.account_logins enable row level security;
revoke all on proofit_private.account_logins from public;
