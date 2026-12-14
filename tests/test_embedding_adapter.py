from types import SimpleNamespace

import pytest
from astrbot_plugin_anamnesis.core.embedding_adapter import (
    PrefixEmbeddingProvider,
    embedding_provider_for_plugin,
    query_embedding_input,
)
from astrbot_plugin_anamnesis.core.retrieval.vector_search import retrieve_vectors


class RecordingProvider:
    def __init__(self):
        self.inputs = []

    async def get_embedding(self, text):
        self.inputs.append(text)
        return [1.0, 0.0]

    async def get_embedding_with_retry(self, text, **kwargs):
        self.inputs.append(text)
        return [1.0, 0.0]

    async def get_embeddings_batch(self, texts, **kwargs):
        self.inputs.extend(texts)
        return [[1.0, 0.0] for _ in texts]


@pytest.mark.asyncio
async def test_prefix_adapter_separates_document_and_query_inputs():
    provider = RecordingProvider()
    adapter = PrefixEmbeddingProvider(provider, "query: ", "passage: ")

    await adapter.get_embedding("new document")
    with query_embedding_input():
        await adapter.get_embedding("search question")
    await adapter.get_query_embedding("explicit question")
    await adapter.get_embedding_with_retry("retry document")
    await adapter.get_embeddings_batch(["batch one", "batch two"])

    assert provider.inputs == [
        "passage: new document",
        "query: search question",
        "query: explicit question",
        "passage: retry document",
        "passage: batch one",
        "passage: batch two",
    ]


def test_prefix_factory_keeps_unconfigured_provider_identity():
    provider = RecordingProvider()
    assert embedding_provider_for_plugin(provider, SimpleNamespace(get=lambda key, default="": default)) is provider
    adapter = embedding_provider_for_plugin(
        provider,
        SimpleNamespace(get=lambda key, default="": {
            "recall_engine.embedding_query_prefix": "query: ",
            "recall_engine.embedding_doc_prefix": "",
        }.get(key, default)),
    )
    assert isinstance(adapter, PrefixEmbeddingProvider)
    assert adapter.wrapped_provider is provider
    assert provider.inputs == []


@pytest.mark.asyncio
async def test_legacy_vector_retrieve_path_marks_host_embedding_as_query():
    provider = RecordingProvider()

    class LegacyDB:
        embedding_provider = PrefixEmbeddingProvider(provider, "query: ", "passage: ")

        async def retrieve(self, *, query, k, fetch_k, rerank, metadata_filters):
            await self.embedding_provider.get_embedding(query)
            return [SimpleNamespace(
                data={"id": 1, "metadata": {"status": "active"}},
                similarity=0.9,
            )]

    rows = await retrieve_vectors(LegacyDB(), "question", 1, {})

    assert [row.data["id"] for row in rows] == [1]
    assert provider.inputs == ["query: question"]
