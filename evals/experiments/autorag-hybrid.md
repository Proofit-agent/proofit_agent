# AutoRAG Hybrid Search와 Top-K 비교

Proofit의 BM25·벡터 후보와 점수를 두 AutoRAG 결합 함수에도 그대로 전달했다. 벡터는 고정한 [multilingual-e5-small ONNX 체크포인트](https://huggingface.co/Xenova/multilingual-e5-small/tree/761b726dd34fb83930e26aab4e9ac3899aa1fa78)로 로컬에서 계산해 같은 실행 안에서 재사용했다. API 호출이나 키는 필요하지 않다. 운영에서 쓰는 OpenAI 임베딩의 성능이나 에이전트의 최종 적합도 판단은 이 실험으로 검증하지 않았다.

개발용 합성 사용자 6명(496질의)에서 [AutoRAG RRF](https://marker-inc-korea.github.io/AutoRAG/nodes/retrieval/hybrid_rrf.html)의 상수 10·30·60·80과 [AutoRAG CC](https://autorag-docs.nomadamas.org/legacy/nodes/retrieval/hybrid_cc.html)의 벡터 가중치 0.25·0.5·0.75를 비교했다. CC는 이론적 최솟값을 기준으로 점수를 정규화했다. 검색당 5개 청크를 쓰는 기존 적합도 검색에 맞춰 K=5에서 오답 노출이 Proofit 이하인 구성 중 Recall이 가장 높은 값을 고르는 규칙을 적용했다. 두 계열 모두 이 조건을 충족하는 구성이 없어 오답 노출이 가장 낮은 RRF 60과 CC 0.75를 검증용으로 넘겼다. K는 최종 청크 개수이며, 같은 근거의 여러 청크는 여러 자리를 사용해도 정답으로 한 번만 계산한다.

## 검증 결과

합성 사용자 3명(288질의)의 결과다. Recall과 Precision의 분모에는 strict 정답이 있는 176질의를 사용했다. Precision은 맞힌 고유 근거 수를 K로 나눈 값이다. 오답 노출은 전체 288질의의 Top-K에 지정된 함정 근거가 하나라도 나온 비율이다.

| K | 검색 | Recall | Precision | 오답 노출 |
| ---: | --- | ---: | ---: | ---: |
| 1 | Proofit | 74.43% | 77.27% | 14.93% |
| 1 | AutoRAG RRF 60 | 73.86% | 76.70% | 14.93% |
| 1 | AutoRAG CC 0.75 | 69.03% | 71.59% | 19.10% |
| 3 | Proofit | 87.22% | 30.87% | 32.64% |
| 3 | AutoRAG RRF 60 | 86.93% | 30.68% | 33.33% |
| 3 | AutoRAG CC 0.75 | 85.80% | 30.49% | 36.81% |
| 5 | Proofit | 90.34% | 19.32% | 47.22% |
| 5 | AutoRAG RRF 60 | 90.34% | 19.32% | 47.22% |
| 5 | AutoRAG CC 0.75 | 90.62% | 19.55% | 50.69% |
| 10 | Proofit | 96.31% | 10.45% | 80.21% |
| 10 | AutoRAG RRF 60 | 96.31% | 10.45% | 80.21% |
| 10 | AutoRAG CC 0.75 | 96.88% | 10.51% | 80.21% |

K=5에서 RRF는 Proofit과 같은 수치를 기록했다. CC는 Recall을 0.28%p 높였고 오답 노출은 3.47%p 증가했다. 세 검색기 모두 K=10에서 질의의 80.21%에 함정 근거가 포함됐다. 이 데이터에서 결합 방식 교체나 K 상향을 뒷받침할 개선은 확인되지 않았다.

## 재현

[평가 환경](autorag-bm25.md)을 준비하고 저장소 루트에서 실행한다. 첫 실행의 `--download-model`은 공개 모델 파일을 받는다. 이후에는 옵션을 빼고 캐시에서 로드할 수 있다.

```powershell
& $evalPython -m evals.experiments.autorag_hybrid --download-model --output (Join-Path $env:TEMP "autorag-hybrid.json")
```

AutoRAG 0.3.28은 CPU 환경에서 종료할 때 사용하지 않은 vLLM 정리 코드의 Torch 경고를 출력할 수 있다. 실행 결과는 JSON 출력과 프로세스 종료 코드로 확인한다.
