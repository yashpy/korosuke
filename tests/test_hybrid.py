import numpy as np

from korosuke.embeddings import HashingEmbedder
from korosuke.hybrid import BM25, HybridIndex, tokenize


def test_tokenize_stems_and_drops_stopwords():
    assert tokenize("Please reply to the emails") == ["reply", "email"]


def test_bm25_prefers_matching_doc():
    bm = BM25([tokenize("open safari"), tokenize("reply to email")])
    s = bm.scores(tokenize("reply email"))
    assert s[1] > s[0] == 0


def test_lexical_alone_ranks_when_semantic_is_blind():
    class Blind:
        name, similarity_floor = "blind", 0.0
        def embed_documents(self, t): return np.zeros((len(t), 4))
        def embed_query(self, t): return np.zeros(4)
    idx = HybridIndex([("a", "open safari"), ("b", "reply to email")], Blind())
    assert idx.search("please reply to that email")[0].label == "b"


def test_one_result_per_label_sorted():
    idx = HybridIndex([("a", "open safari"), ("a", "launch safari"), ("b", "reply email")], HashingEmbedder())
    res = idx.search("open safari", top_k=5)
    assert [m.label for m in res] == ["a", "b"]
    assert res[0].score >= res[1].score
    assert 0 <= res[1].score <= 1
