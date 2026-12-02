"""M8：真实格式解析与 HTTP 契约；显式配置后验收 PG/Milvus/RAG 链路。"""

import asyncio
import threading
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from auth_helpers import TEST_OWNER
from docx import Document as WordDocument
from fastapi import FastAPI
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from test_knowledge_storage import knowledge
from test_rag import rag_service
from test_sessions import MemoryRepo, make_app

from app.core.dependencies import get_auth_service, get_knowledge_service
from app.models.knowledge import Document, KnowledgeBase
from app.routers.knowledge_router import router
from app.services.auth_service import AuthService
from app.services.knowledge_service import CHUNKING, KnowledgeService

HEADERS = {"Authorization": "Bearer upload-test"}


def pdf_bytes(text="Service setup uses HTTP and port 8000.", *, encrypted=False, pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        )
                    }
                )
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td <{text.encode().hex()}> Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("test-password")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def docx_bytes(text="服务接入通过 HTTP，端口为 8000。", *, table=True):
    doc = WordDocument()
    doc.add_paragraph(text)
    if table:
        row = doc.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text = "服务配置"
        row.cells[1].text = "先执行数据库迁移。"
        doc.add_paragraph("最后启动服务。")
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def oversized_docx():
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"x" * (20 * 1024 * 1024 + 1))
    return buffer.getvalue()


class UploadRepo:
    def __init__(self):
        self.kb = KnowledgeBase(uuid4(), "上传", {}, 2, CHUNKING, {}, owner_id=TEST_OWNER)

    async def base(self, conn, id):
        return self.kb if id == self.kb.id else None


class UploadKnowledge(KnowledgeService):
    """仅替换已有入库方法；真实解析、所有者检查与在途控制保持运行。"""

    def __init__(self):
        super().__init__(MemoryRepo().connection, UploadRepo(), object(), object(), {}, 2)
        self.documents = []

    async def import_document(self, kb_id, title, content, source, *, owner_id, expires_at=None):
        self.documents.append(Document(uuid4(), kb_id, title, source, content, "ready"))
        return self.documents[-1]


def upload_app(service):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_knowledge_service] = lambda: service
    app.dependency_overrides[get_auth_service] = lambda: AuthService(
        {sha256(b"upload-test").hexdigest(): TEST_OWNER}
    )
    return app


@pytest.mark.parametrize("extension", ["pdf", "docx"])
async def test_upload_parsing_metadata_and_auth(extension):
    service = UploadKnowledge()
    app = upload_app(service)
    url = f"/api/v1/knowledge-bases/{service.repo.kb.id}/documents/upload"
    data = pdf_bytes() if extension == "pdf" else docx_bytes()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        file = {"file": (f"../手册.{extension.upper()}", data, "application/octet-stream")}
        for headers in ({}, {"Authorization": "Bearer bad-token"}):
            assert (
                await c.post(url, files=file, data={"title": "手册"}, headers=headers)
            ).status_code == 401
        r = await c.post(url, files=file, data={"title": " 手册 "}, headers=HEADERS)
        assert r.status_code == 201, r.text
        assert r.json()["source"] == f"手册.{extension.upper()}"
        assert r.json()["title"] == "手册" and r.json()["status"] == "ready"
        text = service.documents[0].content
        if extension == "pdf":
            assert "PDF 第 1 页" in text and "port 8000" in text
        else:
            assert text.index("服务接入") < text.index("服务配置") < text.index("最后启动")
            assert "先执行数据库迁移。" in text
        r = await c.post(
            url, files=file, data={"title": "手册", "source": "自定义来源"}, headers=HEADERS
        )
        assert r.json()["source"] == "自定义来源"
        before = len(service.documents)
        service.repo.kb = replace(service.repo.kb, owner_id=uuid4())
        r = await c.post(
            url, files={"file": ("bad.pdf", b"broken")}, data={"title": "手册"}, headers=HEADERS
        )
        assert r.status_code == 404 and len(service.documents) == before
        schema = (await c.get("/openapi.json")).json()["paths"][
            "/api/v1/knowledge-bases/{kb_id}/documents/upload"
        ]["post"]
        assert "multipart/form-data" in schema["requestBody"]["content"]
        assert schema["security"] == [{"BearerAuth": []}]


@pytest.mark.parametrize(
    "filename,data,status,code",
    [
        ("a.pdf", b"", 422, "empty_file"),
        ("a.pdf", b"broken", 422, "invalid_file"),
        ("a.docx", b"broken", 422, "invalid_file"),
        ("a.doc", b"old word", 415, "unsupported_file_type"),
        ("pdf", b"broken", 415, "unsupported_file_type"),
        ("a.pdf", pdf_bytes(encrypted=True), 422, "encrypted_file"),
        ("a.pdf", pdf_bytes(""), 422, "empty_document"),
        ("a.docx", docx_bytes("", table=False), 422, "empty_document"),
        ("a.pdf", pdf_bytes("a" * 100001), 413, "document_too_large"),
        ("a.docx", docx_bytes("文" * 100001, table=False), 413, "document_too_large"),
        ("a.docx", oversized_docx(), 413, "document_too_large"),
        ("a.pdf", pdf_bytes(pages=201), 413, "document_too_large"),
        ("a.pdf", b"x" * (10 * 1024 * 1024 + 1), 413, "payload_too_large"),
    ],
)
async def test_upload_failure_creates_no_document(filename, data, status, code):
    service = UploadKnowledge()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=upload_app(service)), base_url="http://test"
    ) as c:
        r = await c.post(
            f"/api/v1/knowledge-bases/{service.repo.kb.id}/documents/upload",
            files={"file": (filename, data)},
            data={"title": "手册"},
            headers=HEADERS,
        )
        assert r.status_code == status, r.text
        assert r.json()["detail"]["code"] == code
        assert not service.documents


async def test_upload_validation_and_stream_limit():
    service = UploadKnowledge()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=upload_app(service)), base_url="http://test"
    ) as c:
        url = f"/api/v1/knowledge-bases/{service.repo.kb.id}/documents/upload"
        for fields in (
            {},
            {"title": " "},
            {"title": "a", "source": "x" * 201},
            {"title": "a", "owner_id": str(TEST_OWNER)},
        ):
            assert (
                await c.post(
                    url, files={"file": ("a.pdf", pdf_bytes())}, data=fields, headers=HEADERS
                )
            ).status_code == 422
        assert (await c.post(url, data={"title": "a"}, headers=HEADERS)).status_code == 422

        async def body():
            yield (
                b'--boundary\r\nContent-Disposition: form-data; name="file"; '
                b'filename="a.pdf"\r\n\r\n'
            )
            for _ in range(177):
                yield b"x" * 65536
            yield b"\r\n--boundary--\r\n"

        r = await c.post(
            url,
            content=body(),
            headers={**HEADERS, "Content-Type": "multipart/form-data; boundary=boundary"},
        )
        assert r.status_code == 413, r.text
        assert not service.documents


async def test_upload_parser_thread_timeout_and_delete_conflict(monkeypatch):
    service = UploadKnowledge()
    started, release = threading.Event(), threading.Event()

    def blocking_parser(*args):
        started.set()
        release.wait(5)
        return "late parsed text"

    monkeypatch.setattr("app.services.knowledge_service.extract_text", blocking_parser)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=upload_app(service)), base_url="http://test"
    ) as c:
        root = f"/api/v1/knowledge-bases/{service.repo.kb.id}"
        task = asyncio.create_task(
            c.post(
                root + "/documents/upload",
                files={"file": ("a.pdf", b"pdf")},
                data={"title": "a"},
                headers=HEADERS,
            )
        )
        try:
            assert await asyncio.to_thread(started.wait, 2)
            assert (await c.delete(root, headers=HEADERS)).status_code == 409
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            service.timeout = 0.02
            r = await c.post(
                root + "/documents/upload",
                files={"file": ("a.pdf", b"pdf")},
                data={"title": "a"},
                headers=HEADERS,
            )
            assert r.status_code == 504, r.text
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        assert not service.documents
        assert not service.base_users


@pytest.mark.integration
@pytest.mark.parametrize("extension", ["pdf", "docx"])
async def test_upload_real_storage_search_and_citation(extension):
    async with knowledge() as (service, pool, _, ids):
        kb = await service.create("上传验收", owner_id=TEST_OWNER)
        ids.append(kb)
        sessions = rag_service(service)
        app = make_app(sessions)
        app.include_router(router)
        app.dependency_overrides[get_knowledge_service] = lambda: service
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            root = f"/api/v1/knowledge-bases/{kb}"
            r = await c.post(
                root + "/documents/upload",
                files={
                    "file": (
                        f"manual.{extension}",
                        pdf_bytes() if extension == "pdf" else docx_bytes(),
                    )
                },
                data={"title": "接入手册"},
            )
            assert r.status_code == 201, r.text
            doc = r.json()["document_id"]
            assert r.json()["status"] == "ready"
            rows = (await c.post(root + "/search", json={"query": "服务"})).json()["results"]
            assert rows and rows[0]["document_id"] == doc
            assert rows[0]["source"] == f"manual.{extension}"
            id = (await c.post("/api/v1/sessions", json={"knowledge_base_ids": [str(kb)]})).json()[
                "session_id"
            ]
            answer = await c.post(f"/api/v1/sessions/{id}/messages", json={"message": "search"})
            assert answer.status_code == 200, answer.text
            assert answer.json()["citations"][0]["document_id"] == doc
            assert answer.json()["citations"][0]["source"] == f"manual.{extension}"
            async with pool.connection() as conn:
                saved = await service.repo.document(conn, kb, UUID(doc))
                assert "8000" in saved.content


@pytest.mark.integration
async def test_upload_index_timeout_and_explicit_retry():
    async with knowledge() as (service, pool, model, ids):
        kb = await service.create("超时上传", owner_id=TEST_OWNER)
        ids.append(kb)
        model.gate = asyncio.Event()
        service.timeout = 0.5
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=upload_app(service)), base_url="http://test"
        ) as c:
            root = f"/api/v1/knowledge-bases/{kb}"
            r = await c.post(
                root + "/documents/upload",
                files={"file": ("manual.pdf", pdf_bytes())},
                data={"title": "超时文档"},
                headers=HEADERS,
            )
            assert r.status_code == 504, r.text
            doc = r.json()["detail"]["document_id"]
            assert (await c.get(root + f"/documents/{doc}", headers=HEADERS)).json()[
                "status"
            ] == "failed"
            async with pool.connection() as conn:
                chunks = await service.repo.chunks(conn, UUID(doc))
            model.gate.set()
            service.timeout = 120
            r = await c.post(root + f"/documents/{doc}/index", headers=HEADERS)
            assert r.status_code == 200 and r.json()["status"] == "ready", r.text
            async with pool.connection() as conn:
                assert await service.repo.chunks(conn, UUID(doc)) == chunks
