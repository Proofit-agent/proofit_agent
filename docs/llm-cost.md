# LLM 토큰·비용 측정과 줄이기 (#106)

값은 모두 **실측**, **추정**, **시뮬레이션**, **미측정** 중 하나로 적는다. 실제 모델 측정 결과는 `evals/results/llm-cost-*.json`에 남긴다.

## 측정

`backend/app/llm/usage.py`가 LangChain configure hook으로 모든 LangChain 모델 호출에 콜백을 붙인다. 에이전트 코드는 고치지 않는다.

| 필드 | 출처 |
|---|---|
| agent_name | 호출의 조상 실행 중 `run_name`(posting_extract, strategy, fit_search, fit_search_review, portfolio). 없으면 가장 바깥 실행 이름 |
| node_name | LangGraph 메타데이터 `langgraph_node` (총괄 그래프면 `step_posting` 등, Deep Agents 안이면 `model`) |
| trace_id | 가장 바깥 실행의 run_id. LangSmith 추적이 켜져 있으면 LangSmith trace ID와 같다 |
| model_name, provider | 응답 메타데이터 `model_name`, 호출 메타데이터 `ls_provider` |
| input/output_tokens | `usage_metadata` |
| cached_input_tokens, cache_creation_tokens | `usage_metadata.input_token_details`의 `cache_read`, `cache_creation`. 응답에 없으면 **None(미측정)**, 0으로 채우지 않는다 |
| cache_hit_ratio | cache_read / input_tokens. 캐시 정보가 없으면 None |
| estimated_cost | 측정 토큰 × 공개 가격표. 가격표에 없는 모델은 None |
| latency_ms, execution_status | 콜백 시작~끝, success/error |

- 켜기: `LLM_USAGE_LOG=1`이면 공고·작업물 사건마다 `proofit.llm_usage` 로거로 호출당 JSON 한 줄을 남긴다. 프롬프트, 답, 키, 세션·사용자 ID는 남기지 않는다.
- 평가: `python -m evals.experiments.llm_cost` (`--dry-run`은 API 없이 예상 호출·비용만 본다).
- 임베딩 호출은 LangChain 콜백을 거치지 않아 재지 않는다(미측정).

### 가격 (공개 가격표, 2026-12-18 확인)

https://developers.openai.com/api/docs/pricing, Standard, 272K 이하 문맥, USD / 1M 토큰

| 모델 | 입력 | 캐시 읽기 | 캐시 쓰기(30분) | 출력 |
|---|---|---|---|---|
| gpt-6-luna | 0.10 | 0.01 | 0.125 | 0.50 |

Claude Sonnet(hybrid 모드)은 이 표에 넣지 않았다. 비용은 미측정으로 남는다.

## 공식 문서로 확인한 것

- OpenAI 프롬프트 캐싱(https://developers.openai.com/api/docs/guides/prompt-caching): GPT-5.6 이후 최소 1,024 입력 토큰, 앞부분(prefix)이 같아야 맞는다. 도구 정의와 구조화된 출력 스키마도 앞부분에 들어가므로 순서와 스키마를 바꾸지 않아야 한다. GPT-5.6 이후는 `prompt_cache_key`가 캐시 최적화에 필요하지 않다(계정 분리용). 캐시는 조직 밖과 나누지 않는다. gpt-6-luna가 이 규칙에 들어간다는 문장은 문서에 따로 없다(가격표에는 캐시 쓰기 요금이 있다).
- 캐시 쓰기는 더하는 요금이 아니라 입력 토큰에 붙는 다른 단가다(30분 쓰기 = 입력 단가 × 1.25). 암묵적 캐시에서도 쓰기 요금이 붙는지는 문서만으로 확정하지 못했다. 실측의 `cache_creation_tokens`로 확인한다.
- Deep Agents 0.7.53(설치본 = 최신 릴리스): 기본으로 파일시스템 도구, 하위 에이전트(`task`), 요약 미들웨어가 붙는다. 자동 프롬프트 캐싱은 Anthropic·Bedrock 모델만이고 OpenAI는 문서에 없다. 요약은 모델 입력 한도의 85%에서 시작한다. 파일시스템 미들웨어를 빼는 것은 문서상 막혀 있고, 도구는 하네스 프로필의 `excluded_tools`로 숨길 수 있다.
- 패키지는 올리지 않았다.

## 발견한 문제

1. **측정이 없었다.** LangSmith 추적은 있었지만 에이전트별 토큰·캐시·비용을 모아 볼 방법이 없었다.
2. **B 경로의 프롬프트는 이미 캐시 친화적이다.** 고정 지시가 system 맨 앞, 공고·근거·이전 결과가 human 뒤, 재시도는 맨 뒤에 붙는다. 다만 공고 추출과 대비 팩 프롬프트는 전체가 634~1,073토큰(추정, o200k_base, 스키마 제외)이라 1,024 최소 길이 근처이고, 고정 부분은 그보다 짧아 사용자 사이에서 캐시가 맞을 여지가 거의 없다. 늘려서 맞추면 비용만 는다.
3. **뒤 단계가 실패하면 끝낸 공고 추출을 다시 한다.** 총괄은 AgentFailure 때 상태를 되돌리므로, 같은 원문을 다시 보내면 추출을 처음부터 다시 했다. → 이번 PR에서 고쳤다.
4. **(A 담당, 제안만) fit_search 반복 호출마다 안 쓰는 Deep Agents 도구 정의가 붙는다.** 도구 정의 3,051토큰 중 fit_search 자체 도구는 219토큰이고 나머지(ls, read_file, write_file, edit_file, delete, glob, grep, task)는 쓰지 않는다(추정, o200k_base로 셈). 앞부분이 고정이라 두 번째 호출부터는 캐시 읽기(10%)로 청구될 것으로 보지만 실측 전이다. `excluded_tools`로 숨기면 매 호출 약 2,800토큰이 준다.
5. **(A·총괄, 제안만) HOLD 뒤 재검색은 같은 입력으로 fit_search를 최대 2번 더 돌린다.** 기획서의 "최대 2회 재검색"(S04)이라 지우지 않았다. 입력(공고 버전, 근거 해시)이 같으면 재검색을 건너뛰는 선택지를 A와 논의할 만하다.

## 적용한 것

| 무엇 | 어디 | 끄는 법 |
|---|---|---|
| 호출별 측정과 로그 | `backend/app/llm/usage.py`, `SavedPostings._handle` | `LLM_USAGE_LOG` 미설정(기본 꺼짐) |
| 끝낸 공고 추출 재사용 | `backend/app/services/postings.py` `ExtractionMemo` | `PROOFIT_REUSE_EXTRACTION=0` |
| 프롬프트 앞부분 회귀 테스트 | `backend/tests/test_llm_usage.py` | - |

재사용 규칙: 열쇠는 (세션, 사용자, 공고 ID), 값은 마지막 성공 추출 하나. 원문·직전 요건·모델·지시문의 해시가 같을 때만 쓴다. 다른 사용자와 나누지 않고, 원문이나 직전 요건이 바뀌면 버린다. 실패한 추출은 기억하지 않는다. 메모리에만 있고 256개를 넘으면 오래된 것부터 버린다. 추출된 요건 문구·ID·구분은 그대로이고 원문 확인(`_checked`)을 거친 값만 남는다.

## 전후 워크플로

```
전: 공고 원문 → 추출(LLM) → 경험 → 적합도(LLM 반복) ✗ 실패 → 되돌림
    같은 원문 다시 → 추출(LLM) → ...
후: 공고 원문 → 추출(LLM, 결과 기억) → 경험 → 적합도 ✗ 실패 → 되돌림
    같은 원문 다시 → 추출(기억한 결과) → ...
```

## 결과

| 항목 | 전 | 후 | 구분 |
|---|---|---|---|
| 같은 원문 3번(뒤 단계 실패) 때 추출 호출 | 3 | 1 | 실측(가짜 모델로 호출 수만 셈) |
| 참고: 요청당 7회, 반복 4,000 + 신규 1,000토큰, 읽기 90% 할인 | 입력 $0.00350 | $0.00134 (61.7%↓), 쓰기 1.25배 반영 시 $0.00144 (58.9%↓) | 시뮬레이션 |
| 평균 입력·출력·캐시 읽기 토큰, 적중률, 호출 수, 비용, 평균·P95 시간 (cold/warm) | 미측정 | 미측정 | 실제 모델 실행 승인 후 |
| RAG Recall/Precision@K, MRR, NDCG@K | 변경 없음 | 변경 없음 | 검색 코드를 고치지 않음. 기존 값은 `evals/results/retrieval-*` |
| 추출 정답지 일치, 대비 팩 검사 통과 | 미측정 | 미측정 | 실제 모델 실행 승인 후 |
| Faithfulness, Citation Validity, Eligibility Accuracy, Task Success | 미측정 | 미측정 | 이 변경이 판단을 바꾸지 않아 정답지 기반 재측정은 하지 않았다 |

실제 모델 실행 예상(추정): `--repeat 2 --with-fit` 44회 호출, 약 $0.046 (재시도·캐시 쓰기를 모두 넣은 상한 $0.11). fit_search 호출 수는 가정값이다.

## 롤백

- 재사용만 끄기: `PROOFIT_REUSE_EXTRACTION=0`
- 로그 끄기: `LLM_USAGE_LOG`를 지우거나 0
- 전체: 이 PR을 되돌린다(새 파일과 `postings.py` 변경뿐이라 다른 코드에 영향이 없다)
