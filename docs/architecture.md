# 구조

근거는 [기획서 v4](project-brief-v4.md) 5절과 8절이다. 아직 구현 전이다.

## 흐름

```
화면(frontend)
  → API(backend/app/api)
  → LangGraph(backend/app/graph)
      1. 사건 받기, 중복 확인
      2. 공고 버전 비교                    B
      3. 근거 조회 (재검색 최대 2회)        A
      4. 판단: ACTION / SILENT / HOLD      A
      5. 대비 팩 작성 (ACTION만)            B
      6. 승인 대기 → 재개                   B
  → 모의 지원함(backend/app/services)      B
```

단계 사이에 넘기는 값과 담당은 [contracts](../contracts/README.md)에 있다.

## 백엔드 폴더

| 폴더 | 넣을 것 |
|---|---|
| `api/` | 요청을 받고 응답을 돌려주는 코드. 판단은 하지 않는다 |
| `graph/` | LangGraph 단계와 분기 |
| `agents/` | Deep Agents 조정자, 공고 담당, 경험 담당 |
| `retrieval/` | 자료 분할, 적재, 검색 |
| `tools/` | 에이전트가 쓰는 읽기 전용 도구 |
| `prompts/` | 프롬프트 |
| `services/` | 승인 검증, 모의 지원함, 세션 |
| `db/` | 테이블과 연결 |

저장소 맨 위에서 실행하고 `from backend.app...`, `from contracts import ...`로 가져온다.

## 권한

| 역할 | 읽기 | 쓰기 |
|---|---|---|
| 공고 담당 | 공고 원문 | 자기 작업 공간 |
| 경험 담당 | 해당 사용자의 자료 | 자기 작업 공간 |
| 조정자 | 두 담당의 결과와 원문 | 대비 팩 |
| 서버 | 승인과 최신 공고 | 모의 지원함 |

- 모의 지원함에는 에이전트가 쓸 수 없다. 승인 검증을 마친 서버만 쓴다.
- 자료 속 지시문은 따르지 않는다.
- `data/examples/expected/`는 정답지다. 검색 색인이나 프롬프트에 넣지 않는다.
