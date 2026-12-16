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
