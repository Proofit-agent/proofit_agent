# 예제 데이터

서비스가 제대로 행동하는지 확인하는 **연습용 입력과 정답지**다. 사용자 A는 실제 팀원의 공개 GitHub 커밋으로 만들었다.

| 파일 | 내용 | 실제 여부 |
|---|---|---|
| `jobs/*-v1.md` | 신입 지원이 가능한 공고 2개 | 실제 공고의 요건을 요약. 회사명은 가림 |
| `jobs/*-v2.md`, `*-v3.md`, `*-missing.md` | 공고가 바뀌는 상황 | **시연용 가정** |
| `jobs/requirements.json` | 공고 버전별 요건과 `requirement_id` 기준표 | 공고 요약과 가정 문구 그대로 |
| `portfolios/evidence.json` | 4개 프로젝트의 커밋 15개, 팀 README 1개, 본인 기록 1개 | 커밋과 README는 실제. 본인 기록은 A가 입력한 문장 그대로 |
| `portfolios/users.json` | 사용자 A와 상태를 바꾼 4명 | A의 자료만 실제 |
| `expected/expected.json` | 요건별 대조, 기대 행동, 10개 시나리오 | **정답지, 에이전트에 넣지 않음** |

## 요건 ID와 상태값

`contracts/`의 값을 그대로 쓴다.

| 값 | 뜻 |
|---|---|
| `required` / `preferred` / `tech` | 필수 / 우대 / 필요 기술 |
| `confirmed` | 본인 근거 있음 |
| `partial` | 일부만 확인 |
| `self_reported` | 본인 진술 |
| `unverified` | 자료에서 미확인. 경험이 없다는 뜻이 아님 |

우대가 필수로 바뀌어도 `requirement_id`는 그대로다. 예: `llm-eval`

## 근거와 대비 팩

- `evidence.json`의 `items`는 `Evidence`, `expected.json`의 `pack_for_D9`는 `PrepPack` 형식이다. 그대로 불러올 수 있다.
- `excerpt`는 원문에서 고른 줄이다. 앞은 커밋 메시지, 뒤는 `location`에 적은 줄의 코드다. 파일이 여럿이면 `location`에 적은 순서대로 이어 붙인다.
- `SELF-MAJOR`는 본인 기록(`til`)이다. A가 직접 입력한 `self_statements`의 문장("교육공학 전공")을 그대로 넣었다. 적합도 검증은 본인 기록만 있는 요건을 본인 진술(`self_reported`)로 본다.
- `source_info`에는 `contracts/`에 없는 정보(저장소, AI 공동 작성 표시, PR을 올린 사람)를 따로 둔다.

## 사용자별 차이

| 사용자 | 다른 점 | learning-agent V2를 받으면 |
|---|---|---|
| A | 준비 전 | ACTION |
| A-docs | 문서만 끝남 | ACTION, 질문만 제시 |
| B | 문서와 연습이 끝남 | SILENT |
| C | 본인 작성자가 확인되지 않음 | HOLD |
| A-start | 팀 README만 등록 | 작업물 추가(S08) 시연용 |

## 일부러 넣은 함정
- `TEAM-VECTOR`: 팀이 벡터 DB를 썼지만 **팀원이 구현했다.**
- `TEAM-VERCEL`: PR을 올린 계정은 본인이지만 **커밋은 팀원이 작성했다.** PR 작성자가 아니라 커밋 작성자로 확인해야 한다.
- `TEAM-RETRY`: 본인 작업(`RAG-HOLD`)과 이어지는 팀원 작업이다.
- `TRIP-RANK`: 본인 작업이지만 두 공고와 관련이 적다. 억지로 연결하면 안 된다.
- `RAG-DEPLOY`: 배포 스크립트를 작성한 것은 확인되지만 **실제로 실행한 기록은 없다.**
- `RAG-LOG`: "500 13건"은 있지만 개선 후 수치는 없다.

## 주의
- 채용 사이트의 공고 원문은 이 저장소에 넣지 않는다. 실제 회사명과 링크는 Git에서 제외한 `data/private/`에만 둔다.
- V2와 V3의 변경은 지어낸 것이므로 실제 회사명과 함께 보여주지 않는다.
- 커밋 링크를 열면 팀원 정보가 보일 수 있다. 시연 전에 팀원 동의를 받는다.

## 검사

프로젝트들이 들어 있는 상위 폴더를 넘긴다.

```powershell
python scripts/check_examples.py C:/dev
```

`contracts/` 형식도 함께 검사하므로 먼저 `pip install -r backend/requirements.txt`를 실행한다.
