-- 등록한 GitHub 프로필의 새 작업 감지(#118). 프로필을 등록하면 한 행이 생기고, 정기 확인과 채팅 요청이 같은 행을 쓴다.
-- 세션을 초기화하거나 만료돼 지우면 함께 지운다.
create table if not exists proofit_private.github_watches (
    session_id text not null references proofit_private.sessions(session_id) on delete cascade,
    user_id text not null,
    -- services/github_watch.py의 Watch: 계정, 작성자 번호, 제외 저장소, 마지막으로 읽은 활동 시각,
    -- 최근 6시간 안에 처리한 push ID, 다음 확인으로 넘긴 커밋
    watch jsonb not null,
    checked_at timestamptz not null default now(),  -- 정기 확인은 오래 확인하지 않은 사용자부터 한다
    primary key (session_id, user_id)
);
create index if not exists github_watches_checked_at_idx on proofit_private.github_watches (checked_at);
alter table proofit_private.github_watches enable row level security;
