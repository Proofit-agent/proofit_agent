-- 공고 대화방에서 주고받은 말(#178). 공고 없는 일반 대화는 저장하지 않는다.
-- 게스트 초기화로 세션 행을 지우면 함께 지워진다.
create table if not exists proofit_private.posting_chats (
    id bigint generated always as identity primary key,
    session_id text not null references proofit_private.sessions(session_id) on delete cascade,
    posting_id text not null,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    created_at timestamptz not null default now()
);
create index if not exists posting_chats_room_idx on proofit_private.posting_chats (session_id, posting_id, id);
alter table proofit_private.posting_chats enable row level security;
revoke all on proofit_private.posting_chats from public;
