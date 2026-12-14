"""Optional in-process read service (AstrBot 4.30.4+)."""

from typing import Protocol, TypedDict

from astrbot.api.star import service_contract


class MemoryHit(TypedDict):
    id: int
    text: str
    score: float | None
    metadata: dict


@service_contract("memory-recall")
class MemoryRecallService(Protocol):
    """Read active memories from one explicitly granted origin and persona."""

    async def recent(self, *, grant: str, origin: str | None = None, limit: int = 10) -> list[MemoryHit]: ...

    async def search(self, query: str, *, grant: str, origin: str | None = None, limit: int = 5) -> list[MemoryHit]: ...
