# PROOFIT

공고가 새로 올라오거나 내 작업물이 추가되면, 지원할 때 쓸 수 있는 경험을 찾아 포트폴리오 문장과 면접 질문을 준비하는 에이전트.

> 개발 중이다. 아직 실행할 수 있는 화면이나 서버는 없다.

## 폴더

| 폴더 | 내용 |
|---|---|
| `frontend/` | Next.js 화면 |
| `backend/` | FastAPI 서버와 에이전트 |
| `contracts/` | 두 사람의 코드가 주고받는 데이터 형식 |
| `data/examples/` | 예제 공고, 포트폴리오 근거, 정답지 |
| `evals/` | LangSmith 품질 평가 |
| `docs/` | 기획서와 설계 문서 |
| `scripts/` | 협업 하네스와 예제 검사 |

## 시작하기

```
git switch develop
git config core.hooksPath .githooks
pip install -r backend/requirements.txt
```

`.env.example`을 `.env`로 복사해 값을 채운다. 작업 규칙과 테스트 명령은 [AGENTS.md](AGENTS.md)에 있다.

## 문서

- [기획서 v4](docs/project-brief-v4.md)
- [구조](docs/architecture.md)
- [결정 기록](docs/decisions.md)
- [API 초안](docs/api.md)
- [시나리오와 결과](docs/scenarios.md)
