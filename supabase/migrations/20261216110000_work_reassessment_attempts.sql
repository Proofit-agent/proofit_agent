-- 재평가 도중 인스턴스가 시간 한도 등으로 꺼지면 running 행이 남아 상태 조회와 cron이 계속 다시 돌린다.
-- 같은 세대를 시작한 횟수를 세어 정해진 수를 넘기면 실패로 끝낸다(모델 비용 상한).
alter table proofit_private.work_reassessments add column if not exists attempts int not null default 0;
