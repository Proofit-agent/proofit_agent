# 공통 형식

두 사람의 코드가 주고받는 데이터의 모양이다. 상대방 코드가 아직 없어도 [samples.json](samples.json)을 대신 넣어 개발할 수 있다.

| 파일 | 내용 |
|---|---|
| [event.py](event.py) | 사건 |
| [response.py](response.py) | 응답, 면접 대비 팩, 승인, 포트폴리오 제안 |
| [state.py](state.py) | LangGraph 단계 사이에 넘기는 공통 상태, 공고, 근거, 준비 기록 |
| [samples.json](samples.json) | 형식에 맞는 예시 |

## 흐름

```
사건(Event) → 공고 비교(B) → 근거 조회(A) → 적합도 검증·판단(A) → 대비 팩 작성(B) → 승인(함께)
                                                  └→ 응답(AgentResponse) → 채팅(B), 검토 화면(B)
```

## 누가 무엇을 채우나

| 담당 | 상태 값 |
|---|---|
| 서버 | `run_id`, `event` |
| A (개인 경험 분석) | `evidence`, `preparation` |
| B (공고 분석) | `posting`, `previous_posting`, `changed_requirement_ids` |
| 총괄 (함께) | `retry_count`, `approval` |
| A (적합도 검증) | `matches`, `decision`, `reason`, `citations`, `ask_user` |
| B (지원 전략 작성) | `pack` |

자기 단계가 아닌 값은 읽기만 한다. B는 공고 비교 결과를 `changed_requirement_ids`로 넘기고, A는 해당 요건과 개인 근거·준비 상태를 대조한다. 변경 요건이 없는 공고 수신은 SILENT로 처리한다. 작업물 추가 사건은 변경 목록이 비어 있어도 새 증빙이 관련된 최신 공고 요건을 다시 본다. 새 버전을 가리키는 작업물 사건은 공고의 변경 요건도 함께 본다. 요건이 바뀌면 총괄이 이전 `approval`을 `invalidated`로 바꾼다.

## 꼭 지킬 것

- **같은 사건은 같은 `event_id`로 보낸다.** 중복을 이 값으로 찾는다.
- **요건의 의미가 같으면 `requirement_id`를 유지한다.** 우대가 필수로 바뀌어도 같은 값이다. 그래야 이미 준비한 기록이 이어진다.
- **`session_id`는 서버가 쿠키로 채운다.** 화면이 보낸 값을 쓰면 다른 사람의 기록이 보일 수 있다.
- **승인할 때 `document_hash`를 비교한다.** 사용자가 본 문장과 저장된 문장이 다르면 승인하지 않는다.
- **인용(`quote`)은 원문 그대로 쓴다.** 요약하면 원문과 대조할 수 없다.
- **종류와 출처를 나눈다.** `kind`는 무엇인지(커밋, 본인 기록, 팀 문서, 제출용 포트폴리오)이고, 어디서 왔는지(GitHub, 블로그, 노션, 붙여넣기)는 `location`과 `url`에 남긴다.
- **본인 기록(`kind=til`)은 근거지만 본인 진술까지만 인정한다.** TIL, 블로그 글, 노션 기록처럼 본인이 쓴 기록은 출처와 상관없이 이 종류다. 작성자를 커밋처럼 확인할 수 없어 `self_reported`를 넘지 않는다.
- **제출용 포트폴리오 문서(`kind=portfolio`)는 근거로 쓰지 않는다.** 경험이 어디에 적혀 있는지(`documented_ids`)를 찾는 데만 쓴다. `hash_evidence()`에도 넣지 않아서, 그 문서만 바뀌면 재평가하지 않는다.
- **`documented_ids`에는 제출용 포트폴리오 문서와 본인 기록이 들어간다.** 그 요건의 경험이 이미 적혀 있는 곳이다. 본인 기록은 다른 요건의 근거일 수도 있다.

## 판단별로 채우는 값

| | `pack_id` | `citations` | `approval_status` | `ask_user` |
|---|---|---|---|---|
| ACTION | 필수 | 1개 이상 | 승인받을 문장이 있을 때만 | 없음 |
| SILENT | 없음 | 선택 | 없음 | 없음 |
| HOLD | 없음 | 선택 | 없음 | 필수 |

## 포트폴리오 제안

`PortfolioReview`는 공고 한 건에 대한 제안 묶음이다. A의 대조 결과(`matches`)를 받아 B가 제안(`suggestions`)을 쓴다.

| 종류(`kind`) | 공고 요건 | 본인 근거 | 문서 위치 | 형식이 확인하는 것 |
|---|---|---|---|---|
| `lead` 앞세울 작업물 | 필수 | 필수 | 없음 | 확인된 근거 |
| `undocumented` 정리되지 않은 경험 | 필수 | 필수 | 없음 | 확인된 근거, 그 요건의 `documented_ids`가 비어 있음, 정리 문서가 하나라도 있음(`document_id`나 어떤 요건의 `documented_ids`) |
| `emphasize` 강조 | 필수 | 필수 | 선택 | 확인된 근거 |
| `trim` 줄일 것 | 없음 | 없음 | 필수 | `document_id`(붙여넣은 문서)가 있음 |
| `new_work` 새 작업물 | 필수 | 없음 | 없음 | 가리키는 요건이 모두 `unverified` |
| `back_up` 증명 보강 | 필수 | 필수 | 없음 | 가리키는 요건이 모두 `self_reported`이고, 근거는 그 요건의 근거 |

- **확인된 근거:** 가리키는 요건이 모두 `confirmed`나 `partial`이고, 인용한 근거가 그 요건들의 `evidence_ids` 안에 있다. 본인 진술(`self_reported`)만 있는 요건은 앞세우지 않고, 자료로 확인되게 할 작업을 `back_up`으로 제안한다. 본인 진술은 증명된 성과가 아니라 증명할 거리로만 인용한다.
- **제출용 문서는 근거가 아니다.** `document_id`를 `evidence_ids`에 넣으면 거절한다. 문서 안의 위치는 `document_location`에 적는다. `documented_ids`에는 본인 기록(TIL 등)도 들어갈 수 있고, 그 기록은 근거로 인용할 수 있다(#37). 포트폴리오 문서가 근거에 섞이지 않게 막는 일은 적합도 검증이 종류(`kind`)로 한다.
- **팀원 작업은 적합도 검증이 거른다.** 제안 형식은 근거의 작성자를 모르므로 `matches`를 믿는다.
- **`suggestion_id`는 `suggestion_id()`로 만든다.** 종류, 요건, 문서 위치가 같으면 같은 값이다. 공고 버전, 문구, 모델이 고른 근거는 넣지 않아서 다시 만들어도 같은 값이 나온다. 공고 ID는 넣지 않으므로 거절 기록은 `(posting_id, suggestion_id)`로 저장한다.
  - 한계: `document_location`은 모델이 쓰는 문구라서 "프로젝트 3"과 "프로젝트 3 · 쇼핑몰 화면"처럼 적는 방식이 달라지면 ID도 달라진다. 앞으로 만들 제안 작성 코드에서 위치를 문서의 항목 제목 그대로 정규화하고, 위치가 선택인 `emphasize`도 위치를 넣을지 일관되게 정할 계획이다. 형식은 이것을 확인하지 않는다.
  - 한계: 받은 정리 문서가 어느 요건도 언급하지 않고 붙여넣은 문서도 없으면, 정리 문서가 없는 것과 구분되지 않아 `undocumented`를 거절한다. 틀린 제안이 아니라 빠지는 제안이다.
- 같은 종류의 제안은 같은 요건에 하나만 낸다. 종류별로 쓰지 않는 값을 채우면 거절한다.

## 사용

```python
from contracts import Event

event = Event.model_validate(data)        # 형식이 틀리면 여기서 오류
event.model_dump(mode="json")             # 화면으로 보낼 JSON
```

LangGraph 체크포인트에는 이 형식들을 등록한다. 빠뜨리면 이후 버전에서 재시작 후 복구(S10)가 막힐 수 있다.

```python
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from contracts import CHECKPOINT_TYPES

serde = JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)
# 체크포인터를 만들 때 serde=serde로 넘긴다
```

## 형식을 바꿀 때

이 폴더는 한 줄만 고쳐도 PR이 필요하다. `samples.json`도 함께 고치고 상대방에게 알린다.
