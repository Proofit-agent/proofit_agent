# PROOFIT

PROOFIT은 구직자의 작업 기록과 채용 공고를 이어 주는 개인 에이전트입니다. 새 공고나 새 작업물이 생기면 본인이 직접 한 일로 증명할 수 있는 요건을 다시 확인하고, 준비할 것이 있을 때만 근거가 붙은 지원 문장과 예상 면접 질문을 준비합니다.

2026 LangChain Personal Agent Hackathon 제출작입니다. 화면은 [proofit-five.vercel.app](https://proofit-five.vercel.app)에서 볼 수 있고, `main` 브랜치가 배포됩니다.

## 왜 만드는가

구직자는 관심 공고를 읽을 때마다 커밋, PR, 학습 기록을 뒤져 본인이 맡은 일을 다시 확인합니다. 이번 주에 만든 작업물이 지난주에 보류한 공고에 도움이 되는지도 직접 기억해야 합니다.

| 상황 | 사용 전 | 사용 후 |
|---|---|---|
| 새 공고 | 요건마다 예전 작업물을 찾아본다 | 요건별로 본인 근거 원문이 연결된다 |
| 새 작업물 | 보류한 공고를 기억해 다시 연다 | 보류한 공고를 다시 판단하고, 증명할 수 있게 된 요건을 알려 준다 |
| 공고 정정 | 바뀐 곳을 직접 비교한다 | 바뀐 요건을 다시 보고, 이전 승인은 무효로 한다 |
| 같은 내용 반복 | 이미 본 것인지 확인한다 | 알리지 않는다 |

## 어떻게 동작하는가

```
사건 (새 공고 · 정정 공고 · 작업물 추가)
  → 공고 분석: 요건을 원문 그대로 뽑고 이전 버전과 비교한다
  → 개인 경험 분석: 사용자가 본인으로 고른 작성자의 작업만 남긴다
  → 적합도 검증: Deep Agents가 요건마다 본인 근거를 찾고, 서버가 인용을 다시 확인한다
  → 지원 전략: ACTION일 때만 대비 팩을 만든다
  → 사용자 승인 → 모의 지원함
```

| 판단 | 언제 | 무엇을 하나 |
|---|---|---|
| ACTION | 쓸 수 있는 본인 근거가 있고 준비할 일이 남았다 | 원문을 인용한 대비 팩을 만들고, 고칠 문장이 있으면 승인을 기다린다 |
| SILENT | 이미 처리한 사건이거나 준비가 끝났다 | 새 결과물을 만들거나 알리지 않는다. 기존 승인은 그대로 둔다 |
| HOLD | 본인 역할이나 공고 요건을 확인할 자료가 부족하다 | 필요한 자료를 묻는다. 판단하는 사이 근거가 바뀌었으면 최대 2회 다시 판단한다 |

대비 팩은 요건별 내 경험, 포트폴리오 문장 수정안, 예상 면접 질문, 보완점을 묶은 것입니다. 승인 대상은 포트폴리오 문장입니다.

### Deep Agents가 하는 일

Deep Agents(`create_deep_agent`)는 핵심 판단인 **적합도 검증의 근거 찾기**에 씁니다. 코드는 [fit_search.py](backend/app/agents/fit_search.py)에 있습니다.

1. 근거 목록을 보고(`list_evidence`), 요건과 가까운 줄을 찾고(`search_evidence`), 원문을 엽니다(`read_evidence`).
2. 제출용 포트폴리오나 본인 기록이 있으면 경험이 이미 정리돼 있는지도 봅니다(`search_documents`, `read_document`).
3. 요건마다 상태와 인용할 줄을 정해진 형식으로 답합니다.

직접 넣은 다섯 도구는 모두 읽기 전용입니다. 서버는 인용이 원문의 한 줄과 같은지 확인하고, 그 줄이 요건을 실제로 보여 주는지 모델에게 한 번 더 묻습니다. 통과하지 못한 인용은 버립니다.

전체 순서와 분기, 승인 대기는 LangGraph가 맡고, 공고 분석과 지원 전략은 정해진 형식으로 답하는 모델 호출입니다. 총괄이 Deep Agents 서브에이전트에 위임하는 구조는 아닙니다.

## 주요 기능

| 기능 | 내용 |
|---|---|
| 작업물 등록 | 공개 GitHub 저장소·커밋·프로필, TIL과 포트폴리오 붙여넣기, 공개 링크와 PDF·DOCX 읽기 |
| 새 작업 확인 | 등록한 GitHub 프로필을 30분마다, 또는 채팅으로 요청할 때 확인 |
| 공고 | 직접 붙여넣기, 5개 기업의 국내 개발자 공고 수집(30분마다), 희망 조건에 맞는 공고 추천 |
| 재평가와 알림 | 저장한 공고가 정정되거나 작업물이 추가되면 다시 판단하고, 달라진 요건을 알림에 표시 |
| 지원 준비 | 대비 팩, 문장 승인·거절, 공고별 포트폴리오 제안, 이력서 진단, AI 심층 면접 |
| 모의 지원함 | 승인한 문장만 저장. 실제 기업에는 보내지 않음 |
| 계정 | 게스트 체험과 Google 로그인 |

공고 수집, 추천, 새 작업 정기 확인, 알림은 PostgreSQL을 연결한 서버에서만 동작합니다.

## 지키는 원칙

- **원문 그대로 인용한다.** 근거마다 저장소, 커밋, 파일과 줄처럼 원래 위치를 남깁니다.
- **본인 작업만 내 경험으로 쓴다.** 작성자를 확인하지 못하면 문장에 쓰지 않습니다.
- **근거 없는 수치를 만들지 않는다.** 지원자 순위나 합격률은 추정하지 않습니다.
- **승인 없이 저장하지 않는다.** 공고 요건이 바뀌거나 인용한 근거가 빠지면 기다리던 승인은 무효가 됩니다.
- **같은 일을 반복해서 알리지 않는다.** 같은 사건이 다시 오면 조용히 끝냅니다.
- **세션끼리 섞이지 않는다.** 다른 세션의 대화와 승인은 보이지 않습니다.

## 실행하기

Python 3.12가 필요합니다. 화면까지 띄우려면 Node.js 24도 필요합니다. 명령은 저장소 맨 위 폴더에서 실행합니다.

```sh
git clone https://github.com/Proofit-agent/proofit_agent
cd proofit_agent
pip install -r backend/requirements.txt
```

### 1. API 키 없이 흐름 보기

```sh
python -m backend.app.demo
```

보류 → 문장 제안 → 침묵 → 승인 두 번 클릭까지 출력합니다. 판단과 문장은 **가짜 에이전트가 정해진 값으로 답한 것**이고, 사건 처리와 승인, 모의 지원함은 실제 코드입니다.

### 2. 실제 모델로 시나리오 재현하기

`.env.example`을 `.env`로 복사해 `OPENAI_API_KEY`와 `LANGSMITH_API_KEY`를 채웁니다. `LLM_PROVIDER=hybrid`면 근거 찾기에 Claude를 쓰므로 `ANTHROPIC_API_KEY`도 필요합니다. 모델 호출 비용이 듭니다.

```sh
python -m evals.experiments.scenarios_a --out evals/results/my-run.json
```

예제 데이터로 아래 시나리오를 실행하고 정답지와 비교합니다. 결과는 JSON과 Markdown으로 남고, 도구 호출과 모델 응답은 LangSmith에서 볼 수 있습니다. `--only S08`처럼 하나만 실행할 수도 있습니다.

| ID | 상황 | 기대 결과 |
|---|---|---|
| S02 | 같은 공고를 다시 받음 | ACTION → SILENT, 기존 승인 유지 |
| S04 | 요건을 읽을 수 없는 공고 | HOLD, 공고 원문을 요청 |
| S05 | 같은 공고, 면접 준비를 마친 사용자 | ACTION → SILENT |
| S06 | 승인을 두 번 누름 | 모의 지원함 1건 |
| S07 | 제안을 거절하고 다시 접속 | 거절 유지, 모의 지원함 0건 |
| S08 | 팀 README만 있다가 본인 커밋을 추가하고, 같은 커밋을 또 추가 | HOLD → ACTION → SILENT |
| S09 | 본인 작성자를 확인할 수 없음 | HOLD, 어느 작업이 본인 것인지 질문 |

### 3. 화면 띄우기

서버는 `.env`를 읽지 않으므로 환경변수를 직접 넣습니다. `DATABASE_URL`이 없으면 상태를 메모리에 두고, 서버를 끄면 사라집니다.

```sh
# macOS, Linux, Git Bash
OPENAI_API_KEY=... COOKIE_SECURE=0 python -m uvicorn --factory backend.app.api.live:create_live_app --port 8000
```

```powershell
# Windows PowerShell
$env:OPENAI_API_KEY="..."; $env:COOKIE_SECURE="0"; python -m uvicorn --factory backend.app.api.live:create_live_app --port 8000
```

다른 터미널에서 화면을 띄우고 http://localhost:3000 을 엽니다.

```sh
npm --prefix frontend ci
npm --prefix frontend run dev
```

공고 수집과 알림까지 쓰는 설정과 배포 방법은 [frontend/README.md](frontend/README.md), 로그인 설정은 [docs/login.md](docs/login.md)에 있습니다.

## 예제 데이터

[data/examples](data/examples/README.md)에 공고, 작업물 근거, 사용자 5명, 정답지가 있습니다. 공고는 실제 신입 공고의 요건을 요약하고 회사명을 가린 것이며, 정정본(V2·V3)은 시연용으로 만들었습니다. 근거는 팀원의 공개 GitHub 커밋입니다. 정답지는 판정에만 쓰고 에이전트에 넣지 않습니다.

## 기존 자산과 새로 만든 범위

- **대회 기간에 만든 것:** 이 저장소의 에이전트, 서버, 화면, 예제 데이터와 평가 코드 (첫 커밋 2026-12-14)
- **기존 자산:** 예제 근거로 쓴 팀원의 이전 프로젝트 커밋
- **공개 패키지와 서비스:** Deep Agents, LangChain, LangGraph, LangSmith, FastAPI, Next.js, Supabase, OpenAI·Anthropic API. 전체 목록은 [requirements.txt](requirements.txt)와 [package.json](frontend/package.json)에 있습니다.

## 알려진 한계

- 예제와 정답지를 직접 만들었습니다. 실제 채용 공고 전반에 대한 정확도가 아닙니다.
- 모델 판단은 실행마다 달라질 수 있습니다. 행동(ACTION·SILENT·HOLD)이 맞아도 요건별 상태는 정답지와 다를 수 있습니다.
- 예제 검증은 개발 직군 중심입니다. 다른 직군의 기록은 글로 붙여넣을 수 있지만 작성자를 확인할 수 없어 본인 진술로만 다룹니다.
- 공개 GitHub 저장소만 읽습니다. 노션, 구글 드라이브, 피그마는 자동으로 연결하지 않습니다.
- 포트폴리오 제안은 보여 주기만 합니다. 제안별 수락·거절은 아직 저장하지 않습니다.
- 이력서 진단의 검토 호출과 AI 심층 면접은 개인 정보 때문에 LangSmith에 기록하지 않습니다.
- 실제 지원, 메일 연동, 비공개 저장소는 지원하지 않습니다.

## 폴더

| 폴더 | 내용 |
|---|---|
| `frontend/` | Next.js 화면 |
| `backend/` | FastAPI 서버와 에이전트 |
| `contracts/` | 단계 사이에 주고받는 데이터 형식 |
| `data/examples/` | 예제 공고, 작업물 근거, 정답지 |
| `evals/` | 품질 평가 코드와 실행 결과 |
| `supabase/` | PostgreSQL 마이그레이션 |
| `docs/` | 기획서와 설계 문서 |
| `scripts/` | 협업 하네스와 예제 검사 |

## 문서

- [기획서 v4](docs/project-brief-v4.md): 개발 전에 쓴 계획. 실제 구현과 다른 부분은 이 README를 따릅니다.
- [구조](docs/architecture.md) · [결정 기록](docs/decisions.md) · [API](docs/api.md) · [시나리오](docs/scenarios.md) · [AI 심층 면접](docs/interview.md) · [모델 비용](docs/llm-cost.md)
- 작업 규칙과 테스트 명령: [AGENTS.md](AGENTS.md)
