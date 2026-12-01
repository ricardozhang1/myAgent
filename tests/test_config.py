import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.model_clients import create_chat_model, create_embeddings


def test_independent_openai_compatible_model_configuration(monkeypatch, tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("LLM_MODEL=file-model\n")
    monkeypatch.setenv("LLM_MODEL", "environment-model")
    settings = Settings(
        _env_file=dotenv,
        llm_base_url="http://localhost:18000/v1",
        llm_api_key="test-chat-key",
        embedding_base_url="http://localhost:18001/v1",
        embedding_api_key="test-embedding-key",
        embedding_model="my-embedding",
        embedding_dimension=768,
    )
    chat = create_chat_model(settings)
    embeddings = create_embeddings(settings)
    assert chat.model_name == "environment-model"
    assert str(chat.openai_api_base) == "http://localhost:18000/v1"
    assert embeddings.model == "my-embedding"
    assert embeddings.openai_api_base == "http://localhost:18001/v1"
    assert settings.embedding_dimension == 768
    assert embeddings.check_embedding_ctx_length is False
    assert chat.max_retries == embeddings.max_retries == 0
    assert "test-chat-key" not in repr(settings)
    assert "test-embedding-key" not in repr(settings)


def test_models_require_explicit_configuration():
    settings = Settings(_env_file=None)
    for factory in (create_chat_model, create_embeddings):
        with pytest.raises(ValueError):
            factory(settings)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, embedding_dimension=0)


async def test_openai_compatible_async_stream_and_embedding(monkeypatch):
    import json
    from functools import partial

    import httpx
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings

    from app.core import model_clients

    settings = Settings(
        _env_file=None,
        llm_base_url="http://chat.test/v1",
        llm_api_key="test-key",
        llm_model="configured-chat",
        embedding_base_url="http://embedding.test/v1",
        embedding_api_key="test-key",
        embedding_model="configured-embedding",
        embedding_dimension=2,
    )
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append((str(request.url), body))
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "data": [{"index": 0, "embedding": [0.5, 0.5], "object": "embedding"}],
                    "model": "configured-embedding",
                    "object": "list",
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                },
            )
        chunk = {
            "id": "test-message",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "configured-chat",
            "choices": [{"index": 0, "delta": {"content": "你好"}, "finish_reason": None}],
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(
            model_clients, "ChatOpenAI", partial(ChatOpenAI, http_async_client=client)
        )
        monkeypatch.setattr(
            model_clients, "OpenAIEmbeddings", partial(OpenAIEmbeddings, http_async_client=client)
        )
        chat = create_chat_model(settings)
        embeddings = create_embeddings(settings)
        chunks = [chunk async for chunk in chat.astream("hello")]
        assert "".join(chunk.content for chunk in chunks) == "你好"
        assert await embeddings.aembed_documents(["hello"]) == [[0.5, 0.5]]
    assert requests[0][0] == "http://chat.test/v1/chat/completions"
    assert requests[0][1]["model"] == "configured-chat"
    assert requests[0][1]["stream"] is True
    assert requests[1][0] == "http://embedding.test/v1/embeddings"
    assert requests[1][1]["model"] == "configured-embedding"
    assert requests[1][1]["input"] == ["hello"]
