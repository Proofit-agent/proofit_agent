"""Compare lexical evidence retrieval on the existing synthetic fixtures."""

import argparse
import json
import os
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from statistics import mean

from backend.app.retrieval.chunks import split
from backend.app.retrieval.index import Index, terms
from evals.datasets import retrieval_v2 as data
from evals.experiments.retrieval_v2 import DEPTH, TOP, evidence_cases, evidence_metrics, top_evidence

USER_SPLITS = {
    "dev": ("U02", "U03", "U04", "U05", "U06", "U07"),
    "holdout": ("U08", "U09", "U10"),
}


def autorag_search(user: data.User, tokenize: Callable, score: Callable, make_bm25: Callable):
    # A separate index per user keeps the candidate pool identical to Proofit.
    chunks = [chunk for item in user.evidence for chunk in split(item)]
    tokens = tokenize([chunk.text for chunk in chunks])
    ids = [str(i) for i in range(len(chunks))]
    corpus = {"passage_id": ids, "tokens": tokens}
    token_sets = [set(words) for words in tokens]
    model = make_bm25(tokens) if any(tokens) else None

    def search(query: str) -> list[str]:
        if model is None:
            return []
        asked = set(tokenize([query])[0])
        eligible = [i for i, words in enumerate(token_sets) if asked & words]
        if not eligible:
            return []
        # rank_bm25 can score a matching chunk at zero or below on small corpora.
        # Filter by overlap, then keep the original chunk order for tied scores.
        candidate_ids = [ids[i] for i in eligible]
        scores = score([query], candidate_ids, tokenize, model, corpus)
        ordered = sorted(zip(eligible, scores, strict=True), key=lambda pair: -pair[1])
        return list(dict.fromkeys(chunks[i].evidence_id for i, _ in ordered[:60]))[:DEPTH]

    return search


def proofit_search(user: data.User):
    index = Index()
    index.add(user.evidence)
    return lambda query: top_evidence(index, query, "bm25")


def evaluate(users: list[data.User], cases: list[dict], build_search: Callable) -> dict:
    searches = {user.user_id: build_search(user) for user in users}
    traps = {user.user_id: set(user.traps) for user in users}
    strict_metrics, trap_hits, no_gold_returns = [], [], []
    for case in cases:
        user_id = case["user"]
        top = searches[user_id](case["query"])
        gold = case["gold"]["strict"]
        trap_hits.append(bool(set(top[:TOP]) & traps[user_id]))
        if gold:
            strict_metrics.append(evidence_metrics(top, gold, traps[user_id]))
        else:
            no_gold_returns.append(bool(top))
    return {
        "queries": len(cases),
        "queries_with_strict_gold": len(strict_metrics),
        "recall@3": mean(row["recall3"] for row in strict_metrics) if strict_metrics else None,
        "mrr@10": mean(row["rr10"] for row in strict_metrics) if strict_metrics else None,
        "trap@3_all_queries": mean(trap_hits) if trap_hits else None,
        "nonempty_without_strict_gold": mean(no_gold_returns) if no_gold_returns else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=USER_SPLITS, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from autorag.nodes.lexicalretrieval.bm25 import BM25Okapi, get_bm25_scores
    from kiwipiepy import Kiwi

    kiwi = Kiwi()

    def kiwi_terms(texts: list[str]) -> list[list[str]]:
        return [[token.form for token in kiwi.tokenize(text.casefold())] for text in texts]

    users = [user for user in data.users() if user.user_id in USER_SPLITS[args.split]]
    if tuple(sorted(user.user_id for user in users)) != USER_SPLITS[args.split]:
        raise ValueError(f"Unexpected fixture users for {args.split}")
    cases = evidence_cases(users, data.postings(), data.relabels())
    result = {
        "split": args.split,
        "users": list(USER_SPLITS[args.split]),
        "versions": {package: version(package) for package in ("AutoRAG", "kiwipiepy", "rank-bm25")},
        "proofit_bm25": evaluate(users, cases, proofit_search),
    }
    for label, tokenizer in (
        ("autorag_proofit_tokens", lambda texts: [terms(text) for text in texts]),
        ("autorag_kiwi_tokens", kiwi_terms),
    ):
        result[label] = evaluate(users, cases, lambda user: autorag_search(
            user, tokenizer, get_bm25_scores, BM25Okapi
        ))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
