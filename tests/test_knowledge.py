"""无需外部存储的知识 HTTP 契约。"""

from uuid import uuid4

import httpx
from auth_helpers import authorize_test_app

from app.core.config import Settings
from app.main import create_app


async def test_knowledge_validation_and_bounded_stream():
    app = create_app(Settings(_env_file=None))
    authorize_test_app(app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            assert (await c.post("/api/v1/knowledge-bases", json={"name": "kb"})).status_code == 503
            assert (await c.post("/api/v1/knowledge-bases", json={"name": "  "})).status_code == 422
            assert (
                await c.post("/api/v1/knowledge-bases", json={"name": "kb", "collection": "evil"})
            ).status_code == 422
            url = f"/api/v1/knowledge-bases/{uuid4()}/documents"
            assert (await c.post(url, json={"title": "t", "content": "  "})).status_code == 422
            assert (
                await c.post(url, json={"title": "t", "content": "x" * 100001})
            ).status_code == 422

            async def body():
                yield b'{"title":"t","content":"'
                for _ in range(18):
                    yield b"x" * 65536
                yield b'"}'

            response = await c.post(
                url, content=body(), headers={"content-type": "application/json"}
            )
            assert response.status_code == 413, response.text
            schema = (await c.get("/openapi.json")).json()
            assert "/api/v1/knowledge-bases/{kb_id}/search" in schema["paths"]
