"""본인 근거의 검색 색인. 벡터 검색, BM25, 둘을 합친 검색(벡터+BM25)을 같은 방법으로 부른다.

- 색인에는 넘겨받은 근거만 넣는다. 사용자나 세션을 나누는 일은 근거를 넘기는 쪽(개인 경험 분석)이 한다
- 같은 근거 ID와 버전을 다시 넣으면 적재하지 않는다. 버전이 바뀌면 그 근거의 청크를 모두 바꾼다
- 벡터+BM25는 두 순위를 RRF(1/(60+순위)의 합)로 합친다. 점수의 크기가 달라도 순위만 쓰므로 섞을 수 있다
- 임베딩이 없으면 BM25만 쓴다. 테스트와 모델 없이 돌리는 곳에서 쓴다
- 청크마다 임베딩용 글과 BM25용 글이 따로다. 커밋 청크는 임베딩할 때만 저장소 설명을 `[프로젝트: 설명]`으로
  앞에 붙인다. 커밋 메시지가 세부 작업만 적어 무슨 프로젝트인지 빠진 경우를 메운다. BM25는 원래 글(제목+원문)
  그대로다. 설명의 낱말이 저장소의 모든 커밋에 똑같이 들어가 BM25 순위를 흐리기 때문이다(#73)

지금은 메모리에 둔다. pgvector는 DB가 들어오면 같은 방법(add, search)으로 바꿔 넣는다.
"""
import hashlib
import math
import os
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol
from unicodedata import normalize

from backend.app.retrieval.chunks import Chunk, split
from contracts import Evidence, EvidenceKind

Mode = Literal["vector", "bm25", "hybrid"]
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"  # OPENAI_EMBEDDING_MODEL로 바꿀 수 있다
RRF_K = 60
COMMIT_URL = re.compile(r"https://github\.com/([\w-]+/[\w.-]+?)/commit/", re.ASCII)
K1, B = 1.5, 0.75  # BM25의 일반적인 값


class Embeddings(Protocol):
    """LangChain의 Embeddings와 같은 모양이다."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class CachedEmbeddings:
    """같은 글은 한 번만 임베딩한다. 요청마다 색인을 새로 만들어도 이미 본 근거는 다시 보내지 않는다."""

    def __init__(self, embeddings: Embeddings) -> None:
        self._embeddings, self._cache = embeddings, {}

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        keys = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
        missing = list(dict.fromkeys(k for k in keys if k not in self._cache))
        if missing:
            by_key = dict(zip(keys, texts))
            self._cache.update(zip(missing, self._embeddings.embed_documents([by_key[k] for k in missing])))
        return [self._cache[k] for k in keys]

    def embed_query(self, text: str) -> list[float]:
        return self._embeddings.embed_query(text)


_default: CachedEmbeddings | None = None


def default_embeddings() -> CachedEmbeddings:
    """OpenAI 임베딩. OPENAI_API_KEY가 있어야 한다."""
    global _default
    if _default is None:
        from langchain_openai import OpenAIEmbeddings

        _default = CachedEmbeddings(OpenAIEmbeddings(
            model=os.environ.get("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)))
    return _default


def terms(text: str) -> list[str]:
    """검색 낱말. 한글 낱말은 두 글자씩도 나눠 조사·어미가 붙어도 찾는다(청킹을 → 청킹, 킹을).

    코드 이름은 밑줄과 대소문자 경계에서 나눈다(split_long → split, long). 한 글자 낱말은 쓰지 않는다.
    """
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", normalize("NFKC", text)).casefold()
    found = []
    for word in re.findall(r"[^\W_]+", text):
        if len(word) < 2:
            continue
        found.append(word)
        if len(word) > 2 and not word.isascii():
            found += [word[i:i + 2] for i in range(len(word) - 1)]
    return found


def project_of(item: Evidence) -> str | None:
    """커밋 근거가 속한 저장소(owner/name, 소문자). 커밋이 아니거나 커밋 주소가 없으면 None."""
    if item.kind != EvidenceKind.COMMIT or not item.url or not (match := COMMIT_URL.match(item.url)):
        return None
    return match[1].casefold()


def with_project(text: str, description: str | None) -> str:
    """임베딩용 글. 설명이 없으면 원래 글 그대로다."""
    description = " ".join((description or "").split())
    return f"[프로젝트: {description}]\n{text}" if description else text


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # 방식마다 크기가 다르다. 순서를 정하는 데만 쓴다


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


class Index:
    def __init__(self, embeddings: Embeddings | None = None) -> None:
        self._embeddings = embeddings
        self._versions: dict[str, str] = {}
        self._chunks: list[Chunk] = []
        self._vectors: list[list[float]] = []
        self._terms: list[Counter] = []

    @property
    def modes(self) -> tuple[Mode, ...]:
        return ("vector", "bm25", "hybrid") if self._embeddings else ("bm25",)

    def add(self, items: Iterable[Evidence], projects: Mapping[str, str] | None = None) -> list[str]:
        """새로 넣거나 버전이 바뀐 근거 ID. 같은 근거와 버전은 다시 적재하지 않는다.

        projects: 저장소(owner/name) → 설명. 커밋 청크의 임베딩용 글에만 쓴다. 이미 넣은 근거는 설명이 바뀌어도
        다시 임베딩하지 않는다.
        """
        projects = {repo.casefold(): text for repo, text in (projects or {}).items()}
        new = {}
        for item in items:
            if self._versions.get(item.evidence_id) != item.version:
                new[item.evidence_id] = item
        if not new:
            return []
        keep = [n for n, c in enumerate(self._chunks) if c.evidence_id not in new]
        pairs = [(c, projects.get(project_of(item) or "")) for item in new.values() for c in split(item)]
        chunks = [c for c, _ in pairs]
        embedded = [with_project(c.text, description) for c, description in pairs]
        vectors = self._embeddings.embed_documents(embedded) if self._embeddings and chunks else []
        self._chunks = [self._chunks[n] for n in keep] + chunks
        self._terms = [self._terms[n] for n in keep] + [Counter(terms(c.text)) for c in chunks]
        if self._embeddings:
            self._vectors = [self._vectors[n] for n in keep] + vectors
        self._versions |= {i: item.version for i, item in new.items()}
        return list(new)

    def search(self, query: str, k: int = 5, mode: Mode | None = None, vector_query: str | None = None) -> list[Hit]:
        """높은 순서로 k개. BM25는 낱말이 하나도 겹치지 않는 청크를 돌려주지 않는다.

        vector_query를 주면 벡터 검색은 그 글로, BM25는 query로 찾는다. 질문이 근거일 때(공고 찾기) 근거와 같은
        방법으로 저장소 설명을 벡터 쪽에만 붙이는 데 쓴다.
        """
        vector_query = vector_query or query
        mode = mode or self.modes[-1]
        if mode not in self.modes:
            raise ValueError(f"임베딩이 없으면 {mode} 검색을 할 수 없다.")
        if not self._chunks:
            return []
        if mode == "bm25":
            ranked = self._bm25(query)
        elif mode == "vector":
            ranked = self._vector(vector_query)
        else:
            scores: dict[int, float] = {}
            for found in (self._bm25(query), self._vector(vector_query)):
                for rank, (n, _) in enumerate(found, 1):
                    scores[n] = scores.get(n, 0) + 1 / (RRF_K + rank)
            ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
        return [Hit(self._chunks[n], score) for n, score in ranked[:k]]

    def _bm25(self, query: str) -> list[tuple[int, float]]:
        """(청크 번호, 점수) 높은 순서로."""
        asked = set(terms(query))
        if not asked:
            return []
        lengths = [sum(t.values()) for t in self._terms]
        average = sum(lengths) / len(lengths) or 1
        df = Counter(word for t in self._terms for word in asked if word in t)
        total = len(self._terms)
        scored = []
        for n, (counts, length) in enumerate(zip(self._terms, lengths)):
            score = 0.0
            for word in asked & counts.keys():
                idf = math.log(1 + (total - df[word] + 0.5) / (df[word] + 0.5))
                tf = counts[word]
                score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / average))
            if score > 0:
                scored.append((-score, n))
        return [(n, -s) for s, n in sorted(scored)]

    def _vector(self, query: str) -> list[tuple[int, float]]:
        asked = self._embeddings.embed_query(query)
        return [(n, -s) for s, n in sorted((-_cosine(asked, v), n) for n, v in enumerate(self._vectors))]


def matching_lines(chunk: Chunk, query: str) -> list[str]:
    """청크의 줄을 검색어와 겹치는 낱말이 많은 순서로. 겹치는 줄이 없으면 청크의 모든 줄을 원래 순서로.

    벡터 검색은 낱말이 달라도 찾으므로, 겹치는 줄이 없을 때도 청크를 통째로 보여 준다.
    """
    asked = set(terms(query))
    scored = [(-len(asked & set(terms(line))), n, line) for n, line in enumerate(chunk.lines)]
    matched = [line for score, _, line in sorted(scored) if score < 0]
    return matched or list(chunk.lines)
