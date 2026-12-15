"""Administrator profile directory; display aggregation keeps storage scopes intact."""

from __future__ import annotations

import json
import time
from typing import Any

from ..memory_groups import parse_group_key


# The picker, directory, preview and reader use one provenance rule. A recent
# display label on a shared profile does not attach every fact to that chat.
_GROUP_SOURCES = """
WITH origins(fact, identity, adapter, session, gid, name, observed) AS (
    SELECT rowid, identity, platform, source_session_id, source_group_id,
           source_group_name, updated_at FROM user_profiles
    WHERE profile_scope<>identity OR current_claim_id IS NULL
    UNION ALL
    SELECT rowid, identity, platform, context_session_id, context_group_id,
           context_group_name, COALESCE(context_group_updated_at, context_updated_at, updated_at)
    FROM user_profiles
    WHERE profile_scope=identity || ':session:' || context_session_id
       OR profile_scope=identity || ':isolated:' || context_session_id
    UNION ALL
    SELECT rowid, identity, platform,
           CASE WHEN instr(profile_scope, identity || ':session:')=1
                THEN substr(profile_scope, length(identity || ':session:') + 1)
                ELSE substr(profile_scope, length(identity || ':isolated:') + 1) END,
           NULL, NULL, updated_at
    FROM user_profiles
    WHERE (instr(profile_scope, identity || ':session:')=1 OR instr(profile_scope, identity || ':isolated:')=1)
      AND COALESCE(source_session_id, '')='' AND COALESCE(context_session_id, '')=''
    UNION ALL
    SELECT p.rowid, p.identity, p.platform, json_extract(e.source_context, '$.source_session_id'),
           json_extract(e.source_context, '$.source_group_id'), json_extract(e.source_context, '$.source_group_name'),
           e.created_at
    FROM user_profiles p JOIN user_profile_claims c
      ON c.profile_scope=p.profile_scope AND c.profile_key=p.profile_key
    JOIN user_profile_evidence e ON e.claim_id=c.claim_id
    WHERE c.claim_id=p.current_claim_id
      AND e.suppressed=0 AND json_valid(e.source_context)
), parsed AS (
    SELECT fact, identity, TRIM(name) AS group_name, observed,
           CASE WHEN instr(session, ':')>1 THEN substr(session, 1, instr(session, ':')-1)
                ELSE adapter END AS platform_id,
           NULLIF(TRIM(gid), '') AS explicit_id,
           substr(session, instr(session, ':') + length(':GroupMessage:')) AS sid
    FROM origins
    WHERE (instr(session, ':')>1 AND instr(session, ':')=instr(session, ':GroupMessage:'))
       OR (instr(COALESCE(session, ''), ':')=0 AND gid IS NOT NULL)
), groups_by_fact AS (
    SELECT fact, identity, group_name, observed, platform_id,
           COALESCE(explicit_id, CASE
              WHEN instr(sid, '_') > 1 AND substr(sid, instr(sid, '_')+1) <> ''
                AND substr(sid, 1, instr(sid, '_')-1) NOT GLOB '*[^0-9]*'
                AND substr(sid, instr(sid, '_')+1) NOT GLOB '*[^0-9]*'
              THEN substr(sid, instr(sid, '_')+1) ELSE sid END) AS group_id
    FROM parsed
)
"""


class UserProfileDirectoryMixin:
    @staticmethod
    def _source_group(source: dict[str, Any], platform: str | None) -> tuple[str, str] | None:
        """Match the same actual group/legacy sender_group provenance as the picker."""
        session = source.get("source_session_id") or ""
        explicit = source.get("source_group_id")
        explicit = str(explicit).strip() if explicit is not None else ""
        parsed = parse_group_key(session)
        if parsed:
            adapter, group = parsed
            if not explicit:
                sender, separator, legacy = group.partition("_")
                if separator and sender.isascii() and sender.isdecimal() and legacy.isascii() and legacy.isdecimal():
                    group = legacy
            return adapter, explicit or group
        if isinstance(session, str) and ":" not in session and explicit:
            return parse_group_key(f"{platform}:GroupMessage:{explicit}") if platform else None
        return None

    def _scope_profile_rows_for_group(self, rows: list[dict[str, Any]], group_key: str | None) -> list[dict[str, Any]]:
        """Project group-filtered reads without changing the shared stored claim."""
        if not group_key:
            return rows
        selected = parse_group_key(group_key)
        for row in rows:
            def matches(source):
                return self._source_group(source, row.get("platform")) == selected

            evidence = [source for source in row.get("evidence", []) if matches(source)]
            row["evidence"] = evidence
            live = [source for source in evidence if source.get("active")]
            if row.get("current_claim_id"):
                row.update(self._profile_source_projection(live))
                row["live_evidence_count"] = len(live)
                row["suppressed"] = int(not live)
                row["adopted"] = bool(live) and not row.get("quarantined") and (
                    row.get("expires_at") is None or row["expires_at"] > time.time())
            for key in ("pending", "history"):
                scoped = []
                for claim in row.get(key, []):
                    claim["evidence"] = [source for source in claim.get("evidence", []) if matches(source)]
                    if not claim["evidence"]:
                        continue
                    if key == "pending":
                        claim["can_accept"] = any(source.get("active") for source in claim["evidence"]) and (
                            not claim.get("expires_at") or claim["expires_at"] > time.time())
                    scoped.append(claim)
                row[key] = scoped
            # Administrative transitions have no source provenance, so they cannot
            # be attributed to a selected group in a shared account profile.
            row.pop("adoption_history", None)
            context = {"source_" + key: row.get("context_" + key)
                       for key in ("session_id", "group_id", "group_name", "sender_name")}
            if not matches(context):
                context = (live or evidence or [row])[0]
                observed = context.get("created_at", row["updated_at"])
                row["context_updated_at"] = row["context_group_updated_at"] = observed
            for key in ("session_id", "group_id", "group_name", "sender_name"):
                row["context_" + key] = context.get("source_" + key)
        return rows

    @staticmethod
    def _group_filter_condition(group_key: str) -> tuple[str, list[str]]:
        parsed = parse_group_key(group_key)
        if not parsed:
            raise ValueError("group 必须是有效的群聊来源标识")
        return (
            f"p.rowid IN ({_GROUP_SOURCES} SELECT fact FROM groups_by_fact "
            "WHERE platform_id=? AND group_id=?)",
            list(parsed),
        )

    async def list_groups_for_web(
        self, *, query: str = "", limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        """List distinct contacts per source group, including groups without memories."""
        result = {"items": [], "total": 0, "limit": limit, "offset": offset, "has_more": False}
        if not await self._ensure_schema() or self.store.connection is None:
            return result
        sql = _GROUP_SOURCES + """
        , named AS (
            SELECT identity, group_id, platform_id,
                   FIRST_VALUE(group_name) OVER (
                       PARTITION BY platform_id, group_id
                       ORDER BY NULLIF(group_name,'') IS NULL, observed DESC, group_name
                   ) AS label
            FROM groups_by_fact
            WHERE group_id<>'' AND platform_id<>''
        )
        SELECT platform_id || ':GroupMessage:' || group_id AS id, platform_id, group_id,
               label AS group_name, COUNT(DISTINCT identity) AS count, COUNT(*) OVER () AS total
        FROM named
        WHERE instr(lower(platform_id || ' ' || group_id || ' ' || COALESCE(label,'')), lower(?))>0
        GROUP BY platform_id, group_id
        ORDER BY count DESC, platform_id, group_id
        LIMIT ? OFFSET ?
        """
        async with self.store.connection.execute(sql, [query.strip(), limit, offset]) as cursor:
            rows = [dict(row) for row in await cursor.fetchall()]
        total = rows[0]["total"] if rows else 0
        for row in rows:
            row.pop("total")
        result.update(items=rows, total=total, has_more=offset + len(rows) < total)
        return result

    @staticmethod
    def _profile_session_condition(session_id: str) -> tuple[str, list[str]]:
        """A scoped row keeps its chat; shared rows need current/pending evidence."""
        return (
            (
                "(p.profile_scope=p.identity || ':session:' || ? "
                "OR p.profile_scope=p.identity || ':isolated:' || ? "
                "OR (p.profile_scope=p.identity AND EXISTS(SELECT 1 FROM user_profile_claims c "
                "JOIN user_profile_evidence e ON e.claim_id=c.claim_id "
                "WHERE c.profile_scope=p.profile_scope AND c.profile_key=p.profile_key "
                "AND (c.claim_id=p.current_claim_id OR c.state='pending') AND e.suppressed=0 "
                "AND json_extract(e.source_context,'$.source_session_id')=?)))"
            ),
            [session_id, session_id, session_id],
        )

    @staticmethod
    def _directory_owner(scope: str, session_id: str | None) -> dict[str, str]:
        identity = scope
        if session_id:
            for marker in (":session:", ":isolated:"):
                suffix = marker + session_id
                if identity.endswith(suffix):
                    identity = identity[:-len(suffix)]
                    break
        prefix = "anamnesis:profile:"
        parts = identity[len(prefix):].split(":", 1) if identity.startswith(prefix) else []
        return {
            "identity": identity,
            "platform": parts[0] if len(parts) == 2 else "unknown",
            "sender_id": parts[1] if len(parts) == 2 else "",
        }

    async def _backfill_directory(self, connection: Any) -> None:
        async with connection.execute(
            "SELECT profile_scope, source_session_id FROM user_profiles "
            "WHERE identity IS NULL OR identity = '' GROUP BY profile_scope, source_session_id"
        ) as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            owner = self._directory_owner(row[0], row[1])
            await connection.execute(
                "UPDATE user_profiles SET identity=?, platform=?, sender_id=? "
                "WHERE profile_scope=? AND (identity IS NULL OR identity='')",
                (owner["identity"], owner["platform"], owner["sender_id"], row[0]),
            )
        await connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_profiles_identity "
            "ON user_profiles(identity, updated_at DESC)"
        )

    async def list_users_for_web(
        self, *, query: str = "", source_session_id: str | None = None,
        group_key: str | None = None, limit: int = 30, offset: int = 0,
    ) -> dict[str, Any]:
        result = {"users": [], "total": 0, "limit": limit, "offset": offset,
                  "has_more": False, "profile_enabled": self.enabled,
                  "scope_mode": self.config_manager.get("user_profile.scope_mode", "session")}
        if not await self._ensure_schema() or self.store.connection is None:
            return result
        connection = self.store.connection
        clauses, params = [], []
        if query:
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(identity LIKE ? ESCAPE '\\' OR sender_id LIKE ? ESCAPE '\\' "
                           "OR source_sender_name LIKE ? ESCAPE '\\' "
                           "OR source_group_name LIKE ? ESCAPE '\\' "
                           "OR context_sender_name LIKE ? ESCAPE '\\' "
                           "OR context_group_name LIKE ? ESCAPE '\\' "
                           "OR identity IN (SELECT identity FROM user_profile_aliases WHERE alias LIKE ? ESCAPE '\\'))")
            params.extend([f"%{escaped}%"] * 7)
        if source_session_id:
            condition, session_params = self._profile_session_condition(source_session_id)
            clauses.append(condition)
            params.extend(session_params)
        if group_key:
            condition, group_params = self._group_filter_condition(group_key)
            clauses.append(condition)
            params.extend(group_params)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        async with connection.execute(
            f"SELECT COUNT(DISTINCT identity) FROM user_profiles p{where}", params
        ) as cursor:
            result["total"] = (await cursor.fetchone())[0]
        # Name searches identify contacts. A group also scopes previews and counts.
        scope, scope_params = self._group_filter_condition(group_key) if group_key else ("1", [])
        async with connection.execute(
            f"""SELECT identity, MAX(platform) AS platform, MAX(sender_id) AS sender_id,
                MAX(updated_at) AS updated_at, COUNT(*) AS fact_count,
                SUM(suppressed=0 AND quarantined=0 AND (expires_at IS NULL OR expires_at>?)) AS active_fact_count,
                SUM(expires_at IS NOT NULL AND expires_at<=?) AS expired_fact_count,
                SUM(suppressed<>0) AS suppressed_fact_count,
                SUM(quarantined<>0) AS quarantined_fact_count,
                COUNT(DISTINCT profile_scope) AS scope_count
                FROM user_profiles p WHERE {scope} AND identity IN
                    (SELECT DISTINCT identity FROM user_profiles p{where})
                GROUP BY identity ORDER BY updated_at DESC, identity LIMIT ? OFFSET ?""",
            [time.time(), time.time(), *scope_params, *params, limit, offset],
        ) as cursor:
            users = [dict(row) for row in await cursor.fetchall()]
        if users:
            identities = [user["identity"] for user in users]
            async with connection.execute(
                f"SELECT p.* FROM user_profiles p WHERE {scope} AND identity IN ("
                + ",".join("?" for _ in identities) + ")",
                [*scope_params, *identities],
            ) as cursor:
                rows = [dict(row) for row in await cursor.fetchall()]
            facts = self._scope_profile_rows_for_group(
                await self._enrich_profile_rows(rows, include_history=False), group_key)
            counts = {identity: {"active_fact_count": 0, "expired_fact_count": 0,
                                 "suppressed_fact_count": 0, "quarantined_fact_count": 0} for identity in identities}
            by_identity = {identity: [] for identity in identities}
            now = time.time()
            for fact in facts:
                by_identity[fact["identity"]].append(fact)
                summary = counts[fact["identity"]]
                expired = fact["expires_at"] is not None and fact["expires_at"] <= now
                summary["active_fact_count"] += int(not fact["suppressed"] and not fact["quarantined"] and not expired)
                summary["expired_fact_count"] += int(expired)
                summary["suppressed_fact_count"] += int(bool(fact["suppressed"]))
                summary["quarantined_fact_count"] += int(bool(fact["quarantined"]))
            for user in users:
                user.update(counts[user["identity"]])
            placeholders = ",".join("?" for _ in identities)
            async with connection.execute(
                f"SELECT identity,alias FROM user_profile_aliases WHERE identity IN ({placeholders})", identities
            ) as cursor:
                aliases = dict(await cursor.fetchall())
            async with connection.execute(
                "SELECT p.identity,COUNT(*) FROM user_profile_claims c JOIN user_profiles p "
                "ON p.profile_scope=c.profile_scope AND p.profile_key=c.profile_key "
                f"WHERE {scope} AND p.identity IN ({placeholders}) AND c.state='pending' GROUP BY p.identity",
                [*scope_params, *identities],
            ) as cursor:
                pending_counts = dict(await cursor.fetchall())
            async with connection.execute(
                "SELECT identity,source_context FROM (SELECT p.identity,e.source_context,"
                "ROW_NUMBER() OVER(PARTITION BY p.identity ORDER BY MAX(e.created_at) DESC,e.source_context) AS rank "
                "FROM user_profile_evidence e JOIN user_profile_claims c ON c.claim_id=e.claim_id "
                "JOIN user_profiles p ON p.profile_scope=c.profile_scope AND p.profile_key=c.profile_key "
                f"WHERE p.identity IN ({placeholders}) GROUP BY p.identity,e.source_context) WHERE rank<=30", identities,
            ) as cursor:
                contexts = await cursor.fetchall()
            names = {identity: set() for identity in identities}
            for identity, context in contexts:
                name = json.loads(context).get("source_sender_name")
                if name:
                    names[identity].add(name)
            if group_key:
                # The unfiltered directory aggregates names and pending counts
                # across scopes. A selected group only reports its own evidence.
                names = {identity: set() for identity in identities}
                pending_ids = {identity: set() for identity in identities}
                async with connection.execute(
                    "SELECT p.identity,p.platform,c.claim_id,c.state,e.source_context,e.suppressed "
                    "FROM user_profiles p JOIN user_profile_claims c "
                    "ON c.profile_scope=p.profile_scope AND c.profile_key=p.profile_key "
                    "JOIN user_profile_evidence e ON e.claim_id=c.claim_id "
                    f"WHERE {scope} AND p.identity IN ({placeholders})",
                    [*scope_params, *identities],
                ) as cursor:
                    group_contexts = await cursor.fetchall()
                selected = parse_group_key(group_key)
                for identity, platform, claim_id, state, source_context, suppressed in group_contexts:
                    context = json.loads(source_context)
                    if self._source_group(context, platform) != selected:
                        continue
                    if name := context.get("source_sender_name"):
                        names[identity].add(name)
                    if state == "pending" and not suppressed:
                        pending_ids[identity].add(claim_id)
                pending_counts = {identity: len(ids) for identity, ids in pending_ids.items()}
            category_order = {name: index for index, name in enumerate(
                ("identity", "preference", "constraint", "task_preference", "status"))}
            for user in users:
                owned = by_identity[user["identity"]]
                latest = max(owned, key=lambda row: (row.get("context_updated_at") or row["updated_at"], row["updated_at"]))
                grouped = [row for row in owned if row.get("context_group_name") or row.get("source_group_name")
                           or row.get("context_group_id") or row.get("source_group_id")]
                group = max(grouped, key=lambda row: (row.get("context_group_updated_at") or row.get("context_updated_at")
                                                     or row["updated_at"], row["updated_at"])) if grouped else {}
                preview, seen = [], set()
                for row in sorted(owned, key=lambda row: (category_order.get(row["category"], 10), -row["updated_at"], row["profile_key"])):
                    if row["quarantined"] or row["suppressed"] or row["expires_at"] is not None and row["expires_at"] <= now:
                        continue
                    signature = (row["category"], row["display_label"], row["value"])
                    if signature in seen:
                        continue
                    seen.add(signature)
                    preview.append({field: row[field] for field in ("profile_key", "display_label", "category", "value")})
                    if len(preview) == 3:
                        break
                user.update(
                    sender_name=latest.get("context_sender_name") or latest.get("source_sender_name"),
                    last_session_id=latest.get("context_session_id") or latest.get("source_session_id"),
                    last_seen_at=latest.get("context_updated_at") or latest["updated_at"],
                    last_group_name=group.get("context_group_name") if group.get("context_group_id") is not None
                    else group.get("context_group_name") or group.get("source_group_name"),
                    last_group_id=group.get("context_group_id") or group.get("source_group_id"),
                    manual_alias=aliases.get(user["identity"]), pending_count=pending_counts.get(user["identity"], 0),
                    observed_names=sorted(names[user["identity"]]), fact_preview=preview,
                )
        result.update(users=users, has_more=offset + len(users) < result["total"])
        return result

    async def set_source_suppressed(self, memory_ids: list[int], suppressed: bool) -> int:
        """Tombstone facts without overwriting later corrections or deleting history."""
        ids = sorted({int(value) for value in memory_ids if int(value) > 0})
        if not ids or not await self._ensure_schema() or self.store.connection is None:
            return 0
        connection = self.store.connection
        async with self.store._write_lock:
            try:
                count = await self._change_ledger_sources(connection, ids, suppressed=suppressed)
                if suppressed:
                    await self._commit_profile_invalidation(source_ids=set(ids))
                else:
                    await connection.commit()
                return count
            except BaseException:
                await connection.rollback()
                raise

    async def reassign_source_memory(self, old_id: int, new_id: int) -> None:
        if not await self._ensure_schema() or self.store.connection is None:
            return
        async with self.store._write_lock:
            try:
                await self._change_ledger_sources(self.store.connection, [old_id], new_id=new_id)
                await self.store.connection.commit()
            except BaseException:
                await self.store.connection.rollback()
                raise
