"""Plugin-local query/document formatting without changing the host provider."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_query_input = ContextVar("anamnesis_embedding_query_input", default=False)


@contextmanager
def query_embedding_input():
    """Support older vector stores whose retrieve() calls get_embedding()."""
    token = _query_input.set(True)
    try:
        yield
    finally:
        _query_input.reset(token)


class PrefixEmbeddingProvider:
    """Delegate the provider API; prefixes only reach embedding requests."""

    def __init__(self, provider: Any, query_prefix: str, document_prefix: str):
        self.wrapped_provider = provider
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix

    def __getattr__(self, name: str) -> Any:
        return getattr(self.wrapped_provider, name)

    async def get_embedding(self, text: str, *args, **kwargs):
        prefix = self.query_prefix if _query_input.get() else self.document_prefix
        return await self.wrapped_provider.get_embedding(prefix + text, *args, **kwargs)

    async def get_query_embedding(self, text: str):
        return await self.wrapped_provider.get_embedding(self.query_prefix + text)

    async def get_embedding_with_retry(self, text: str, *args, **kwargs):
        method = getattr(self.wrapped_provider, "get_embedding_with_retry", None)
        if not callable(method):
            return await self.get_embedding(text, *args, **kwargs)
        prefix = self.query_prefix if _query_input.get() else self.document_prefix
        return await method(prefix + text, *args, **kwargs)

    async def get_embeddings(self, texts: list[str], *args, **kwargs):
        prefix = self.query_prefix if _query_input.get() else self.document_prefix
        inputs = [prefix + text for text in texts]
        method = getattr(self.wrapped_provider, "get_embeddings", None)
        if callable(method):
            return await method(inputs, *args, **kwargs)
        batch = getattr(self.wrapped_provider, "get_embeddings_batch", None)
        if callable(batch):
            return await batch(inputs, *args, **kwargs)
        return [await self.wrapped_provider.get_embedding(text) for text in inputs]

    async def get_embeddings_batch(self, texts: list[str], *args, **kwargs):
        prefix = self.query_prefix if _query_input.get() else self.document_prefix
        inputs = [prefix + text for text in texts]
        method = getattr(self.wrapped_provider, "get_embeddings_batch", None)
        if callable(method):
            return await method(inputs, *args, **kwargs)
        # The SDK normally supplies batching. Keep the old single-input contract.
        return [await self.wrapped_provider.get_embedding(text) for text in inputs]


def embedding_provider_for_plugin(provider: Any, config: Any) -> Any:
    """Leave the default provider object and existing fingerprint unchanged."""
    query = config.get("recall_engine.embedding_query_prefix", "")
    document = config.get("recall_engine.embedding_doc_prefix", "")
    return PrefixEmbeddingProvider(provider, query, document) if query or document else provider
