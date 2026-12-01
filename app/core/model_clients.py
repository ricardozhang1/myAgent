"""按服务端配置构建 OpenAI 兼容客户端；构建时不请求模型。"""

from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from app.core.config import Settings


def create_chat_model(settings: Settings) -> ChatOpenAI:
    if not all((settings.llm_base_url, settings.llm_api_key, settings.llm_model)):
        raise ValueError("请配置 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL。")
    return ChatOpenAI(
        base_url=str(settings.llm_base_url),
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        max_retries=0,
        timeout=120,
    )


def create_embeddings(settings: Settings) -> OpenAIEmbeddings:
    if not all(
        (
            settings.embedding_base_url,
            settings.embedding_api_key,
            settings.embedding_model,
            settings.embedding_dimension,
        )
    ):
        raise ValueError(
            "请配置 EMBEDDING_BASE_URL、EMBEDDING_API_KEY、EMBEDDING_MODEL、EMBEDDING_DIMENSION。"
        )
    return OpenAIEmbeddings(
        base_url=str(settings.embedding_base_url),
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        # 兼容服务按原文本接收输入，不使用 OpenAI 专属 tokenizer 拆分。
        check_embedding_ctx_length=False,
        max_retries=0,
        request_timeout=120,
    )
