"""
FAISS 索引异步落盘（core/faiss_async_persist.py）测试。
"""

import asyncio
import os
import threading
import time
from pathlib import Path

import faiss
import numpy as np
import pytest
from astrbot_plugin_anamnesis.core import faiss_async_persist
from astrbot_plugin_anamnesis.core.faiss_async_persist import (
    get_async_persister,
    install_async_persist,
)


class _DummyEmbeddingStorage:
    """最小化模拟 AstrBot EmbeddingStorage：真实 faiss 索引 + 真实文件路径。"""

    def __init__(self, index_path: Path, dimension: int = 8):
        self.dimension = dimension
        self.path = str(index_path)
        self.index = faiss.IndexIDMap(faiss.IndexFlatL2(dimension))

    @staticmethod
    def _write_index(index, path) -> None:
        faiss.write_index(index, path)

    async def save_index(self) -> None:
        # 与 AstrBot 一致的原始行为：同步整文件写
        if self.index is None or not self.path:
            return
        self._write_index(self.index, self.path)

    async def insert_batch(self, vectors: np.ndarray, ids: list[int]) -> None:
        # 与 AstrBot 一致：先改索引再触发 save_index
        self.index.add_with_ids(vectors, np.asarray(ids, dtype=np.int64))
        await self.save_index()


def _add_vectors(storage: _DummyEmbeddingStorage, start_id: int, count: int) -> None:
    vectors = np.random.rand(count, storage.dimension).astype(np.float32)
    ids = np.arange(start_id, start_id + count, dtype=np.int64)
    storage.index.add_with_ids(vectors, ids)


def _make_storage(tmp_path: Path, name: str = "test.index") -> _DummyEmbeddingStorage:
    return _DummyEmbeddingStorage(tmp_path / name)


@pytest.mark.asyncio
async def test_save_index_debounces_into_single_write(tmp_path, monkeypatch):
    """防抖窗口内的多次 save_index 只落盘一次。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0.05)

    write_count = 0
    real_write = faiss_async_persist._write_index_atomic

    def counting_write(index, path):
        nonlocal write_count
        write_count += 1
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", counting_write)

    for _ in range(5):
        await storage.save_index()
    # 防抖窗口未结束，不应有任何写盘
    assert write_count == 0

    await asyncio.sleep(0.3)
    assert write_count == 1

    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10
    await persister.aclose()


@pytest.mark.asyncio
async def test_flush_now_writes_pending_immediately(tmp_path):
    """长防抖窗口下 flush_now 立即落盘且文件可读回。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 20)
    persister = install_async_persist(storage, debounce_seconds=600)

    await storage.save_index()
    assert not Path(storage.path).exists()

    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 20
    await persister.aclose()


@pytest.mark.asyncio
async def test_mutation_during_inflight_flush(tmp_path):
    """落盘进行中的并发写入不崩溃，最终文件内容与内存索引一致。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 500)
    persister = install_async_persist(storage, debounce_seconds=0)

    await storage.save_index()
    # 让第一次落盘先开始（写盘在 executor 线程）
    await asyncio.sleep(0.05)
    # 走被变更锁包裹的 insert_batch：排在进行中的写盘之后，不与其并发改索引
    vectors = np.random.rand(500, storage.dimension).astype(np.float32)
    await storage.insert_batch(vectors, list(range(500, 1000)))

    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == storage.index.ntotal == 1000
    await persister.aclose()


@pytest.mark.asyncio
async def test_aclose_flushes_pending_and_is_idempotent(tmp_path):
    """aclose 落盘未写变更、关闭线程池，且可重复调用。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=600)

    await storage.save_index()
    assert not Path(storage.path).exists()

    await persister.aclose()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10

    # 关闭后 save_index 静默忽略，aclose 幂等
    _add_vectors(storage, 10, 5)
    await storage.save_index()
    await persister.aclose()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10


@pytest.mark.asyncio
async def test_zero_debounce_persists_without_delay(tmp_path):
    """debounce=0 时每次变更立即安排异步落盘。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0)

    await storage.save_index()
    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10
    await persister.aclose()


@pytest.mark.asyncio
async def test_flush_now_guards_rebuild_file_swap(tmp_path, monkeypatch):
    """索引重建换文件前必须先 flush_now 排空飞行中的落盘。

    锁定 core/validators/index_validator_rebuild.py 中 flush_now 调用的必要性：
    去掉它时，飞行中的旧索引落盘会在 os.replace 之后落地，覆盖重建结果。
    """
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 2000)
    persister = install_async_persist(storage, debounce_seconds=0)

    real_write = faiss_async_persist._write_index_atomic

    def slow_write(index, path):
        # 放慢写盘，制造「换文件时落盘仍在飞行中」的真实窗口
        time.sleep(0.3)
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", slow_write)

    # 重建产物：只含 50 条向量的新索引
    rebuilt = faiss.IndexIDMap(faiss.IndexFlatL2(storage.dimension))
    rebuilt.add_with_ids(
        np.random.rand(50, storage.dimension).astype(np.float32),
        np.arange(10_000, 10_050, dtype=np.int64),
    )
    temp_path = f"{storage.path}.rebuild.tmp"
    faiss.write_index(rebuilt, temp_path)

    await storage.save_index()
    await asyncio.sleep(0.05)  # 旧索引落盘已进入飞行
    await persister.flush_now()
    os.replace(temp_path, storage.path)
    storage.index = rebuilt
    await asyncio.sleep(0.5)  # 给漏网的落盘留出落地时间

    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 50, "重建结果被飞行中的旧索引落盘覆盖"
    await persister.aclose()


def test_install_is_per_instance_and_idempotent(tmp_path):
    """实例级替换：不影响其他实例；重复安装复用同一 persister。"""
    storage_a = _make_storage(tmp_path, "a.index")
    storage_b = _make_storage(tmp_path, "b.index")

    persister_a = install_async_persist(storage_a, debounce_seconds=1.0)
    assert persister_a is not None
    assert get_async_persister(storage_a) is persister_a
    assert get_async_persister(storage_b) is None
    # storage_b 的 save_index 仍是类方法，未被替换
    assert "save_index" not in storage_b.__dict__

    assert install_async_persist(storage_a, debounce_seconds=9.0) is persister_a


def test_install_skips_storage_without_path(tmp_path):
    """纯内存模式（无索引路径）不安装，与原 save_index 空操作语义一致。"""

    class _MemoryOnlyStorage:
        path = None
        index = None

    assert install_async_persist(_MemoryOnlyStorage(), 1.0) is None


@pytest.mark.asyncio
async def test_write_failure_keeps_dirty_for_retry(tmp_path, monkeypatch):
    """写盘失败保持 dirty，下次 flush_now 可重试成功。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0)

    real_write = faiss_async_persist._write_index_atomic
    state = {"fail": True}

    def flaky_write(index, path):
        if state["fail"]:
            raise OSError("disk full")
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", flaky_write)

    await storage.save_index()
    with pytest.raises(OSError):
        await persister.flush_now()
    assert persister._dirty

    state["fail"] = False
    await persister.flush_now()
    assert not persister._dirty
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10
    await persister.aclose()


@pytest.mark.asyncio
async def test_cancelled_flush_keeps_mutation_lock_until_native_write_finishes(tmp_path, monkeypatch):
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0)
    started, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original = faiss_async_persist._write_index_atomic

    def blocked_write(index, path):
        loop.call_soon_threadsafe(started.set)
        if not release.wait(5):
            raise TimeoutError("test writer not released")
        original(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", blocked_write)
    mutation = None
    try:
        await storage.save_index()
        await asyncio.wait_for(started.wait(), 2)
        flushing = next(iter(persister._debounce_tasks))
        flushing.cancel()
        mutation = asyncio.create_task(storage.insert_batch(np.zeros((1, storage.dimension), dtype=np.float32), [99]))
        await asyncio.sleep(0.02)
        assert not mutation.done(), "native FAISS write is still using the same index"
    finally:
        release.set()
        if mutation is not None:
            await asyncio.gather(mutation, return_exceptions=True)
        await persister.aclose()


@pytest.mark.asyncio
async def test_cancelled_close_can_be_awaited_again_until_executor_is_closed(tmp_path, monkeypatch):
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=600)
    started, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original = faiss_async_persist._write_index_atomic

    def blocked_write(index, path):
        loop.call_soon_threadsafe(started.set)
        if not release.wait(5):
            raise TimeoutError("test writer not released")
        original(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", blocked_write)
    closing = None
    try:
        await storage.save_index()
        closing = asyncio.create_task(persister.aclose())
        await asyncio.wait_for(started.wait(), 2)
        closing.cancel()
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(closing, return_exceptions=True)
        await persister.aclose()
        assert persister._executor._shutdown
        assert faiss.read_index(storage.path).ntotal == 10
    finally:
        release.set()
        if closing is not None:
            await asyncio.gather(closing, return_exceptions=True)
        await persister.aclose()
        # Keep the failing baseline regression from leaking its native worker.
        if not persister._executor._shutdown:
            await asyncio.to_thread(persister._executor.shutdown, True)


def test_search_worker_initializes_faiss_with_one_openmp_thread(monkeypatch):
    setter = faiss.omp_set_num_threads
    calls = []
    monkeypatch.setattr(faiss, "omp_set_num_threads", lambda value: calls.append(value))

    faiss_async_persist._initialize_search_worker()

    assert calls == [1]
    monkeypatch.setattr(faiss, "omp_set_num_threads", setter)


@pytest.mark.asyncio
async def test_search_uses_its_bounded_executor_and_worker_initializer(
    tmp_path, monkeypatch
):
    initialized = []
    monkeypatch.setattr(
        faiss_async_persist,
        "_initialize_search_worker",
        lambda: initialized.append(threading.get_ident()),
    )
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 4)
    persister = install_async_persist(storage)
    assert persister is not None
    try:
        assert persister._search_executor._max_workers == 2
        query = np.ones(storage.dimension, dtype=np.float32)
        distances, ids = await persister.search(query, 2)
        worker_id = await persister.run_index_search(
            lambda index: threading.get_ident()
        )

        assert distances.shape == (1, 2)
        assert ids.shape == (1, 2)
        assert worker_id != threading.get_ident()
        assert initialized == [worker_id]
        assert persister._search_executor is not persister._executor
    finally:
        await persister.aclose()


@pytest.mark.asyncio
async def test_cancelled_search_keeps_mutation_lock_until_native_worker_finishes(
    tmp_path,
):
    storage = _make_storage(tmp_path)
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()

    class BlockingIndex:
        ntotal = 2

        def search(self, vector, k):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("test search worker not released")
            return (
                np.zeros((1, k), dtype=np.float32),
                np.arange(k, dtype=np.int64).reshape(1, -1),
            )

    storage.index = BlockingIndex()
    persister = install_async_persist(storage)
    assert persister is not None
    search = asyncio.create_task(
        persister.search(np.zeros(storage.dimension, dtype=np.float32), 1)
    )
    mutation = None
    try:
        await asyncio.wait_for(started.wait(), 2)
        search.cancel()
        await asyncio.sleep(0)
        assert not search.done()
        assert persister._mutation_lock.locked()

        async def mutate():
            async with persister._mutation_lock:
                return "mutation ran"

        mutation = asyncio.create_task(mutate())
        await asyncio.sleep(0.02)
        assert not mutation.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(search, 2)
        assert await asyncio.wait_for(mutation, 2) == "mutation ran"
    finally:
        release.set()
        if mutation is not None:
            await asyncio.gather(mutation, return_exceptions=True)
        await asyncio.gather(search, return_exceptions=True)
        await persister.aclose()


@pytest.mark.asyncio
async def test_close_waits_for_search_worker_then_shuts_both_executors(tmp_path):
    storage = _make_storage(tmp_path)
    loop = asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()

    class BlockingIndex:
        ntotal = 1

        def search(self, vector, k):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("test search worker not released")
            return np.zeros((1, k), dtype=np.float32), np.zeros((1, k), dtype=np.int64)

    storage.index = BlockingIndex()
    persister = install_async_persist(storage)
    assert persister is not None
    search = asyncio.create_task(
        persister.search(np.zeros(storage.dimension, dtype=np.float32), 1)
    )
    closing = None
    try:
        await asyncio.wait_for(started.wait(), 2)
        closing = asyncio.create_task(persister.aclose())
        await asyncio.sleep(0.02)
        assert not closing.done()
        with pytest.raises(RuntimeError, match="persister is closed"):
            await persister.search(np.zeros(storage.dimension, dtype=np.float32), 1)
        release.set()
        await asyncio.wait_for(search, 2)
        await asyncio.wait_for(closing, 2)
        assert persister._executor._shutdown
        assert persister._search_executor._shutdown
    finally:
        release.set()
        await asyncio.gather(search, return_exceptions=True)
        if closing is not None:
            await asyncio.gather(closing, return_exceptions=True)
        await persister.aclose()
