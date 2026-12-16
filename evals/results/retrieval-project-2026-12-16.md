# 커밋 임베딩에 저장소 설명 붙이기 전후 비교 (#73)

- 임베딩 text-embedding-3-small, 실행 3회. 같은 실행 안에서 기준(base)과 설명(project)이 같은 임베딩 캐시를 쓴다
- 설명은 `evals/datasets/projects.json`(GitHub.describe(): description, 없으면 README 제목과 첫 문장)
- 설명(project)은 커밋 근거의 임베딩용 글에만 `[프로젝트: 설명]`을 붙인다. BM25는 두 쪽 모두 원래 글이다
  - 공고 찾기: 근거가 질문이므로 벡터 쪽 질문에만 설명을 붙인다(`Index.search(vector_query=)`)
  - 근거 찾기: 사용자 색인에 넣는 커밋의 임베딩용 글에 붙인다(`Index.add(projects=)`)
- 재현: `python -m evals.experiments.retrieval_project --runs 3 --out ...`(#72의 검색 평가 v2가 필요하다),
  `python -m evals.experiments.retrieval_compare [--projects] --out ...`

결과 파일: `retrieval-project-2026-12-16.json`(검색 평가 v2 전후), `retrieval-compare-base-2026-12-16.json`,
`retrieval-compare-project-2026-12-16.json`(예제 정답지 전후)

## 1. U01 공고 찾기 nDCG@10 (검색 평가 v2)

| 방식 | 관련도 | 근거 상태 | 기준 | 설명 | 차이 |
|---|---|---|---|---|---|
| hybrid | skill | 전체 | 0.634 | **0.796** | +0.161 |
| hybrid | skill | 절반 | 0.589 | **0.656** | +0.067 |
| hybrid | relabel | 전체 | 0.413 | **0.604** | +0.191 |
| hybrid | relabel | 절반 | 0.356 | **0.413** | +0.057 |
| vector | skill | 전체 | 0.101 | 0.577 | +0.476 |
| vector | skill | 절반 | 0.468 | 0.663 | +0.195 |
| bm25 | 모두 | 모두 | - | - | 0 (같다) |
| 모든 방식 | 모두 | 프로필 한 줄 | - | - | 0 (커밋이 아니다) |

## 2. U02~U10

저장소 주소가 있는 커밋이 없어 두 쪽의 글이 같다. 공고 찾기(3방식×2관련도×3상태)와 근거 찾기(3방식×Hit@3·MRR@10)의
사용자별 값 차이는 **모두 0**이다(`checks.others_max_abs_diff = 0.0`). 전체 평균이 바뀐 것은 U01 몫이다.

| 전체 평균 | 기준 | 설명 |
|---|---|---|
| 공고 찾기 nDCG@10(skill) hybrid | 0.912 | 0.919 |
| 공고 찾기 nDCG@10(relabel) hybrid | 0.880 | 0.889 |
| 근거 찾기 Hit@3(strict) hybrid | 0.809 | 0.813 |

## 3. U01 근거 찾기 — 섞인 결과

| 자료 | 방식 | 기준 | 설명 |
|---|---|---|---|
| 검색 평가 v2, strict 28문항 | hybrid Hit@3 | 0.643 | 0.714 (+2문항) |
| | hybrid MRR@10 | 0.499 | 0.508 |
| | vector Hit@3 | 0.643 | 0.655 |
| | vector MRR@10 | 0.602 | **0.538 (-0.064)** |
| 예제 정답지(retrieval_compare), 16문항 | vector 상위 3 적중 | 16/16 | **14/16** |
| | hybrid 상위 3 적중 | 14/16 | **13/16** |
| | bm25 | 13/16 | 13/16 |

예제 정답지에서 새로 놓친 질문은 `edu-ai-service-v1:ai-coding-tools`(정답 RAG-HOLD, EDU-NOTICE)다. 설명을 붙인 뒤 상위 3개가
RAG-DEVSET·RAG-CALC·RAG-LOG로 채워졌다. 같은 저장소의 커밋 8개가 같은 설명을 앞에 달아 서로 비슷해지고, 질문에
"AI·LLM" 맥락이 있으면 rag_project 커밋이 한꺼번에 올라온다. **공고 찾기처럼 사용자 사이·공고 사이를 가를 때는 맥락이
도움이 되지만, 한 사용자의 근거 사이를 가를 때는 구분을 흐릴 수 있다.**

## 한계

- 저장소가 있는 사용자는 U01 한 명이다. 가상 사용자에는 저장소 주소가 없어 해가 없다는 것만 보였다
- 실행 3회는 임베딩 값이 거의 같아 실행 간 차이가 거의 없다(예제 정답지는 실행별 적중이 모두 같다)
- 실제 흐름(fit_search)에는 아직 연결하지 않았다. 설명을 근거와 함께 저장하려면 contracts나 DB 구조가 바뀐다
