# Proofit 채팅 홈

Next.js 앱은 브라우저와 같은 출처의 `/api/*`로 요청한다. Next.js가 FastAPI로 전달하므로 세션은 HttpOnly 쿠키로 유지한다. 공고, 작업물, 알림, 모의 지원함은 모두 서버 응답으로 표시한다. 대화 목록에서는 공고별 최신 상태를 다시 연다. 이전 대화 전문과 입력 중인 초안은 브라우저를 새로고침하면 사라진다.

## 로컬

1. 저장소 루트에서 백엔드 의존성을 설치하고 필요한 환경변수를 서버 프로세스에 설정한다. 로컬 HTTP에서만 `COOKIE_SECURE=0`을 쓴다.
2. 전체 기능은 마이그레이션이 적용된 개발용 PostgreSQL과 모델 키가 필요하다. `python -m uvicorn --factory backend.app.api.greenhouse:create_app --host 127.0.0.1 --port 8000`으로 시작한다. 이 서버는 시작 시 등록된 공고를 갱신하므로 실제 모델 호출이 발생할 수 있다. 수집 없이 기본 세션과 화면만 확인하려면 `backend.app.api.live:create_live_app`을 사용한다. 이때 Greenhouse 목록과 알림 API는 제공되지 않는다.
3. 다른 터미널에서 Node.js 24로 `npm --prefix frontend ci`, `npm --prefix frontend run dev`를 실행하고 http://localhost:3000 을 연다. 백엔드 주소를 변경할 때는 `frontend/.env.local`에 `PROOFIT_API_ORIGIN=http://127.0.0.1:8000`을 설정하고 다시 시작한다.
4. `npm --prefix frontend test`, `npm --prefix frontend run build`로 요청 형식과 빌드를 확인한다.

## Vercel

- Git 저장소에서 Next.js 프로젝트를 만들고 Root Directory를 `frontend`로 설정한다. 기본 설치와 빌드 명령을 사용한다. 팀의 배포 브랜치는 `main`이다.
- Vercel에서 `PROOFIT_API_ORIGIN`을 비워 두면 화면 미리보기로 빌드된다. 입력 유형과 사용 안내를 살펴볼 수 있다. 세션 발급, 알림 조회, 전송과 저장은 하지 않는다. 로컬에서는 기존처럼 기본 주소로 연결한다.
- 실제 기능을 연결할 때는 Preview와 Production 중 필요한 환경에 `PROOFIT_API_ORIGIN`을 설정하고 다시 배포한다. FastAPI의 공개 HTTPS 주소만 넣는다. 예시 값은 `https://api.example.org`이고 끝에 `/api`를 붙이지 않는다.
- FastAPI는 상시 실행되는 별도 서버 한 프로세스에서 실행한다. 재평가 작업과 주기 수집이 프로세스에 묶여 있다. HTTPS 쿠키를 활성화하고 모델 키·DB 연결 주소·GitHub 토큰은 백엔드에만 둔다. 공개 전 요청 및 비용 상한과 긴 분석 요청의 응답 시간을 확인한다.
- 백엔드 연결 후 `/api/health`, 세션 쿠키 유지, 공고 분석, 작업물 추가 후 보류 공고 재평가, 승인과 거절, 알림 읽음, 초기화를 확인한다. 실제 기업으로 전송하지 않는다.

## Vercel 한 프로젝트에 화면과 API 함께 배포 (Services, #80)

위의 별도 서버 방식 대신, 저장소 루트의 `vercel.json`으로 Next.js(`frontend`)와 FastAPI(루트 `main.py`)를 한 도메인에 올린다. Vercel Services는 베타다.

- 프로젝트의 Root Directory는 비워 둔다(저장소 루트). `/api/*`는 FastAPI로, 나머지는 화면으로 간다. 화면은 `PROOFIT_INTEGRATED=1`로 빌드되므로 `PROOFIT_API_ORIGIN`은 넣지 않는다.
- 환경변수는 API에만 쓰인다: `DATABASE_URL`(Supabase, 포트 5432), `OPENAI_API_KEY`, `GITHUB_TOKEN`, `GREENHOUSE_BOARDS`, `CRON_SECRET`(긴 임의 문자열). `COOKIE_SECURE`는 넣지 않는다(HTTPS 쿠키).
- 배포 전에 `supabase/migrations/20261216100000_work_reassessments.sql`을 적용한다. 서버리스 인스턴스는 요청마다 바뀔 수 있어 작업물 재평가 상태를 이 표에 둔다.
- 응답을 보낸 뒤의 작업이 끝까지 돈다는 보장이 없다. 그래서
  - 작업물 재평가는 화면이 2초마다 `GET /api/users/{user}/works/reassess`로 상태를 물을 때 남은 일을 이어서 돌린다. 다른 인스턴스가 돌리는 중이면 기다리지 않고 지금 상태를 돌려준다.
  - 바뀐 공고의 승인 전 재평가는 409를 돌려주기 전에 그 요청 안에서 끝낸다.
  - Greenhouse 수집과 화면을 닫아 남은 재평가는 cron(`GET /api/cron/greenhouse`, `Authorization: Bearer $CRON_SECRET`)이 맡는다. 수집을 먼저 하고 남은 재평가는 한 번에 3개까지 돌린다. 겹친 cron은 DB 잠금으로 한 번만 돈다. Vercel cron은 실패해도 다시 부르지 않아 다음 cron이 이어서 한다.
  - 잠금을 쥔 연결이 끊기지 않고 멈춰도 DB가 15분 뒤 끊어 잠금을 푼다.
  - 시작 단계(lifespan)가 돌지 않은 인스턴스는 Greenhouse 공고 승인을 503으로 막는다.
- cron은 30분마다(`*/30 * * * *`) 돈다. 단독 서버의 수집 주기(`GREENHOUSE_INTERVAL_SECONDS` 기본 1800초)와 같다. 팀은 Pro 요금제다. Hobby로 옮기면 하루 한 번보다 잦은 cron 때문에 배포가 실패하니 `schedule`을 `0 0 * * *` 같은 하루 한 번으로 바꾼다.
- 한 요청은 기본 300초 안에 끝나야 한다. Pro는 함수 설정으로 800초까지 늘릴 수 있다. 보류 공고가 많으면 재평가 한 번이 길어질 수 있으니 배포 뒤 시간을 재고, 넘으면 늘린다.
- 인스턴스마다 DB 연결 풀을 연다(처음 4개, 붐비면 최대 15개: 대화 5·잠금 5·수집 3·수집 잠금 2). 재평가와 cron은 잠금용 연결을 하나씩 더 쓴다. 미리보기에서 Supabase 연결 수 상한을 넘지 않는지 동시 접속을 확인한다.
- 배포 뒤 확인: `/api/health`, 세션 쿠키 유지, 공고 분석, 작업물 추가 → 재평가 결과, 승인·거절, 알림 읽음, 초기화, `CRON_SECRET` 없이 cron 호출 시 401.
