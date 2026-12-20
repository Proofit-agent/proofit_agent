# 공고 정정과 작업물 추가 시 근거 인용 검증

2026-12-20, 코드 `299bf25`. 예제 데이터와 기존 정답지를 유지했다. 매회 새 프로세스에서
`scenarios_a.Runner`로 요건 추출부터 다시 실행했다. LangSmith에서 확인한 모델은
`claude-sonnet-5-5`와 `gpt-6-luna`다. 아래 인용은 각 실행의 두 번째 사건 기준이다.

- S03은 별도 로컬 PostgreSQL에 매회 마이그레이션을 적용하고 체크포인터와 모의 지원함을 연결했다.
  사용자 A에게 V2와 V3를 순서대로 보냈다. V3에서 이전에 누락된 로그와 비용 근거를 함께 확인했다.
  세 번 모두 D5 검사 통과, 최신 대비 팩 V3, 이전 V2 승인 클릭 결과 `invalidated`였다.
- S08은 `run_scenario`와 `judge`로 A-start의 최초 수신, 청킹·표 복원 등록, 같은 자료 재등록을 확인했다.
  이전에 작업물을 추가해도 조용히 끝났던 두 번째 사건에서 세 번 모두 두 작업을 인용하고 승인을 요청했다.
- 여섯 번 모두 두 번째 사건에서 문장 승인이 대기 중이었고 최종 모의 지원함은 0건이었다.

| 시나리오 | 회차 | 판단 순서 | 인용한 근거 | LangSmith trace ID |
|---|---|---|---|---|
| S03 | 1 | ACTION → ACTION | RAG-COST, RAG-HOLD, RAG-LOG | `01a291d4-0bc6-725f-adf4-6f848ec67133` |
| S03 | 2 | ACTION → ACTION | RAG-COST, RAG-HOLD, RAG-LOG | `01a291d5-b156-757f-b6fe-64730003b1bc` |
| S03 | 3 | ACTION → ACTION | RAG-COST, RAG-HOLD, RAG-LOG | `01a291d7-1ac0-7423-9878-e69c3feb6f40` |
| S08 | 1 | HOLD → ACTION → SILENT | RAG-CHUNK, RAG-TABLE | `01a291d4-07b2-73c0-bbf7-d97040a0b678` |
| S08 | 2 | HOLD → ACTION → SILENT | RAG-CHUNK, RAG-TABLE | `01a291d4-9e4a-74d4-b30d-69160c297235` |
| S08 | 3 | HOLD → ACTION → SILENT | RAG-CHUNK, RAG-TABLE | `01a291d5-3615-768c-a9a7-3c7d50763d65` |

예제 두 건의 반복 검증으로, 다른 공고의 성공률이나 대체 인용만의 효과를 측정한 결과는 아니다.
