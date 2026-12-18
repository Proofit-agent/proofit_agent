-- 저장 공고 알림에 요건별 판단 변화를 담는다(#111).
-- 같은 공고 버전에서도 작업물 추가로 판단이 다시 바뀔 수 있어, 중복 기준을 버전에서 사건 ID로 바꾼다.
alter table proofit_private.greenhouse_alerts
    add column event_id text,
    add column cause text not null default 'posting' check (cause in ('posting', 'work')),
    add column decision text,
    add column changes jsonb not null default '{}'::jsonb;

-- 이전 알림은 공고 정정으로 생긴 ACTION뿐이었다(사건 ID는 greenhouse-버전).
update proofit_private.greenhouse_alerts set event_id = 'greenhouse-' || version, decision = 'ACTION';

alter table proofit_private.greenhouse_alerts
    alter column event_id set not null,
    alter column decision set not null,
    drop constraint greenhouse_alerts_session_id_user_id_posting_id_version_key,
    add unique (session_id, user_id, posting_id, event_id);
