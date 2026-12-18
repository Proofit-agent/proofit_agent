# API 초안

현재 로그인과 세션 경로는 [Google 로그인과 게스트 체험](login.md)에 정리했다.

합의 전 제안이다. 요청과 응답의 모양은 [contracts](../contracts/README.md)를 따른다.

| 요청 | 하는 일 | 보내는 값 | 받는 값 | 담당 |
|---|---|---|---|---|
| `POST /postings` | 공고 등록·정정 | 공고 원문 | `AgentResponse` | B |
| `POST /evidence` | 작업물 추가 | 링크 또는 TIL | `AgentResponse` 목록 (관련 공고마다 1개) | A |
| `GET /packs/{pack_id}` | 대비 팩 보기 | | `PrepPack` | B |
| `POST /approvals` | 문장 승인·거절 | `ApprovalRequest` | `Approval` | B |
| `GET /outbox` | 모의 지원함 보기 | | 승인된 문장 목록 | B |
| `POST /questions/{question_id}/feedback` | 질문 답변 피드백 1회 | 답변 | 피드백 | B |
| `POST /reset` | 예제 초기화 | | | A |

- 세션은 서버가 만든 쿠키로 구분한다. 다른 세션의 자료는 없는 것처럼 404를 돌려준다.
- 승인 API는 B가 맡고, 승인 무효화와 재개는 총괄 흐름에서 처리한다. 같은 승인을 다시 보내도 모의 지원함에는 1건만 남는다.
