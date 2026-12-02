"""通过现有 HTTP 接口评测检索；只创建和清理本次生成的知识库。"""

import argparse
import asyncio
import hashlib
import json
import math
import os
import statistics
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, model_validator

DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "evaluations/retrieval/dataset.json"
ROOT = "/api/v1/knowledge-bases"


class EvaluationDocument(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=100000)


class Evidence(BaseModel):
    document: str
    text: str = Field(min_length=1)


class EvaluationCase(BaseModel):
    id: str
    category: Literal[
        "chinese",
        "exact_keyword",
        "multi_evidence",
        "followup_raw",
        "followup_resolved",
        "unanswerable",
        "empty_scope",
    ]
    query: str = Field(min_length=1, max_length=20000)
    history: list[str] = Field(default_factory=list)
    expected: list[str] = Field(default_factory=list)


class Dataset(BaseModel):
    version: str
    documents: list[EvaluationDocument] = Field(min_length=1)
    evidence: dict[str, Evidence]
    cases: list[EvaluationCase] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_references(self) -> "Dataset":
        docs = {doc.id: doc for doc in self.documents}
        if len(docs) != len(self.documents) or len({c.id for c in self.cases}) != len(self.cases):
            raise ValueError("文档和问题 ID 必须唯一。")
        for evidence in self.evidence.values():
            if (
                evidence.document not in docs
                or evidence.text not in docs[evidence.document].content
            ):
                raise ValueError("预期证据必须逐字存在于对应固定文档中。")
        for case in self.cases:
            if len(set(case.expected)) != len(case.expected) or any(
                key not in self.evidence for key in case.expected
            ):
                raise ValueError("问题证据引用无效或重复。")
            negative = case.category in {"unanswerable", "empty_scope"}
            if negative == bool(case.expected):
                raise ValueError("正例必须有预期证据；负例不能有预期证据。")
            if case.category.startswith("followup_") and not case.history:
                raise ValueError("指代问题必须记录上下文。")
        return self


class EvaluationError(RuntimeError):
    pass


async def request(client: httpx.AsyncClient, method: str, path: str, **kwargs) -> dict:
    response = await client.request(method, path, **kwargs)
    if response.is_error:
        # 不打印服务端正文、Authorization 或包含凭据的 URL。
        raise EvaluationError(f"{method} {path}: HTTP {response.status_code}")
    return response.json() if response.content else {}


def score_hits(
    case: EvaluationCase, hits: list[dict], documents: dict[str, str], dataset: Dataset, k: int
) -> tuple[float | None, float | None]:
    if not case.expected:
        return None, None
    found = set()
    reciprocal_rank = 0.0
    for rank, hit in enumerate(hits[:k], 1):
        for key in case.expected:
            evidence = dataset.evidence[key]
            if (
                documents.get(hit["document_id"]) == evidence.document
                and evidence.text in hit["content"]
            ):
                found.add(key)
                if not reciprocal_rank:
                    reciprocal_rank = 1 / rank
    return len(found) / len(case.expected), reciprocal_rank


def summarize(rows: list[dict], ks: tuple[int, ...]) -> dict:
    positive = [row for row in rows if row["metrics"][str(ks[0])]["recall"] is not None]
    negative = [row for row in rows if row["metrics"][str(ks[0])]["recall"] is None]
    latencies = sorted(row["latency_ms"] for row in rows)
    return {
        "queries": len({row["case_id"] for row in rows}),
        "measurements": len(rows),
        "ranking_queries": len({row["case_id"] for row in positive}),
        "recall_at_k": {
            str(k): statistics.mean(row["metrics"][str(k)]["recall"] for row in positive)
            if positive
            else None
            for k in ks
        },
        "mrr_at_k": {
            str(k): statistics.mean(row["metrics"][str(k)]["reciprocal_rank"] for row in positive)
            if positive
            else None
            for k in ks
        },
        "negative_queries": len({row["case_id"] for row in negative}),
        "negative_nonempty_rate": statistics.mean(bool(row["hits"]) for row in negative)
        if negative
        else None,
        "latency_ms": {
            "median": statistics.median(latencies) if latencies else None,
            "p95_nearest_rank": latencies[math.ceil(0.95 * len(latencies)) - 1]
            if latencies
            else None,
        },
    }


async def evaluate(
    client: httpx.AsyncClient,
    dataset: Dataset,
    *,
    embedding_label: str,
    evidence_kind: Literal["real_embedding", "deterministic_smoke"],
    ks: tuple[int, ...] = (1, 3, 5),
    repeats: int = 3,
    warmups: int = 1,
    retrieval_label: str = "vector-flat-cosine-v1",
) -> dict:
    if not ks or min(ks) < 1 or max(ks) > 20 or repeats < 1 or warmups < 0:
        raise ValueError("K 须为 1–20；repeats 至少为 1，warmups 不能为负。")
    ks = tuple(sorted(set(ks)))
    report = {
        "schema_version": 1,
        "started_at": datetime.now(UTC).isoformat(),
        "dataset_version": dataset.version,
        "dataset_sha256": hashlib.sha256(
            json.dumps(dataset.model_dump(), ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
        "evidence_kind": evidence_kind,
        "embedding_label_declared_by_runner": embedding_label,
        "retrieval_label_declared_by_runner": retrieval_label,
        "k": ks,
        "repeats": repeats,
        "warmups_per_query": warmups,
        "latency_scope": "client search request at max(K), including query embedding and PG fill; "
        "transport-dependent",
        "samples": [],
    }
    bases = []
    cleanup_errors = []
    try:
        base = await request(client, "POST", ROOT, json={"name": f"检索评测 {dataset.version}"})
        corpus_id = str(UUID(base["knowledge_base_id"]))
        bases.append(corpus_id)
        empty_id = corpus_id
        if any(case.category == "empty_scope" for case in dataset.cases):
            empty = await request(client, "POST", ROOT, json={"name": "检索评测 空范围"})
            empty_id = str(UUID(empty["knowledge_base_id"]))
            bases.append(empty_id)
        documents = {}
        for doc in dataset.documents:
            imported = await request(
                client,
                "POST",
                f"{ROOT}/{corpus_id}/documents",
                json={
                    "title": doc.title,
                    "content": doc.content,
                    "source": f"eval:{dataset.version}/{doc.id}",
                },
            )
            if imported["status"] != "ready":
                raise EvaluationError(f"评测文档未 ready：{doc.id}")
            documents[imported["document_id"]] = doc.id
        for case in dataset.cases:
            kb_id = empty_id if case.category == "empty_scope" else corpus_id
            for iteration in range(warmups + repeats):
                started = perf_counter()
                result = await request(
                    client,
                    "POST",
                    f"{ROOT}/{kb_id}/search",
                    json={
                        "query": case.query,
                        "top_k": max(ks),
                    },
                )
                latency = (perf_counter() - started) * 1000
                hits = result["results"]
                if any(hit["document_id"] not in documents for hit in hits) or (
                    case.category == "empty_scope" and hits
                ):
                    raise EvaluationError("检索返回了本次语料范围外的片段。")
                if iteration < warmups:
                    continue
                metrics = {}
                for k in ks:
                    recall, rr = score_hits(case, hits, documents, dataset, k)
                    metrics[str(k)] = {"recall": recall, "reciprocal_rank": rr}
                report["samples"].append(
                    {
                        "case_id": case.id,
                        "category": case.category,
                        "query": case.query,
                        "history": case.history,
                        "expected": case.expected,
                        "repeat": iteration - warmups + 1,
                        "latency_ms": latency,
                        "metrics": metrics,
                        "hits": [
                            {
                                "document": documents[hit["document_id"]],
                                "score": hit["score"],
                                "matched_evidence": [
                                    key
                                    for key, ev in dataset.evidence.items()
                                    if documents[hit["document_id"]] == ev.document
                                    and ev.text in hit["content"]
                                ],
                            }
                            for hit in hits
                        ],
                    }
                )
    finally:
        # 导入/检索失败也清理本次创建的库；不扫描或删除已有资源。
        for kb_id in bases:
            try:
                await request(client, "DELETE", f"{ROOT}/{kb_id}")
            except (httpx.HTTPError, EvaluationError) as error:
                cleanup_errors.append(f"{kb_id}: {type(error).__name__}")
        if cleanup_errors:
            raise EvaluationError(
                "评测库清理未完成，请按 ID 显式重试 DELETE：" + "; ".join(cleanup_errors)
            )
    rows = report["samples"]
    # 人工补全上下文是独立诊断，不能抬高原始查询基线。
    report["summary"] = summarize([r for r in rows if r["category"] != "followup_resolved"], ks)
    report["by_category"] = {
        category: summarize([r for r in rows if r["category"] == category], ks)
        for category in sorted({r["category"] for r in rows})
    }
    report["cleanup"] = "all_created_bases_logically_deleted_and_vectors_removed"
    return report


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--describe", action="store_true", help="只检查固定样例，不联网")
    parser.add_argument("--base-url", help="已启动的独立评测服务地址")
    parser.add_argument("--embedding-label", help="模型/版本/维度/端点别名；调用者声明，非自动探测")
    parser.add_argument("--evidence-kind", choices=["real_embedding", "deterministic_smoke"])
    parser.add_argument("--retrieval-label", default="vector-flat-cosine-v1")
    parser.add_argument("--k", type=int, nargs="+", default=[1, 3, 5])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--output", type=Path, default=Path("data/evaluations/retrieval.json"))
    args = parser.parse_args()
    if min(args.k) < 1 or max(args.k) > 20 or args.repeats < 1 or args.warmups < 0:
        parser.error("K 须为 1–20；repeats 至少为 1，warmups 不能为负。")
    dataset = Dataset.model_validate_json(args.dataset.read_text(encoding="utf-8"))
    if args.describe:
        print(
            json.dumps(
                {
                    "version": dataset.version,
                    "documents": len(dataset.documents),
                    "evidence": len(dataset.evidence),
                    "queries": len(dataset.cases),
                    "categories": sorted({case.category for case in dataset.cases}),
                    "embedding_requests_expected": len(dataset.documents)
                    + len(dataset.cases) * (args.warmups + args.repeats),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if not all(
        (args.base_url, args.embedding_label, args.evidence_kind, os.getenv("MYAGENT_TOKEN"))
    ):
        parser.error("执行须提供 --base-url、--embedding-label、--evidence-kind 和 MYAGENT_TOKEN。")
    try:
        async with httpx.AsyncClient(
            base_url=args.base_url,
            headers={"Authorization": f"Bearer {os.environ['MYAGENT_TOKEN']}"},
            timeout=130,
        ) as client:
            report = await evaluate(
                client,
                dataset,
                embedding_label=args.embedding_label,
                evidence_kind=args.evidence_kind,
                ks=tuple(args.k),
                repeats=args.repeats,
                warmups=args.warmups,
                retrieval_label=args.retrieval_label,
            )
    except (httpx.HTTPError, EvaluationError) as error:
        message = str(error) if isinstance(error, EvaluationError) else type(error).__name__
        raise SystemExit(f"评测失败（未生成成功报告）：{message}") from None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"报告：{args.output}")


if __name__ == "__main__":
    asyncio.run(main())
