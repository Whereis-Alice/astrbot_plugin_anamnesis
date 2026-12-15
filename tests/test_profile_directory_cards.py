"""Contact summaries stay truthful and use batch queries rather than per-user reads."""

import time

import pytest

from tests.test_user_profile_ledger import event, fact
from tests.test_user_profile_ledger import manager as manager  # noqa: PLC0414


@pytest.mark.asyncio
async def test_contact_preview_excludes_proposals_expired_and_suppressed_facts(manager):
    owner = event()
    await manager.upsert_facts(
        owner, [fact(key="drink"), fact("reader", key="books")], source_memory_id=10
    )
    await manager.upsert_facts(owner, [fact("coffee")], source_memory_id=11)
    await manager.upsert_facts(
        owner, [fact("old status", key="old", category="status")], source_memory_id=12
    )
    await manager.update_for_web(
        manager.scope_for_event(owner), "old", {"expires_at": time.time() - 1}
    )
    await manager.upsert_facts(
        owner, [fact("removed support", key="hidden")], source_memory_id=13
    )
    await manager.set_source_suppressed([13], True)
    user = (await manager.list_users_for_web())["users"][0]
    assert {row["value"] for row in user["fact_preview"]} == {"喜欢茶", "reader"}
    assert user["pending_count"] == 1 and user["active_fact_count"] == 2
    assert user["last_seen_at"] > 0 and user["last_group_name"] == "读书群"
    assert user["sender_name"] == owner.get_sender_name()


@pytest.mark.asyncio
async def test_contact_summary_deduplicates_equal_facts_without_merging_storage_scopes(
    manager,
):
    for index in range(5):
        await manager.upsert_facts(
            event(session=f"qq:GroupMessage:{index}"),
            [fact()],
            source_memory_id=10 + index,
        )
    user = (await manager.list_users_for_web())["users"][0]
    assert user["scope_count"] == 5 and user["fact_count"] == 5
    assert (
        len(user["fact_preview"]) == 1 and user["fact_preview"][0]["value"] == "喜欢茶"
    )
    assert (await manager.list_for_web(identity=user["identity"]))["total"] == 5


@pytest.mark.asyncio
async def test_contact_query_count_does_not_grow_with_each_person(manager):
    await manager.upsert_facts(event(), [fact()], source_memory_id=10)
    trace = []
    await manager.store.connection.set_trace_callback(trace.append)
    try:
        await manager.list_users_for_web()
        first = len([sql for sql in trace if sql.lstrip().upper().startswith("SELECT")])
        for index in range(8):
            await manager.upsert_facts(
                event(sender=f"person{index}"), [fact()], source_memory_id=20 + index
            )
        trace.clear()
        result = await manager.list_users_for_web()
        second = len(
            [sql for sql in trace if sql.lstrip().upper().startswith("SELECT")]
        )
        assert result["total"] == 9 and second == first
        assert all(len(user["fact_preview"]) == 1 for user in result["users"])
    finally:
        await manager.store.connection.set_trace_callback(None)


@pytest.mark.asyncio
async def test_profile_directory_group_filter_is_platform_scoped(manager):
    from types import SimpleNamespace

    def owner(platform, sender, group):
        return SimpleNamespace(
            unified_msg_origin=f"{platform}:GroupMessage:{group}",
            get_sender_id=lambda: sender,
            get_sender_name=lambda: sender,
            get_platform_name=lambda: platform,
            get_group_id=lambda: group,
            message_obj=SimpleNamespace(
                group=SimpleNamespace(group_id=group, group_name=f"{platform} 群")
            ),
        )

    for platform, sender, group in (("qq", "alice", "42"), ("wx", "bob", "42"), ("qq", "carol", "99")):
        await manager.upsert_facts(owner(platform, sender, group), [fact()], source_memory_id=100 + len(sender))

    result = await manager.list_users_for_web(group_key="qq:GroupMessage:42")
    assert result["total"] == 1
    assert result["users"][0]["platform"] == "qq"
    assert result["users"][0]["sender_id"] == "alice"


@pytest.mark.asyncio
async def test_profile_directory_groups_include_only_saved_profile_sources(manager):
    await manager.upsert_facts(event(), [fact()], source_memory_id=10)

    result = await manager.list_groups_for_web()

    assert result["total"] == 1
    assert result["items"][0] == {
        "id": "qq:GroupMessage:42",
        "platform_id": "qq",
        "group_id": "42",
        "group_name": "读书群",
        "count": 1,
    }


@pytest.mark.asyncio
async def test_group_preview_and_detail_match_and_no_private_leak(manager):
    for i, group in enumerate(["42", "114", "private"]):
        origin = "qq:FriendMessage:42" if i == 2 else f"qq:GroupMessage:7_{group}"
        owner = event(session=origin)
        owner.message_obj.group.group_id = group
        owner.message_obj.group.group_name = f"Group {group}"
        await manager.upsert_facts(owner, [fact(group)], source_memory_id=101 + i)

    listed = await manager.list_groups_for_web(query="Group", limit=1)
    assert listed["total"] == 2 and listed["has_more"]
    assert (await manager.list_groups_for_web(query="%"))["total"] == 0
    group = "qq:GroupMessage:114"
    directory = await manager.list_users_for_web(group_key=group)
    user = directory["users"][0]
    assert user["fact_count"] == 1
    assert [item["value"] for item in user["fact_preview"]] == ["114"]
    details = await manager.list_for_web(group_key=group, identity=user["identity"])
    assert [item["value"] for item in details["items"]] == ["114"]
    assert (await manager.list_users_for_web(group_key="qq:GroupMessage:14"))["total"] == 0


@pytest.mark.asyncio
async def test_shared_profile_group_proposal_does_not_expose_private_current_fact(manager):
    manager.config_manager.values["user_profile.scope_mode"] = "user"
    private = event(session="qq:FriendMessage:alice", name="私聊昵称")
    private.get_group_id = lambda: ""
    private.message_obj.group = None
    await manager.upsert_facts(private, [fact("私聊事实")], source_memory_id=1)
    await manager.upsert_facts(event(), [fact("群聊候选")], source_memory_id=2)

    group = "qq:GroupMessage:42"
    assert (await manager.list_groups_for_web())["items"] == []
    assert (await manager.list_users_for_web(group_key=group))["users"] == []
    assert (await manager.list_for_web(group_key=group))["items"] == []
    # Pending-only origins remain reviewable from the complete administrator view.
    unfiltered = (await manager.list_for_web())["items"][0]
    assert unfiltered["value"] == "私聊事实"
    assert [claim["value"] for claim in unfiltered["pending"]] == ["群聊候选"]


@pytest.mark.asyncio
async def test_shared_profile_group_projects_only_matching_evidence_names_and_claims(manager):
    manager.config_manager.values["user_profile.scope_mode"] = "user"
    group_owner = event(name="群聊昵称")
    private = event(session="qq:FriendMessage:alice", name="私聊昵称")
    private.get_group_id = lambda: ""
    private.message_obj.group = None
    await manager.upsert_facts(group_owner, [fact("共同事实")], source_memory_id=1)
    await manager.upsert_facts(private, [fact("共同事实"), fact("私聊专属", key="private")], source_memory_id=2)
    for source, owner, value in ((3, group_owner, "群聊历史"), (4, private, "私聊历史")):
        await manager.upsert_facts(owner, [fact(value)], source_memory_id=source)
        row = next(item for item in (await manager.list_for_web())["items"] if item["profile_key"] == "drink")
        claim = next(claim for claim in row["pending"] if claim["value"] == value)
        await manager.review_for_web(row["profile_scope"], "drink", claim_id=claim["claim_id"],
                                     action="reject", expected_revision=row["revision"])
    await manager.upsert_facts(group_owner, [fact("群聊候选")], source_memory_id=5)
    await manager.upsert_facts(private, [fact("私聊候选")], source_memory_id=6)

    group = "qq:GroupMessage:42"
    directory = (await manager.list_users_for_web(group_key=group))["users"][0]
    assert directory["fact_count"] == 1 and directory["pending_count"] == 1
    assert [item["value"] for item in directory["fact_preview"]] == ["共同事实"]
    assert directory["sender_name"] == "群聊昵称"
    assert directory["observed_names"] == ["群聊昵称"]
    assert directory["last_session_id"] == group
    details = await manager.list_for_web(group_key=group, identity=directory["identity"])
    assert details["total"] == 1
    row = details["items"][0]
    assert row["source_session_id"] == row["context_session_id"] == group
    assert [claim["value"] for claim in row["pending"]] == ["群聊候选"]
    assert [claim["value"] for claim in row["history"]] == ["群聊历史"]
    evidence = row["evidence"] + [source for claim in row["pending"] + row["history"] for source in claim["evidence"]]
    assert evidence and all(source["source_session_id"] == group for source in evidence)
    # Scoping a read must leave shared evidence and the full review ledger intact.
    original = next(item for item in (await manager.list_for_web())["items"] if item["profile_key"] == "drink")
    assert {source["source_session_id"] for source in original["evidence"]} == {group, private.unified_msg_origin}
    assert {claim["value"] for claim in original["pending"]} == {"群聊候选", "私聊候选"}
