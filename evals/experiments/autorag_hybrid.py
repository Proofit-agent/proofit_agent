"""Compare Proofit and AutoRAG fusion with the same local semantic scores."""

import argparse
import json
import os
from collections import defaultdict
from pathlib import Path
from statistics import mean

from backend.app.retrieval.chunks import split
from backend.app.retrieval.index import Index
from evals.datasets import retrieval_v2 as data
from evals.experiments.autorag_bm25 import USER_SPLITS
from evals.experiments.retrieval_v2 import QueryEmbeddings, evidence_cases

MODEL = "Xenova/multilingual-e5-small"
REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
CUTOFFS = (1, 3, 5, 10)
REFERENCE_K = 5  # The existing fit search looks at five chunks per query.
CHUNK_LIMIT = max(CUTOFFS)
BASELINE = "proofit"
CONFIGS = {"rrf": (10, 30, 60, 80), "cc": (0.25, 0.5, 0.75)}


class LocalE5:
    def __init__(self, download: bool) -> None:
        import numpy as np
        from huggingface_hub import hf_hub_download
        from onnxruntime import InferenceSession, SessionOptions
        from tokenizers import Tokenizer

        def artifact(name: str) -> str:
            return hf_hub_download(MODEL, name, revision=REVISION, token=False,
                                   local_files_only=not download)

        self.np = np
        self.tokenizer = Tokenizer.from_file(artifact("tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        options = SessionOptions()
        options.intra_op_num_threads = 4
        self.session = InferenceSession(artifact("onnx/model_quantized.onnx"),
                                        sess_options=options, providers=["CPUExecutionProvider"])
        self.inputs = {item.name for item in self.session.get_inputs()}

    def encode(self, texts: list[str], prefix: str) -> list[list[float]]:
        np = self.np
        vectors = []
        for start in range(0, len(texts), 16):
            encoded = self.tokenizer.encode_batch(
                [prefix + text for text in texts[start:start + 16]]
            )
            feeds = {
                "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                "attention_mask": np.asarray([item.attention_mask for item in encoded], dtype=np.int64),
                "token_type_ids": np.asarray([item.type_ids for item in encoded], dtype=np.int64),
            }
            hidden, = self.session.run(["last_hidden_state"], {
                key: feeds[key] for key in self.inputs
            })
            mask = feeds["attention_mask"][..., None]
            pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
            vectors.extend((pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).tolist())
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.encode(texts, "passage: ")

    def embed_query(self, text: str) -> list[float]:
        return self.encode([text], "query: ")[0]


def measure(samples: list[tuple[list[str], set[str], set[str]]]) -> dict:
    result = {}
    for k in CUTOFFS:
        with_gold = [(set(top[:k]), gold) for top, gold, _ in samples if gold]
        result[str(k)] = {
            "recall": mean(len(top & gold) / len(gold) for top, gold in with_gold),
            "precision": mean(len(top & gold) / k for top, gold in with_gold),
            "trap_rate": mean(bool(set(top[:k]) & traps) for top, _, traps in samples),
        }
    return result


def build_rankings(users, cases, embeddings, configs, rrf, cc):
    by_user = {user.user_id: user for user in users}
    indexes, chunk_maps = {}, {}
    for user in users:
        index = indexes[user.user_id] = Index(embeddings)
        index.add(user.evidence)
        chunks = [chunk for item in user.evidence for chunk in split(item)]
        chunk_maps[user.user_id] = {chunk: str(i) for i, chunk in enumerate(chunks)}
        if len(chunk_maps[user.user_id]) != len(chunks):
            raise ValueError(f"Duplicate chunks for {user.user_id}")
    samples = defaultdict(list)
    for case in cases:
        user = by_user[case["user"]]
        index, ids = indexes[user.user_id], chunk_maps[user.user_id]
        query = case["query"]
        evidence = {key: chunk.evidence_id for chunk, key in ids.items()}
        # Pass all candidates to fusion, just as Proofit does before truncation.
        lexical = index.search(query, k=len(ids), mode="bm25")
        semantic = index.search(query, k=len(ids), mode="vector")
        lex_ids, sem_ids = [ids[h.chunk] for h in lexical], [ids[h.chunk] for h in semantic]
        lex_scores, sem_scores = [h.score for h in lexical], [h.score for h in semantic]
        rankings = {
            BASELINE: [ids[h.chunk] for h in index.search(query, k=CHUNK_LIMIT, mode="hybrid")]
        }
        for family, values in configs.items():
            for value in values:
                if not lexical:
                    ranked = sem_ids[:CHUNK_LIMIT]
                elif family == "rrf":
                    ranked, _ = rrf((sem_ids, lex_ids), (sem_scores, lex_scores), value, CHUNK_LIMIT)
                else:
                    ranked, _ = cc(sem_ids, lex_ids, sem_scores, lex_scores, "tmm", value,
                                   CHUNK_LIMIT, -1.0, 0.0)
                rankings[f"{family}-{value}"] = ranked
        for name, ranking in rankings.items():
            # Cut the ranked chunks first. Multiple chunks from one source consume
            # multiple slots but can only count as one retrieved gold evidence ID.
            top = [evidence[key] for key in ranking]
            samples[name].append((top, set(case["gold"]["strict"]), set(user.traps)))
    return {name: measure(rows) for name, rows in samples.items()}


def select(dev: dict, family: str):
    key = str(REFERENCE_K)
    baseline_traps = dev[BASELINE][key]["trap_rate"]
    eligible = [v for v in CONFIGS[family] if dev[f"{family}-{v}"][key]["trap_rate"] <= baseline_traps]
    candidates = eligible or CONFIGS[family]

    def quality(value):
        point = dev[f"{family}-{value}"][key]
        return ((0 if eligible else -point["trap_rate"]), point["recall"], -point["trap_rate"])

    return max(candidates, key=quality)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--download-model", action="store_true")
    args = parser.parse_args()
    embeddings = QueryEmbeddings(LocalE5(args.download_model))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from autorag.nodes.hybridretrieval.hybrid_cc import fuse_per_query
    from autorag.nodes.hybridretrieval.hybrid_rrf import rrf_pure

    users, postings, labels = data.users(), data.postings(), data.relabels()
    result = {"model": MODEL, "revision": REVISION}
    configs = CONFIGS
    for stage, ids in USER_SPLITS.items():
        group = [user for user in users if user.user_id in ids]
        if tuple(sorted(user.user_id for user in group)) != ids:
            raise ValueError(f"Unexpected fixture users for {stage}")
        cases = evidence_cases(group, postings, labels)
        metrics = build_rankings(group, cases, embeddings, configs, rrf_pure, fuse_per_query)
        result[stage] = {"users": ids, "queries": len(cases),
                         "strict_queries": sum(bool(c["gold"]["strict"]) for c in cases), "metrics": metrics}
        if stage == "dev":
            configs = {family: (select(metrics, family),) for family in CONFIGS}
            result["selected"] = configs
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
