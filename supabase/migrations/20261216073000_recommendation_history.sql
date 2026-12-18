-- 사용자 초기화 때 같이 지워진다. 모델 입력과 인용 원문을 복제하지 않는다.
-- 이 두 열은 근거가 아니므로 profiles.updated_at 변경 없이 쓴다.
alter table proofit_private.profiles
    add column recommendation_history jsonb not null default '{}',
    add column recommendation_lease_until timestamptz;
