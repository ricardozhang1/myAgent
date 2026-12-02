"""评测口径与 HTTP 生命周期；确定性存储验收不证明真实语义质量。"""

import hashlib
import json
from uuid import UUID, uuid4

import httpx
import pytest
from auth_helpers import authorize_test_app
from fastapi import FastAPI
from langchain_core.embeddings import Embeddings
from pydantic import ValidationError
from test_knowledge_storage import knowledge

from app.core.dependencies import get_knowledge_service
from app.routers.knowledge_router import router
from scripts.evaluate_retrieval import (
    DEFAULT_DATASET,
    Dataset,
    EvaluationError,
    evaluate,
    score_hits,
)


def load_dataset():
    return Dataset.model_validate_json(DEFAULT_DATASET.read_text(encoding="utf-8"))


def test_evidence_recall_mrr_and_dataset_integrity():
    dataset = load_dataset()
    case = next(c for c in dataset.cases if c.id == "multi-access")
    hits = [
        {"document_id": "wrong", "content": dataset.evidence["production-url"].text},
        {"document_id": "a", "content": dataset.evidence["production-url"].text},
        {"document_id": "a", "content": dataset.evidence["production-url"].text},
        {"document_id": "b", "content": "相同文档但没有预期证据的无关片段"},
        {"document_id": "b", "content": dataset.evidence["auth-header"].text},
    ]
    docs = {"a": "api-access", "b": "api-security", "wrong": "refund"}
    assert score_hits(case, hits, docs, dataset, 1) == (0, 0)
    assert score_hits(case, hits, docs, dataset, 3) == (0.5, 0.5)
    assert score_hits(case, hits, docs, dataset, 5) == (1, 0.5)
    assert score_hits(case, [], docs, dataset, 5) == (0, 0)
    negative = next(c for c in dataset.cases if c.category == "unanswerable")
    assert score_hits(negative, hits, docs, dataset, 5) == (None, None)
    for change in ("missing_evidence", "wrong_text", "duplicate_id", "no_positive_evidence"):
        data = dataset.model_dump()
        if change == "missing_evidence":
            data["cases"][0]["expected"] = ["missing"]
        elif change == "wrong_text":
            data["evidence"]["production-url"]["text"] = "not in document"
        elif change == "duplicate_id":
            data["documents"][1]["id"] = data["documents"][0]["id"]
        else:
            data["cases"][0]["expected"] = []
        with pytest.raises(ValidationError):
            Dataset.model_validate(data)


class EvaluationHTTP:
    """固定文档顺序的传输替身，只验证评测器，不按问题答案伪造检索效果。"""

    def __init__(self, failure=None):
        self.failure = failure
        self.bases = {}
        self.deleted = []
        self.searches = 0

    def __call__(self, request):
        assert request.headers["Authorization"] == "Bearer evaluator-test"
        path = request.url.path
        if request.method == "POST" and path.endswith("knowledge-bases"):
            id = str(uuid4())
            self.bases[id] = []
            return httpx.Response(201, json={"knowledge_base_id": id})
        id = path.split("/")[4]
        if request.method == "DELETE":
            self.deleted.append(id)
            return httpx.Response(503 if self.failure == "cleanup" else 204)
        body = json.loads(request.content)
        if path.endswith("documents"):
            if self.failure == "import":
                return httpx.Response(502, json={"detail": "secret server content"})
            self.bases[id].append(
                {
                    "document_id": str(uuid4()),
                    "content": body["content"],
                    "score": 0.4,
                }
            )
            return httpx.Response(
                201,
                json={
                    "document_id": self.bases[id][-1]["document_id"],
                    "status": "ready",
                },
            )
        assert path.endswith("search") and body["top_k"] == 5
        self.searches += 1
        if self.failure == "search":
            return httpx.Response(503, json={"detail": "secret server content"})
        if self.failure == "scope":
            return httpx.Response(200, json={"results": [{"document_id": str(uuid4())}]})
        return httpx.Response(200, json={"results": self.bases[id][:5]})


async def test_http_evaluation_report_and_cleanup():
    server = EvaluationHTTP()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(server),
        base_url="http://eval",
        headers={"Authorization": "Bearer evaluator-test"},
    ) as client:
        report = await evaluate(
            client,
            load_dataset(),
            embedding_label="transport-fixture-not-a-model",
            evidence_kind="deterministic_smoke",
            repeats=2,
            warmups=1,
        )
    assert len(report["dataset_sha256"]) == 64
    assert server.searches == 23 * 3
    assert len(server.deleted) == 2 and set(server.deleted) == set(server.bases)
    assert report["summary"]["queries"] == 20
    assert report["summary"]["ranking_queries"] == 16
    assert report["summary"]["measurements"] == 40
    assert report["by_category"]["unanswerable"]["negative_nonempty_rate"] == 1
    assert report["by_category"]["empty_scope"]["negative_nonempty_rate"] == 0
    assert report["by_category"]["unanswerable"]["mrr_at_k"]["5"] is None
    refund = next(row for row in report["samples"] if row["case_id"] == "zh-refund")
    assert refund["metrics"]["3"] == {"recall": 0, "reciprocal_rank": 0}
    assert refund["metrics"]["5"] == {"recall": 1, "reciprocal_rank": 0.25}
    assert all(row["latency_ms"] > 0 for row in report["samples"])
    assert "evaluator-test" not in json.dumps(report)


@pytest.mark.parametrize("failure", ["import", "search", "scope", "cleanup"])
async def test_failed_evaluation_cleans_created_bases_without_success(failure):
    server = EvaluationHTTP(failure)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(server),
        base_url="http://eval",
        headers={"Authorization": "Bearer evaluator-test"},
    ) as client:
        with pytest.raises(EvaluationError) as error:
            await evaluate(
                client,
                load_dataset(),
                embedding_label="transport-fixture-not-a-model",
                evidence_kind="deterministic_smoke",
                repeats=1,
                warmups=0,
            )
    assert "secret server content" not in str(error.value)
    assert set(server.deleted) == set(server.bases)
    if failure == "cleanup":
        assert all(id in str(error.value) for id in server.bases)


class BigramHashEmbeddings(Embeddings):
    """仅用于验收链路的固定字符二元组特征；不是真实 embedding 基线。"""

    def embed_documents(self, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * 64
            for i in range(len(text) - 1):
                digest = hashlib.sha256(text[i : i + 2].encode()).digest()
                vector[digest[0] % 64] += 1.0 if digest[1] % 2 else -1.0
            vectors.append(vector)
        return vectors

    def embed_query(self, text):
        return self.embed_documents([text])[0]

    async def aembed_documents(self, texts):
        return self.embed_documents(texts)

    async def aembed_query(self, text):
        return self.embed_query(text)


@pytest.mark.integration
async def test_evaluation_real_storage_with_deterministic_embeddings(tmp_path):
    async with knowledge() as (service, pool, _, ids):
        service.embeddings = BigramHashEmbeddings()
        service.dimension = 64
        service.identity = {"provider": "test", "model": "char-bigram-hash64-v1"}
        app = FastAPI()
        app.include_router(router)
        authorize_test_app(app)
        app.dependency_overrides[get_knowledge_service] = lambda: service
        created = []

        async def remember_created(response):
            if (
                response.request.url.path == "/api/v1/knowledge-bases"
                and response.status_code == 201
            ):
                await response.aread()
                id = UUID(response.json()["knowledge_base_id"])
                created.append(id)
                ids.append(id)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            event_hooks={"response": [remember_created]},
        ) as client:
            report = await evaluate(
                client,
                load_dataset(),
                embedding_label="char-bigram-hash64-v1; dimension=64",
                evidence_kind="deterministic_smoke",
                repeats=2,
                warmups=1,
            )
        assert len(report["samples"]) == 46
        assert report["by_category"]["empty_scope"]["negative_nonempty_rate"] == 0
        assert report["by_category"]["unanswerable"]["negative_nonempty_rate"] == 1
        for kb_id in created:
            async with pool.connection() as conn:
                kb = await service.repo.base(conn, kb_id)
                assert kb.status == "deleted"
            assert not await service.vectors.client.has_collection(
                collection_name=kb.index_config["collection"]
            )
        (tmp_path / "deterministic-storage-smoke.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
