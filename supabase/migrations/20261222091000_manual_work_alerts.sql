-- 직접 등록한 공고의 작업물 재평가 알림만 Greenhouse 구독 없이 저장한다.
-- 기존 알림은 구독 해제 시 함께 지우고, 모든 알림은 세션 초기화 시 지운다.
alter table proofit_private.greenhouse_alerts
    drop constraint greenhouse_alerts_session_id_user_id_posting_id_fkey,
    add column watched_posting_id text generated always as (
        case when cause = 'work' and not starts_with(posting_id, 'greenhouse-')
             then null else posting_id end
    ) stored,
    add foreign key (session_id) references proofit_private.sessions on delete cascade,
    add foreign key (session_id, user_id, watched_posting_id)
        references proofit_private.greenhouse_watches on delete cascade;
