# AutoRAG Legacy 오프라인 검색 비교

저장소 루트에서 평가 전용 Python 3.12 환경을 만든 뒤 실행한다. API 키 없이 실행할 수 있다.

```powershell
$evalEnv = Join-Path $env:TEMP "proofit-autorag"
uv venv --python 3.12 $evalEnv
$evalPython = Join-Path $evalEnv "Scripts/python.exe"
uv pip install --python $evalPython -r evals/experiments/requirements-autorag.txt
& $evalPython -m evals.experiments.autorag_bm25 --split dev --output (Join-Path $env:TEMP "autorag-dev.json")
& $evalPython -m evals.experiments.autorag_bm25 --split holdout --output (Join-Path $env:TEMP "autorag-holdout.json")
```

합성 사용자 U02–U07의 496개 질의를 개발용으로, U08–U10의 288개 질의를 검증용으로 사용했다. 사용자별 근거만 색인하고 각 요건의 원문과 바꿔 쓴 질의에서 같은 청크를 비교했다. 검색 결과는 근거 ID로 중복을 제거하고 기존 strict 정답과 대조했다.
비교 대상은 Proofit BM25, Proofit 토큰을 사용하는 AutoRAG BM25, Kiwi 토큰을 사용하는 AutoRAG BM25다.
AutoRAG 쪽 두 구성은 [AutoRAG Legacy 0.3.28](https://pypi.org/project/AutoRAG/0.3.28/)의 BM25 점수 계산을 사용한다.

| 분할 | 검색 구성 | Recall@3 | MRR@10 | 오답 근거 노출@3 |
| --- | --- | ---: | ---: | ---: |
| 개발 | Proofit | 68.37% | 0.6643 | 35.48% |
| 개발 | AutoRAG + Proofit 토큰 | 67.90% | 0.6602 | 34.07% |
| 개발 | AutoRAG + Kiwi | 67.31% | 0.6654 | 34.07% |
| 검증 | Proofit | 80.40% | 0.7612 | 35.76% |
| 검증 | AutoRAG + Proofit 토큰 | 80.40% | 0.7574 | 35.76% |
| 검증 | AutoRAG + Kiwi | 75.28% | 0.7112 | 57.99% |

Recall과 MRR은 strict 정답이 있는 질의에서 계산했다(개발 284건, 검증 176건). 오답 근거 노출은 모든 질의에서 상위 3건 안에 미리 지정한 함정 근거가 하나라도 나온 비율이다.
검증 질의에서 AutoRAG로 BM25를 교체할 근거는 없었다. Kiwi 구성은 개발용 결과에서 보인 오답 근거 노출 감소가 검증용에서 재현되지 않았다.
이번 결과의 적용 범위는 합성 데이터의 근거 검색이다. 같은 데이터 분할로 진행한 후속 실험은 [Hybrid Search와 Top-K 비교](autorag-hybrid.md)에 정리했다.
