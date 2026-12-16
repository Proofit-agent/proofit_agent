"""근거 청크 분할과 검색 색인. 임베딩은 정해진 낱말로 벡터를 만드는 가짜를 쓴다."""
import unittest

from backend.app.retrieval.chunks import split
from backend.app.retrieval.index import CachedEmbeddings, Index, matching_lines, project_of, terms, with_project
from contracts import Evidence

# 가짜 임베딩의 축. 같은 뜻의 낱말을 같은 축에 둬서 낱말이 달라도 가깝게 만든다
AXES = [("청킹", "전처리", "나누"), ("배포", "docker", "컨테이너"), ("평가", "채점")]


class FakeEmbeddings:
    def __init__(self) -> None:
        self.documents: list[str] = []

    def _vector(self, text: str) -> list[float]:
        text = text.casefold()
        return [float(sum(word in text for word in axis)) + 0.01 for axis in AXES]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.documents += texts
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


def evidence(key, excerpt, kind="commit", location="x", version="1"):
    return Evidence(evidence_id=key, version=version, kind=kind, author_id="me", title=key, excerpt=excerpt,
                    location=location)


COMMIT = evidence("chunk", "feat: 제목 기준 청킹\n- 긴 구간은 나눈다\ndef split_long(lines):\n    return lines\nimport re",
                  location="커밋 메시지, src/chunk.py:6-7, src/util.py:1")
DEPLOY = evidence("deploy", "fix: 컨테이너 시작 순서 고침\nCMD [\"gunicorn\"]", location="커밋 메시지, Dockerfile:22")
NOTE = evidence("note", "# LLM 평가\n오늘 채점 기준을 정리했다\n\n## 다음\n정답 요소를 더 모은다", kind="til", location="TIL 12/10")


class SplitTest(unittest.TestCase):
    def test_commit_is_split_into_message_and_files(self):
        chunks = split(COMMIT)
        self.assertEqual([(c.location, c.lines) for c in chunks], [
            ("커밋 메시지", ("feat: 제목 기준 청킹", "- 긴 구간은 나눈다")),
            ("src/chunk.py:6-7", ("def split_long(lines):", "    return lines")),
            ("src/util.py:1", ("import re",)),
        ])
        self.assertEqual({(c.evidence_id, c.version) for c in chunks}, {("chunk", "1")})

    def test_commit_with_mismatched_location_stays_whole(self):
        """위치의 줄 수가 원문과 맞지 않으면 엉뚱한 파일을 붙이지 않게 나누지 않는다."""
        for location in ("커밋 메시지, a.py:1-9", "x", "커밋 메시지, a.py:b"):
            chunks = split(evidence("c", "msg\ncode", location=location))
            self.assertEqual([(c.location, c.lines) for c in chunks], [(location, ("msg", "code"))])

    def test_text_is_split_into_paragraphs(self):
        chunks = split(NOTE)
        self.assertEqual([(c.location, c.lines) for c in chunks], [
            ("TIL 12/10, 문단 1", ("# LLM 평가", "오늘 채점 기준을 정리했다")),
            ("TIL 12/10, 문단 2", ("## 다음", "정답 요소를 더 모은다")),
        ])

    def test_long_paragraph_is_cut(self):
        chunks = split(evidence("long", "\n".join(f"줄 {n}" for n in range(30)), kind="til"))
        self.assertEqual([len(c.lines) for c in chunks], [12, 12, 6])

    def test_empty_evidence_has_no_chunks(self):
        self.assertEqual(split(evidence("e", "\n  \n")), [])


class TermsTest(unittest.TestCase):
    def test_korean_words_are_also_split_into_pairs(self):
        self.assertEqual(terms("청킹을"), ["청킹을", "청킹", "킹을"])
        self.assertEqual(terms("배 a"), [])

    def test_code_names_are_split(self):
        self.assertEqual(terms("split_long splitLong"), ["split", "long", "split", "long"])


class IndexTest(unittest.TestCase):
    def test_bm25_finds_overlapping_words_only(self):
        index = Index()
        index.add([COMMIT, DEPLOY, NOTE])
        self.assertEqual(index.modes, ("bm25",))
        hits = index.search("청킹을 한 경험")
        self.assertEqual([(h.chunk.evidence_id, h.chunk.location) for h in hits], [("chunk", "커밋 메시지")])
        self.assertEqual(index.search("!"), [])
        with self.assertRaises(ValueError):
            index.search("청킹", mode="vector")

    def test_vector_finds_different_words(self):
        index = Index(FakeEmbeddings())
        index.add([COMMIT, DEPLOY, NOTE])
        self.assertEqual(index.search("전처리", k=1, mode="bm25"), [])
        self.assertEqual(index.search("전처리", k=1, mode="vector")[0].chunk.evidence_id, "chunk")
        self.assertEqual(index.search("docker 운영", k=1)[0].chunk.evidence_id, "deploy")  # 기본은 벡터+BM25

    def test_hybrid_puts_chunks_found_by_both_first(self):
        index = Index(FakeEmbeddings())
        index.add([COMMIT, DEPLOY, NOTE])
        hits = index.search("LLM 채점", mode="hybrid")
        self.assertEqual((hits[0].chunk.evidence_id, hits[0].chunk.location), ("note", "TIL 12/10, 문단 1"))
        self.assertEqual(len(hits), 5)

    def test_same_version_is_not_loaded_again(self):
        embeddings = FakeEmbeddings()
        index = Index(embeddings)
        self.assertEqual(index.add([COMMIT, NOTE]), ["chunk", "note"])
        loaded = len(embeddings.documents)
        self.assertEqual(index.add([COMMIT, NOTE, COMMIT]), [])
        self.assertEqual(len(embeddings.documents), loaded)

    def test_new_version_replaces_old_chunks(self):
        index = Index()
        index.add([COMMIT, NOTE])
        changed = evidence("chunk", "feat: 표 복원", location="커밋 메시지", version="2")
        self.assertEqual(index.add([changed]), ["chunk"])
        self.assertEqual(index.search("청킹"), [])
        self.assertEqual([h.chunk.version for h in index.search("복원")], ["2"])
        self.assertEqual([h.chunk.evidence_id for h in index.search("채점")], ["note"])

    def test_cached_embeddings_send_each_text_once(self):
        fake = FakeEmbeddings()
        cached = CachedEmbeddings(fake)
        Index(cached).add([COMMIT])
        Index(cached).add([COMMIT, DEPLOY])
        self.assertEqual(len(fake.documents), len(set(fake.documents)))


class ProjectContextTest(unittest.TestCase):
    """저장소 설명은 커밋 청크의 임베딩용 글에만 들어간다(#73)."""

    URL = "https://github.com/Me/rag_project/commit/" + "a" * 40
    PROJECTS = {"me/RAG_project": "문서 근거로 답하는 RAG 챗봇 평가 배포", "other/app": "다른 저장소"}

    def items(self):
        return [COMMIT.model_copy(update={"url": self.URL}), DEPLOY, NOTE.model_copy(update={"url": self.URL})]

    def test_project_of_reads_commit_url_only(self):
        self.assertEqual(project_of(self.items()[0]), "me/rag_project")
        self.assertIsNone(project_of(DEPLOY))  # 주소 없음
        self.assertIsNone(project_of(self.items()[2]))  # 커밋이 아님

    def test_description_goes_to_embedding_text_only(self):
        plain, with_desc = FakeEmbeddings(), FakeEmbeddings()
        before, after = Index(plain), Index(with_desc)
        before.add(self.items())
        after.add(self.items(), projects=self.PROJECTS)
        prefix = "[프로젝트: 문서 근거로 답하는 RAG 챗봇 평가 배포]\n"
        self.assertEqual(with_desc.documents, [prefix + t if n < 3 else t for n, t in enumerate(plain.documents)])
        self.assertEqual(len(plain.documents), 7)  # 주소 있는 커밋 청크 3개, 주소 없는 커밋 2개, TIL 2개
        self.assertEqual([c.text for c in after._chunks], [c.text for c in before._chunks])  # 청크 원문은 그대로
        for query in ("청킹", "RAG 챗봇", "배포", "평가 채점"):
            self.assertEqual([(h.chunk, h.score) for h in after.search(query, k=10, mode="bm25")],
                             [(h.chunk, h.score) for h in before.search(query, k=10, mode="bm25")])

    def test_description_changes_vector_ranking(self):
        """설명의 낱말(컨테이너 배포)이 커밋 메시지 청크를 벡터 검색에서 끌어올린다. 설명이 없으면 지금과 같다."""
        def rank(projects):
            index = Index(FakeEmbeddings())
            index.add(self.items(), projects=projects)
            found = [(h.chunk.evidence_id, h.chunk.location) for h in index.search("컨테이너", k=10, mode="vector")]
            return found.index(("chunk", "커밋 메시지"))
        self.assertLess(rank({"me/rag_project": "도커 컨테이너 배포"}), rank(None))
        unchanged = FakeEmbeddings()
        Index(unchanged).add(self.items(), projects={"other/app": "도커"})
        self.assertNotIn("[프로젝트:", "".join(unchanged.documents))

    def test_blank_description_is_ignored(self):
        self.assertEqual(with_project("글", "  "), "글")
        self.assertEqual(with_project("글", " 두 줄\n설명 "), "[프로젝트: 두 줄 설명]\n글")

    def test_vector_query_is_used_for_vector_side_only(self):
        index = Index(FakeEmbeddings())
        index.add([COMMIT, DEPLOY, NOTE])
        self.assertEqual(index.search("청킹", mode="bm25", vector_query="docker"), index.search("청킹", mode="bm25"))
        self.assertEqual(index.search("청킹", k=1, mode="vector", vector_query="docker")[0].chunk.evidence_id, "deploy")
        self.assertEqual(index.search("청킹", mode="hybrid", vector_query="청킹"), index.search("청킹", mode="hybrid"))


class MatchingLinesTest(unittest.TestCase):
    def test_lines_with_more_words_first(self):
        chunk = split(evidence("a", "청킹 함수\n제목 기준 청킹 함수\n배포"))[0]
        self.assertEqual(matching_lines(chunk, "제목 청킹"), ["제목 기준 청킹 함수", "청킹 함수"])

    def test_all_lines_when_no_word_overlaps(self):
        chunk = split(evidence("d", "fix: 컨테이너 시작 순서 고침\nCMD [\"gunicorn\"]"))[0]
        self.assertEqual(matching_lines(chunk, "운영"), ["fix: 컨테이너 시작 순서 고침", "CMD [\"gunicorn\"]"])


class CompareScriptTest(unittest.TestCase):
    def test_compare_counts_cases_with_gold_only(self):
        """비교 실험 스크립트가 예제 정답지로 돌아가는지만 본다. 실제 임베딩은 부르지 않는다."""
        from evals.experiments.retrieval_compare import MODES, RUNS, report, run

        result = run(FakeEmbeddings)
        self.assertEqual(set(result["summary"]), set(MODES))
        self.assertGreater(result["cases"], 0)
        self.assertNotIn("TEAM-VECTOR", result["documents"])  # 팀원 커밋은 문서에 넣지 않는다
        for mode in MODES:
            self.assertEqual(len(result["details"][mode]), RUNS)
            self.assertTrue(all(len(r["top"]) <= 3 for r in result["details"][mode][0]["results"]))
        self.assertIn("hybrid", report(result))

    def test_compare_passes_projects_to_commit_embeddings_only(self):
        from evals.experiments.retrieval_compare import run

        fake = FakeEmbeddings()
        result = run(lambda: fake, {"hiju200208-png/rag_project": "RAG 프로젝트"})
        self.assertEqual(result["projects"], {"hiju200208-png/rag_project": "RAG 프로젝트"})
        self.assertTrue(any(t.startswith("[프로젝트: RAG 프로젝트]") for t in fake.documents))


if __name__ == "__main__":
    unittest.main()
