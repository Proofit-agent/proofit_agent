# Google 로그인과 게스트 체험

채팅 홈 오른쪽 위에서 **로그인 → Google로 계속하기**를 누른다. 첫 로그인은 가입도 겸한다.
게스트 기록은 기존 브라우저에 남고 계정으로 복사되지 않는다. 계정에서 로그아웃하면 해당 브라우저의 게스트 기록으로 돌아간다.
작성 중인 초안은 이동하면 사라진다. **기록 초기화**는 게스트에서만 가능하다.
로그인한 계정의 기록을 지우는 기능은 아직 없다. 계정 기록은 서버에 남고, 같은 계정으로 다시 로그인하면 이어서 볼 수 있다.

## 배포 전 설정

1. 운영 PostgreSQL의 마이그레이션 이력을 확인하고 `supabase/migrations/20261217100000_google_login.sql`을 적용한다. 이 파일은 #82의 `20261217090000_work_reassessment_events.sql` 다음 순서다.
2. [Supabase Google 설정](https://supabase.com/docs/guides/auth/social-login/auth-google)에 따라 Google Cloud에 웹용 OAuth 클라이언트를 만든다. Google의 승인된 리디렉션 URI는 Supabase의 Google 공급자 화면에 나온 `https://<ref>.supabase.co/auth/v1/callback`이다. 클라이언트 ID와 Secret은 Supabase Google 공급자 설정에 넣고 활성화한다.
3. Supabase Auth의 URL Configuration에서 Site URL에 앱 주소를, Redirect URLs에 정확한 `https://<앱 도메인>/api/auth/callback`을 등록한다. 테스트 환경은 실제 사용할 호스트만 추가한다.
4. FastAPI 환경에 아래 값을 설정한다. 로컬은 프런트 주소 `http://localhost:3000`과 `COOKIE_SECURE=0`을 사용한다. Supabase에도 로컬 콜백 주소를 등록한다.

| 변수 | 값 |
|---|---|
| DATABASE_URL | 같은 프로젝트의 PostgreSQL 세션 풀러 주소 |
| SUPABASE_URL | https://<ref>.supabase.co |
| SUPABASE_PUBLISHABLE_KEY | 해당 프로젝트의 publishable 키 |
| PROOFIT_APP_ORIGIN | 브라우저에서 접속하는 앱의 정확한 출처. 경로 없이 HTTPS로 설정 |
| COOKIE_SECURE | 운영은 1 (기본값) |

서버에 Google Secret이나 Supabase service_role 키를 넣을 필요가 없다. OAuth 설정이 없을 때는 게스트로 이용한다.
프런트 단독 미리보기에서는 로그인할 수 없다. Vercel 미리보기 배포도 배포마다 주소가 달라 `PROOFIT_APP_ORIGIN`과 Supabase Redirect URL에 맞지 않으므로 로그인할 수 없다. 미리보기에서는 게스트 기능만 확인하고, 로그인은 운영 주소에서 확인한다.

## 서버 동작

- `POST /api/auth/google`에서 브라우저 출처를 대조하고 10분짜리 HttpOnly 검증 쿠키를 발급한다. [PKCE](https://supabase.com/docs/guides/auth/sessions/pkce-flow)로 인증한 뒤 `GET /api/auth/callback`이 서버에서 코드를 교환하고 Supabase 사용자 정보를 조회한다.
- 계정별 작업 공간은 확인한 UUID로 결정한다. 기존 API에서 사용하는 `guest` 경로는 작업 공간 안의 사용자 키이다. 클라이언트가 보낸 UUID나 게스트 쿠키로 회원 작업 공간에 들어갈 수 없다.
- 기기별 로그인은 7일간 유효하다. DB에는 토큰 해시와 일부 가린 이메일을 저장한다. Supabase 액세스·갱신 토큰은 저장하지 않는다. Proofit 세션은 자체 만료되므로 Google이나 Supabase에서 연결을 해제해도 이미 발급된 세션이 즉시 취소되지는 않는다.
- `GET /api/auth/me`는 로그인 가능 여부, 계정 표시명과 탭 식별용 context를 반환한다. 채팅 홈은 요청에 `X-Proofit-Context`를 붙인다. 다른 탭에서 계정이 바뀌면 재접속한다.
- `POST /api/auth/logout`은 이 기기의 로그인만 취소한다. 다른 기기와 계정 기록은 유지한다. 7일 뒤에도 같은 계정으로 다시 로그인하면 기존 작업 공간의 만료 시각이 갱신된다.
- 배포 후에는 서로 다른 두 브라우저에서 동일 계정의 작업물 복원, 다른 계정 격리, 로그아웃, 게스트 초기화, 로그인 취소를 확인한다.
