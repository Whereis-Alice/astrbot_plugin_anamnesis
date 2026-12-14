"""FAISS 索引异步落盘（变更锁 + 线程写盘 + 防抖合并）。

背景：AstrBot 的 ``EmbeddingStorage.save_index()`` 在事件循环上同步执行
``faiss.write_index``，对整个索引做整文件重写。索引随记忆增长到数百 MB 后，
每次新增/删除记忆都会阻塞事件循环数秒，慢盘服务器上甚至达到分钟级。

本模块在**实例级**替换 ``save_index``，并给 ``insert``/``insert_batch``/``delete``
套上一把变更锁：

1. 变更锁（asyncio.Lock）把「修改索引」与「写盘」串行化。写盘全程持锁，
   faiss 序列化索引期间不会被并发的 add_with_ids/remove_ids 改动；代价是
   写盘期间新的增删要排队，但排队发生在后台协程里，不阻塞事件循环；
2. 写盘在单线程 executor 中执行 ``faiss.write_index``：流式写盘，不额外占用
   与索引等量的内存；先写同目录临时文件再 ``os.replace`` 原子覆盖，同卷
   rename 原子，进程中途被杀不会留下写了一半的索引文件。含非 ASCII 字符的
   Windows 路径由共享的 ``write_index_safe`` 显式桥接，
   不依赖全局 monkey-patch；
3. 防抖合并：``save_index`` 只标记脏并排一个延迟落盘任务，任务醒来时若已有
   更新的落盘请求（序号守卫）就直接跳过，于是窗口内的多次变更只写盘一次。

读路径（search 与相似对扫描）在专用有界线程池中执行，并使用同一把变更锁；
即使查询被取消，也等原生任务结束后再释放锁，避免搜索与索引增删或替换并发。

代价：防抖窗口内进程崩溃会丢失最近几秒未落盘的向量变更。
启动时的索引校验（core/validators/）会对账 documents 表与索引并自动修复，
该丢失在既有兜底能力范围内。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import time
from typing import Any

from astrbot.api import logger

from .utils.faiss_path_bridge import write_index_safe

_PERSISTER_ATTR = "_async_index_persister"
# 会被变更锁包裹的索引写方法（save_index 单独整体替换）
_MUTATION_METHODS = ("insert", "insert_batch", "delete")
# 默认防抖窗口：窗口内的多次索引变更合并为一次落盘
DEFAULT_DEBOUNCE_SECONDS = 3.0
DEFAULT_SEARCH_WORKERS = 2


def _initialize_search_worker() -> None:
    """Limit OpenMP fan-out inside each bounded FAISS search worker."""
    try:
        import faiss

        set_threads = getattr(faiss, "omp_set_num_threads", None)
        if callable(set_threads):
            set_threads(1)
    except (ImportError, AttributeError, RuntimeError):
        # Some AstrBot builds expose a FAISS-compatible index without this hook.
        logger.debug("[FAISS] 搜索线程 OpenMP 限流不可用", exc_info=True)


async def _await_finished(future):
    """A cancelled waiter cannot stop a running native write or cleanup."""
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError:
            if future.cancelled():
                raise
    return future.result()


def _write_index_atomic(index: Any, path: str) -> None:
    """把索引原子写入 path（在 executor 线程中执行）。

    同目录临时文件 + os.replace：保证 rename 同卷原子，进程中途被杀
    也不会留下写了一半的索引文件。
    """
    write_index_safe(index, path)


class AsyncIndexPersister:
    """把某个 EmbeddingStorage 实例的落盘替换为防抖异步写。"""

    def __init__(
        self,
        storage: Any,
        debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
        *,
        search_workers: int = DEFAULT_SEARCH_WORKERS,
    ) -> None:
        self._storage = storage
        self._debounce_seconds = max(0.0, float(debounce_seconds))
        self._mutation_lock = asyncio.Lock()
        # 单线程 executor：写盘严格按提交顺序串行
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="anam-faiss-flush"
        )
        self._search_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(1, int(search_workers)),
            thread_name_prefix="anam-faiss-search",
            initializer=_initialize_search_worker,
        )
        self._debounce_tasks: set[asyncio.Task] = set()
        self._scheduled_flush: asyncio.Task | None = None
        self._flush_due = 0.0
        self._first_dirty_at = 0.0
        self._pending_write: asyncio.Future | None = None
        self._dirty = False
        self._seq = 0
        self._closed = False
        self._close_task: asyncio.Task | None = None

    def wrap_mutation_methods(self) -> None:
        """给 insert/insert_batch/delete 套上变更锁（实例级）。"""
        for name in _MUTATION_METHODS:
            original = getattr(self._storage, name, None)
            if not callable(original):
                continue

            @functools.wraps(original)
            async def wrapper(*args, _original=original, **kwargs):
                async with self._mutation_lock:
                    return await _original(*args, **kwargs)

            setattr(self._storage, name, wrapper)

    async def save_index(self) -> None:
        """替换后的 save_index：标记脏并排一个延迟落盘任务。

        每个索引最多一个等待任务。连续变更会延后防抖期限，最长等待 30 秒。
        不取消进行中的原生写盘，保证写盘期间变更锁仍有效。
        """
        if self._closed:
            return
        if self._storage.index is None or not self._storage.path:
            return
        if not self._dirty:
            self._first_dirty_at = time.monotonic()
        self._dirty = True
        self._seq += 1
        self._flush_due = min(
            time.monotonic() + self._debounce_seconds,
            self._first_dirty_at + max(30.0, self._debounce_seconds),
        )
        if self._scheduled_flush is None or self._scheduled_flush.done():
            task = asyncio.create_task(self._debounced_flush())
            self._scheduled_flush = task
            self._debounce_tasks.add(task)
            task.add_done_callback(self._debounce_tasks.discard)

    async def _debounced_flush(self) -> None:
        try:
            while self._dirty and not self._closed:
                remaining = self._flush_due - time.monotonic()
                if remaining > 0:
                    await asyncio.sleep(remaining)
                    continue
                await self._do_flush(self._seq)
        except asyncio.CancelledError:
            raise
        except Exception:
            # dirty 保持为 True，下次变更或 flush_now 会重试
            logger.error("[FAISS] 索引异步落盘失败，将在下次变更时重试", exc_info=True)
        finally:
            if self._scheduled_flush is asyncio.current_task():
                self._scheduled_flush = None

    async def _do_flush(self, seq: int) -> None:
        if seq != self._seq or not self._dirty:
            # 已有更新的落盘请求排队，跳过本次，省一次整文件 I/O
            return
        loop = asyncio.get_running_loop()
        async with self._mutation_lock:
            if not self._dirty:
                # 等锁期间已被另一次落盘写掉
                return
            storage = self._storage
            index = storage.index
            path = storage.path
            if index is None or not path:
                self._dirty = False
                return
            fut = loop.run_in_executor(self._executor, _write_index_atomic, index, path)
            self._pending_write = fut
            try:
                try:
                    await asyncio.shield(fut)
                except asyncio.CancelledError:
                    # FAISS keeps reading this object in the native thread.
                    # Retain the mutation lock until that thread finishes.
                    await _await_finished(fut)
                    self._dirty = False
                    raise
            finally:
                if self._pending_write is fut:
                    self._pending_write = None
            # 写盘全程持锁，落盘内容即当前索引状态，脏标记可整体清掉
            self._dirty = False

    async def flush_now(self) -> None:
        """立即落盘未写变更，并等待进行中的写盘完成。

        索引重建换文件（core/validators/index_validator_rebuild.py）之前必须调用：
        飞行中的落盘写的是换文件之前的索引对象，若在 os.replace 之后才落地，
        会把刚重建好的索引文件覆盖掉。
        """
        if self._closed:
            return
        # 序号自增使所有已排队的延迟落盘任务失效，无需逐个取消
        self._seq += 1
        if self._dirty:
            await self._do_flush(self._seq)
        pending = self._pending_write
        if pending is not None:
            await pending

    async def _run_search_worker(self, function, *args, **kwargs):
        """Run native FAISS work while mutation is excluded, even on cancel."""
        if self._closed:
            raise RuntimeError("FAISS index persister is closed")
        async with self._mutation_lock:
            if self._closed:
                raise RuntimeError("FAISS index persister is closed")
            index = self._storage.index
            if index is None:
                return None
            loop = asyncio.get_running_loop()
            call = functools.partial(function, index, *args, **kwargs)
            future = loop.run_in_executor(self._search_executor, call)
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError:
                # The native worker cannot be cancelled. Keep the mutation lock
                # until it stops reading this index, including repeated cancels.
                await _await_finished(future)
                raise

    async def search(self, vector, k, *, params=None):
        """Search the current index in the bounded pool under the mutation lock."""
        def run(index):
            if params is None:
                return index.search(vector.reshape(1, -1), k)
            return index.search(vector.reshape(1, -1), k, params=params)

        return await self.run_index_search(run)

    async def run_index_search(self, function, *args, **kwargs):
        """Run an index callback in the bounded pool under the mutation lock.

        The live index is read only after acquiring the same lock used by
        insert/delete and persistence, so callers cannot capture an index that
        is being replaced while queued for a search worker.
        """
        return await self._run_search_worker(function, *args, **kwargs)

    async def run_locked(self, callback):
        """Run an async compatibility search while index mutation is excluded."""
        if self._closed:
            raise RuntimeError("FAISS index persister is closed")
        async with self._mutation_lock:
            if self._closed:
                raise RuntimeError("FAISS index persister is closed")
            task = asyncio.create_task(callback())
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                await _await_finished(task)
                raise

    async def aclose(self) -> None:
        """落盘剩余变更并关闭写盘线程（插件卸载前调用，幂等）。"""
        if self._close_task is None:
            self._closed = True
            self._close_task = asyncio.create_task(self._close_resources())
        try:
            await asyncio.shield(self._close_task)
        except asyncio.CancelledError:
            await _await_finished(self._close_task)
            raise

    async def _close_resources(self) -> None:
        self._seq += 1
        # 取消仍在等待防抖窗口的落盘任务，并等它们解开（可能持有变更锁）
        pending_tasks = list(self._debounce_tasks)
        for task in pending_tasks:
            task.cancel()
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)
        try:
            if self._dirty:
                await self._do_flush(self._seq)
            pending = self._pending_write
            if pending is not None:
                await pending
        except Exception:
            logger.error("[FAISS] 关闭前落盘索引失败", exc_info=True)
        # Do not block the event loop while draining native writers/searchers.
        def shutdown_executors() -> None:
            self._executor.shutdown(wait=True)
            self._search_executor.shutdown(wait=True)

        async with self._mutation_lock:
            await asyncio.get_running_loop().run_in_executor(
                None, shutdown_executors
            )


def get_async_persister(storage: Any) -> AsyncIndexPersister | None:
    """返回已安装在 storage 上的 persister，未安装则返回 None。"""
    if storage is None:
        return None
    return getattr(storage, _PERSISTER_ATTR, None)


def install_async_persist(
    storage: Any,
    debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
    *,
    search_workers: int = DEFAULT_SEARCH_WORKERS,
) -> AsyncIndexPersister | None:
    """在实例级替换 storage 的落盘行为为异步防抖写。

    只改单个实例的实例属性，不影响 EmbeddingStorage 类和其他实例。
    已安装过则复用原实例；storage 无索引路径（纯内存模式）时返回 None。
    """
    if storage is None or not getattr(storage, "path", None):
        return None
    existing = get_async_persister(storage)
    if existing is not None:
        return existing
    persister = AsyncIndexPersister(
        storage, debounce_seconds, search_workers=search_workers
    )
    # 先给变更方法套锁，再替换 save_index，保证写盘期间索引静止
    persister.wrap_mutation_methods()
    storage.save_index = persister.save_index
    setattr(storage, _PERSISTER_ATTR, persister)
    return persister
