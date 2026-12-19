"""Database-side publication of an approved, isolated benchmark baseline."""

import hashlib
import json
import math
import re
import struct
from contextlib import contextmanager
from dataclasses import dataclass

from evaluation.benchmark_corpus import validate_benchmark_schema_name


RELATIONS = ("chunks", "chunks_backup", "documents", "metadata")
CHUNK_FIELDS = (
    "chunk_id", "content_hash", "source_path", "repo", "doc_type", "heading_path",
    "symbol", "start_line", "end_line",
)
_INDEXES = {
    "chunks_pkey", "chunks_backup_pkey", "documents_pkey", "metadata_pkey",
    "chunks_source_path_idx", "chunks_fts_gin", "chunks_fts_simple_gin",
}
_HASH = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[a-z_][a-z_0-9]{0,62}")
_COMMAND_TAG = re.compile(r"[A-Z][A-Z0-9_]*(?: [A-Z][A-Z0-9_]*)*")
_DDL_TAGS = {"CREATE SCHEMA", "CREATE TABLE", "ALTER TABLE", "CREATE INDEX", "GRANT", "REVOKE"}
_TAG_EVENTS = {"ddl_command_start", "ddl_command_end"}
_OTHER_EVENTS = {"sql_drop", "table_rewrite", "login"}

# SHA-256 of the explicitly reviewed pg_proc.prosrc UTF-8 bytes, including
# the leading LF and trailing space. Never derive this pin from a live target.
_SUPABASE_WATCH_BODY = "0d19428db507118f0e3a9451ba8aa9a7d2d7ded28c79ada5e830fa7d80ba022b"
DDL_HOOK_POLICY = "supabase-pgrst-ddl-watch-v1"
_SUPABASE_WATCH_FUNCTION = [
    "supabase_admin", "extensions", "pgrst_ddl_watch", "supabase_admin", "plpgsql",
    "", "event_trigger", "f", False, ['search_path=""'], "v", "u", False, False,
    False, _SUPABASE_WATCH_BODY,
]


class PublicationError(RuntimeError):
    """A sanitized failure suitable for CLI output."""


class PublicationVerificationError(PublicationError):
    """Report only locally defined invariant codes and aggregate counts."""

    def __init__(self, stage, destination, codes, **counts):
        self.diagnostic = {
            "stage": stage, "destination": destination, "codes": list(codes), **counts,
        }

    def __str__(self):
        return json.dumps(self.diagnostic, sort_keys=True)


def database_sqlstate(exc):
    fields = exc.args[0] if exc.args else None
    code = fields.get("C") if type(fields) is dict else None
    return code if type(code) is str and re.fullmatch(r"[0-9A-Z]{5}", code) else None


class PublicationDatabaseError(PublicationVerificationError):
    def __init__(self, operation, exc):
        super().__init__(operation, "unverified", ("database_error",), sqlstate=database_sqlstate(exc))


@contextmanager
def database_operation(operation):
    from pg8000.dbapi import DatabaseError

    try:
        yield
    except DatabaseError as exc:
        failure = PublicationDatabaseError(operation, exc)
    else:
        return
    raise failure from None


def _execute(cursor, operation, sql, *params):
    with database_operation(operation):
        cursor.execute(sql, *params)


def _execute_many(cursor, operation, sql, params):
    with database_operation(operation):
        cursor.executemany(sql, params)


def canonical_json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def digest(value) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Membership:
    documents: list
    chunks: list

    @classmethod
    def from_corpus(cls, documents, chunks):
        return cls(
            sorted([item["path"], item["repo"], item["type"]] for item in documents),
            sorted(
                [*(item[field] for field in CHUNK_FIELDS), _text_hash(item["text"])]
                for item in chunks
            ),
        )


@dataclass(frozen=True)
class Publication:
    schema: str
    publication_sha256: str
    corpus_sha256: str
    recipe_sha256: str
    required_sources: int
    membership: Membership

    def __post_init__(self):
        validate_benchmark_schema_name(self.schema)
        if (
            not _HASH.fullmatch(self.publication_sha256)
            or self.schema != "bench_" + self.publication_sha256[:16]
        ):
            raise PublicationError("Benchmark schema and publication identity differ")

    def metadata(self, active):
        return [
            1, self.publication_sha256, self.corpus_sha256, self.recipe_sha256,
            len(self.membership.documents), len(active), self.required_sources,
            digest(self.membership.documents), digest(active),
        ]


def prepare_rows(chunks, client, expected_membership):
    """Prepare and verify every embedding before entering a write transaction."""
    rows = []
    for offset in range(0, len(chunks), 32):
        batch = chunks[offset:offset + 32]
        vectors = client.embed([chunk["text"] for chunk in batch])
        if not isinstance(vectors, (list, tuple)) or len(vectors) != len(batch):
            raise PublicationError("Embedding result count does not match the frozen batch")
        for chunk, vector in zip(batch, vectors):
            wire_hash = _vector_hash(vector)
            base = [chunk[key] for key in CHUNK_FIELDS]
            text = chunk["text"]
            rows.append((
                base + [text, json.dumps(vector, allow_nan=False)],
                base + [_text_hash(text), 384, wire_hash],
            ))
    rows.sort(key=lambda item: item[0][0])
    if (
        len({row[0][0] for row in rows}) != len(rows)
        or [row[1][:-2] for row in rows] != expected_membership.chunks
    ):
        raise PublicationError("Prepared chunks do not match frozen membership")
    return rows


def _vector_hash(vector):
    if (
        not isinstance(vector, (list, tuple)) or len(vector) != 384
        or any(type(item) not in (int, float) or abs(item) > 1.000001
               or not math.isfinite(item) for item in vector)
        or abs(math.hypot(*vector) - 1.0) > 1e-6
    ):
        raise PublicationError("Invalid prepared embedding")
    # pgvector's binary representation is dimension, reserved zero, float32 values.
    return hashlib.sha256(struct.pack("!HH384f", 384, 0, *vector)).hexdigest()


def _catalog_rows(cursor, sql, params=()):
    cursor.execute(sql, params)
    return [list(row) for row in cursor.fetchall()]


def _query_rows(cursor, operation, sql, params=()):
    with database_operation(operation):
        return _catalog_rows(cursor, sql, params)


def vector_extension(cursor):
    rows = _query_rows(cursor, "inspect_vector_extension", """
        SELECT n.nspname, e.extversion
        FROM pg_catalog.pg_extension e
        JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
        WHERE e.extname = 'vector'
    """)
    if len(rows) != 1 or not _IDENTIFIER.fullmatch(rows[0][0]):
        raise PublicationError("Unable to verify the vector extension namespace")
    return rows[0]


def inspect_ddl_hooks(cursor):
    """Fingerprint currently visible hooks and reject unsafe publication sessions."""
    settings = _query_rows(cursor, "inspect_ddl_hook_settings", """
        SELECT pg_catalog.current_setting('session_replication_role'),
               pg_catalog.current_setting('event_triggers', true),
               pg_catalog.has_table_privilege(current_user, 'pg_catalog.pg_event_trigger', 'SELECT')
    """)
    if (
        len(settings) != 1 or len(settings[0]) != 3 or settings[0][0] != "origin"
        or settings[0][1] not in (None, "on") or settings[0][2] is not True
    ):
        raise PublicationError("Cannot establish DDL event-trigger visibility or session policy")
    hooks = _query_rows(cursor, "inspect_ddl_hook_inventory", """
        SELECT e.oid, e.evtname, e.evtevent, e.evtowner, e.evtfoid, e.evtenabled,
               e.evttags, pg_catalog.pg_get_userbyid(e.evtowner), n.nspname,
               p.proname, pg_catalog.pg_get_userbyid(p.proowner), l.lanname,
               pg_catalog.pg_get_function_identity_arguments(p.oid),
               pg_catalog.pg_get_function_result(p.oid), p.prokind, p.prosecdef,
               p.proconfig, p.provolatile, p.proparallel, p.proisstrict, p.proleakproof,
               p.proretset, pg_catalog.encode(pg_catalog.sha256(
                   pg_catalog.convert_to(p.prosrc, 'UTF8')), 'hex')
        FROM pg_catalog.pg_event_trigger e
        JOIN pg_catalog.pg_proc p ON p.oid = e.evtfoid
        JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
        JOIN pg_catalog.pg_language l ON l.oid = p.prolang
        ORDER BY e.oid
    """)
    relevant_enabled = 0
    recognized = []
    seen_oids = set()
    for row in hooks:
        if len(row) != 23:
            raise PublicationError("Malformed DDL event-trigger inventory")
        oid, name, event, owner_oid, function_oid, enabled, tags = row[:7]
        if (
            any(type(value) is not int or value <= 0 for value in (oid, owner_oid, function_oid))
            or oid in seen_oids
            or not isinstance(name, str) or not name
            or event not in _TAG_EVENTS | _OTHER_EVENTS
            or enabled not in ("D", "O", "R", "A")
            or (tags is not None and (
                not isinstance(tags, (list, tuple)) or not tags
                or any(not isinstance(tag, str) or not _COMMAND_TAG.fullmatch(tag) for tag in tags)
            ))
        ):
            raise PublicationError("Ambiguous DDL event-trigger evidence")
        seen_oids.add(oid)
        if tags is not None:
            row[6] = sorted(tags)
        # Origin sessions fire O and A hooks. This loader never drops or rewrites
        # tables and cannot retroactively guard login hooks.
        if (
            enabled in ("O", "A") and event in _TAG_EVENTS
            and (tags is None or _DDL_TAGS.intersection(tags))
        ):
            if (name == "pgrst_ddl_watch" and event == "ddl_command_end"
                    and enabled == "O" and tags is None and row[7:] == _SUPABASE_WATCH_FUNCTION):
                recognized.append(name)
            else:
                relevant_enabled += 1
    return {
        "fingerprint": digest([settings, hooks]),
        "policy": DDL_HOOK_POLICY,
        "recognized": recognized,
        "relevant_enabled": relevant_enabled,
    }


def require_safe_ddl_hooks(cursor, expected):
    actual = inspect_ddl_hooks(cursor)
    if actual != expected:
        raise PublicationError("DDL event-trigger inventory changed after review")
    if actual["relevant_enabled"]:
        raise PublicationError("Enabled DDL event hooks block benchmark schema creation")


def _state(kind, vector, relations, evidence, *, documents=(), chunks=(), conflicts=(),
           conflicting_documents=(), conflicting_chunks=()):
    return {
        "kind": kind,
        "vector_extension": vector,
        "relations": relations,
        "fingerprint": digest(evidence),
        "matching_documents": list(documents),
        "matching_chunks": list(chunks),
        "conflicting_documents": list(conflicting_documents),
        "conflicting_chunks": list(conflicting_chunks),
        "conflicts": list(conflicts),
    }


def inspect_destination(cursor, publication, *, lock_existing=False, allow_reader=False):
    schema = publication.schema
    vector = vector_extension(cursor)
    namespaces = _query_rows(cursor, "inspect_destination_schema", """
        SELECT n.oid, n.nspowner, n.nspowner = (
            SELECT oid FROM pg_catalog.pg_roles
            WHERE rolname = CASE WHEN %s::boolean THEN 'eih_publisher' ELSE current_user::text END
        ), NOT EXISTS (
            SELECT FROM pg_catalog.aclexplode(
                coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a WHERE a.grantee <> n.nspowner
        )
        FROM pg_catalog.pg_namespace n WHERE n.nspname = %s
    """, (allow_reader, schema))
    if not namespaces:
        return _state("absent", vector, [], ["absent", vector])

    namespace_oid, owner, owned, owner_only = namespaces[0]
    catalog = _relation_catalog(cursor, namespace_oid, owner)
    relations = sorted(row[0] for row in catalog if row[0] in RELATIONS)
    evidence = [vector, namespaces, catalog]
    catalog_conflicts = []
    if not owned:
        catalog_conflicts.append("namespace_owner_mismatch")
    reader_acl = _reader_acl_safe(cursor, namespace_oid, owner) if allow_reader else False
    evidence.append(["isolated_reader_acl", reader_acl])
    if allow_reader and not reader_acl:
        catalog_conflicts.append("isolated_reader_acl_mismatch")
    if not owner_only and not reader_acl:
        catalog_conflicts.append("namespace_acl_not_owner_only")
    relation_set_matches = (
        relations == list(RELATIONS)
        and {row[0] for row in catalog if row[1] == "i"} == _INDEXES
        and all((row[1] == "r" and row[0] in RELATIONS)
                or (row[1] == "i" and row[0] in _INDEXES) for row in catalog)
    )
    if not relation_set_matches:
        catalog_conflicts.append("relation_or_index_set_mismatch")
    if any(not row[4] for row in catalog):
        catalog_conflicts.append("relation_owner_mismatch")
    if any(not row[5] for row in catalog):
        catalog_conflicts.append("relation_properties_unsafe")
    if any(not row[6] for row in catalog) and not reader_acl:
        catalog_conflicts.append("relation_acl_not_owner_only")
    if any(not row[7] for row in catalog):
        catalog_conflicts.append("index_not_valid_or_ready")
    if relation_set_matches and not _safe_indexes(catalog):
        catalog_conflicts.append("index_signature_mismatch")
    if catalog_conflicts:
        return _state("conflict", vector, relations, evidence, conflicts=catalog_conflicts)
    if lock_existing:
        names = ", ".join(f"ONLY {schema}.{name}" for name in RELATIONS)
        _execute(cursor, "lock_existing_relations", f"LOCK TABLE {names} IN SHARE MODE")
        # Lock acquisition may have waited for another transaction; verify again.
        return inspect_destination(cursor, publication, allow_reader=allow_reader)

    layout = _relation_layout(cursor, namespace_oid)
    evidence.append(layout)
    if layout != _expected_layout(vector[0]):
        codes = []
        if [row[:-1] for row in layout] != [row[:-1] for row in _expected_layout(vector[0])]:
            codes.append("column_layout_mismatch")
        if any(not row[-1] for row in layout):
            codes.append("column_acl_not_owner_only")
        return _state("conflict", vector, relations, evidence, conflicts=codes)
    constraints = _constraints(cursor, namespace_oid)
    evidence.append(constraints)
    if not _valid_constraints(constraints, schema):
        return _state("conflict", vector, relations, evidence, conflicts=("constraint_set_mismatch",))
    exposed_roles = (_unexpected_effective_roles(cursor, namespace_oid, owner, allow_reader=True)
                     if allow_reader else _unexpected_effective_roles(cursor, namespace_oid, owner))
    evidence.append(exposed_roles)
    if exposed_roles:
        return _state("conflict", vector, relations, evidence, conflicts=("unauthorized_effective_object_access",))

    metadata = _query_rows(cursor, "inspect_publication_metadata", f"""
        SELECT format_version, publication_sha256, corpus_sha256, recipe_sha256,
               document_count, chunk_count, required_sources, documents_sha256, chunks_sha256
        FROM {schema}.metadata ORDER BY singleton LIMIT 2
    """)
    evidence.append(metadata)
    if len(metadata) != 1:
        return _state("conflict", vector, relations, evidence, conflicts=("publication_metadata_row_count_mismatch",))
    if metadata[0][1:4] != [publication.publication_sha256, publication.corpus_sha256, publication.recipe_sha256]:
        return _state("conflict", vector, relations, evidence, conflicts=("publication_metadata_identity_mismatch",))

    membership = publication.membership
    documents = sorted(_query_rows(cursor, "inspect_document_membership", f"""
        SELECT source_path, repo, doc_type FROM {schema}.documents
        ORDER BY source_path COLLATE "C" LIMIT %s
    """, (len(membership.documents) + 1,)))
    active = _read_chunks(cursor, schema, "chunks", vector[0], len(membership.chunks))
    backup = _read_chunks(cursor, schema, "chunks_backup", vector[0], len(membership.chunks))
    evidence.extend([documents, active, backup])
    expected_documents = {tuple(row) for row in membership.documents}
    expected_chunks = {tuple(row) for row in membership.chunks}
    document_keys = {row[0] for row in expected_documents}
    chunk_keys = {row[0] for row in expected_chunks}
    matched_documents = sorted({row[0] for row in documents if tuple(row) in expected_documents})
    matched_chunks = sorted(
        {row[0] for row in active if tuple(row[:-2]) in expected_chunks and _valid_stored_vector(row)}
    )
    conflicts = []
    if documents != membership.documents:
        conflicts.append("document_membership_mismatch")
    for name, rows in (("active", active), ("backup", backup)):
        if [row[:-2] for row in rows] != membership.chunks:
            conflicts.append(f"{name}_membership_mismatch")
        if not all(_valid_stored_vector(row) for row in rows):
            conflicts.append(f"{name}_vector_or_fts_invalid")
    if [row[-2:] for row in active] != [row[-2:] for row in backup]:
        conflicts.append("backup_vector_hash_mismatch")
    expected_metadata = publication.metadata(active)
    if metadata[0][:7] != expected_metadata[:7]:
        conflicts.append("publication_metadata_format_or_count_mismatch")
    if metadata[0][7:] != expected_metadata[7:]:
        conflicts.append("publication_metadata_digest_mismatch")
    return _state(
        "conflict" if conflicts else "complete", vector, relations, evidence,
        documents=matched_documents, chunks=matched_chunks, conflicts=conflicts,
        conflicting_documents=sorted({row[0] for row in documents} & document_keys
                                     - set(matched_documents)),
        conflicting_chunks=sorted({row[0] for row in active} & chunk_keys - set(matched_chunks)),
    )


def _valid_stored_vector(row):
    return row[-2] == 384 and isinstance(row[-1], str) and _HASH.fullmatch(row[-1])


def _constraints(cursor, namespace_oid):
    return _query_rows(cursor, "inspect_constraints", """
        SELECT rel.relname, con.contype, con.conkey::text, ref_ns.nspname, ref.relname,
               con.confkey::text,
               con.convalidated
                   AND coalesce((pg_catalog.to_jsonb(con)->>'conenforced')::boolean, true)
                   AND (con.contype <> 'f' OR (
                       SELECT count(*) = 4 AND bool_and(t.tgisinternal AND t.tgenabled IN ('O', 'A'))
                       FROM pg_catalog.pg_trigger t
                       WHERE t.tgconstraint = con.oid AND t.tgrelid IN (con.conrelid, con.confrelid)
                   )),
               con.condeferrable, con.condeferred,
               con.confupdtype, con.confdeltype, con.confmatchtype,
               pg_catalog.pg_get_expr(con.conbin, con.conrelid),
               con.conislocal AND con.coninhcount = 0
                   AND con.conparentid = 0 AND (con.contype <> 'c' OR NOT con.connoinherit)
        FROM pg_catalog.pg_constraint con
        JOIN pg_catalog.pg_class rel ON rel.oid = con.conrelid
        LEFT JOIN pg_catalog.pg_class ref ON ref.oid = con.confrelid
        LEFT JOIN pg_catalog.pg_namespace ref_ns ON ref_ns.oid = ref.relnamespace
        WHERE rel.relnamespace = %s::oid ORDER BY rel.relname COLLATE "C", con.contype, con.oid
    """, (namespace_oid,))


def _valid_constraints(rows, schema):
    expected = {
        (relation, "p", "{1}", None, None, None, True, False, False, " ", " ", " ", None, True)
        for relation in RELATIONS
    }
    expected.update(
        (relation, "f", "{3}", schema, "documents", "{1}", True, False, False,
         "a", "a", "s", None, True)
        for relation in ("chunks", "chunks_backup")
    )
    expected.add((
        "metadata", "c", "{1}", None, None, None, True, False, False,
        " ", " ", " ", "singleton", True,
    ))
    # PostgreSQL uses zero bytes for action codes on non-FK constraints. Accept
    # the equivalent empty or space representation returned by a driver.
    normalized = []
    for source_row in rows:
        row = list(source_row)
        if len(row) != 14:
            return False
        if row[1] != "f":
            row[9:12] = [" " if value in ("", "\0", " ") else value for value in row[9:12]]
        normalized.append(tuple(row))
    return len(normalized) == len(expected) and set(normalized) == expected


def require_strict_role_capabilities(cursor):
    """Reject disallowed owner or broad role access even when no schema exists."""
    rows = _query_rows(cursor, "inspect_role_capabilities", """
        WITH capability_flags AS (
            SELECT (
                       pg_catalog.pg_has_role(r.oid, o.oid, 'USAGE')
                       OR pg_catalog.pg_has_role(r.oid, o.oid, 'SET')
                   ) AS owner_access,
                   EXISTS (
                       SELECT FROM pg_catalog.pg_roles b
                       WHERE b.rolname = 'pg_read_all_data'
                         AND (pg_catalog.pg_has_role(r.oid, b.oid, 'USAGE')
                              OR pg_catalog.pg_has_role(r.oid, b.oid, 'SET'))
                   ) AS broad_read,
                   EXISTS (
                       SELECT FROM pg_catalog.pg_roles b
                       WHERE b.rolname = 'pg_write_all_data'
                         AND (pg_catalog.pg_has_role(r.oid, b.oid, 'USAGE')
                              OR pg_catalog.pg_has_role(r.oid, b.oid, 'SET'))
                   ) AS broad_write
            FROM pg_catalog.pg_roles r
            CROSS JOIN pg_catalog.pg_roles o
            WHERE o.rolname = current_user AND NOT r.rolsuper AND r.oid <> o.oid
              AND NOT (r.oid < 16384 AND NOT r.rolcanlogin
                       AND r.rolname IN ('pg_read_all_data', 'pg_write_all_data'))
        )
        SELECT count(*) FILTER (WHERE owner_access),
               count(*) FILTER (WHERE broad_read),
               count(*) FILTER (WHERE broad_write)
        FROM capability_flags
    """)
    if len(rows) != 1 or len(rows[0]) != 3 or any(type(n) is not int or n < 0 for n in rows[0]):
        raise PublicationVerificationError(
            "role_capabilities", "not_inspected", ("role_capability_evidence_invalid",),
        )
    labels = ("unauthorized_owner_access", "unauthorized_effective_read", "unauthorized_effective_write")
    conflicts = {label: n for label, n in zip(labels, rows[0]) if n}
    if conflicts:
        raise PublicationVerificationError(
            "role_capabilities", "not_inspected", conflicts, role_counts=conflicts,
        )
    return True


def _reader_acl_safe(cursor, namespace_oid, owner):
    rows = _query_rows(cursor, "inspect_reader_acl", """
        SELECT r.oid, pg_catalog.has_schema_privilege(r.oid, %s::oid, 'USAGE'),
               pg_catalog.has_schema_privilege(r.oid, %s::oid, 'CREATE'),
               NOT EXISTS (
                   SELECT FROM pg_catalog.aclexplode(
                       coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
                   ) a WHERE a.grantee <> n.nspowner
                     AND NOT (a.grantee = r.oid AND a.privilege_type = 'USAGE'
                              AND NOT a.is_grantable)
               ),
               (SELECT count(*) FROM pg_catalog.pg_class c
                WHERE c.relnamespace = %s::oid AND c.relkind = 'r'
                  AND pg_catalog.has_table_privilege(r.oid, c.oid, 'SELECT')),
               (SELECT count(*) FROM pg_catalog.pg_class c
                WHERE c.relnamespace = %s::oid AND c.relkind = 'r'
                  AND EXISTS (SELECT FROM pg_catalog.aclexplode(
                      coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))) a
                      WHERE a.grantee <> c.relowner
                        AND NOT (a.grantee = r.oid AND a.privilege_type = 'SELECT'
                                 AND NOT a.is_grantable)))
        FROM pg_catalog.pg_roles r CROSS JOIN pg_catalog.pg_namespace n
        WHERE r.rolname = 'eih_reader' AND n.oid = %s::oid
    """, (namespace_oid, namespace_oid, namespace_oid, namespace_oid, namespace_oid))
    if len(rows) != 1 or len(rows[0]) != 6:
        return False
    reader_oid, usage, create, schema_acl, table_select_count, table_acl_conflicts = rows[0]
    relation_count = _query_rows(cursor, "count_reader_acl_relations", """
        SELECT count(*) FROM pg_catalog.pg_class
        WHERE relnamespace = %s::oid AND relkind = 'r'
    """, (namespace_oid,))
    return bool(
        type(reader_oid) is int and usage is True and create is False
        and schema_acl is True and type(table_select_count) is int and table_select_count == 4
        and type(table_acl_conflicts) is int and table_acl_conflicts == 0
        and len(relation_count) == 1 and len(relation_count[0]) == 1
        and type(relation_count[0][0]) is int and relation_count[0][0] == len(RELATIONS)
    )


def _unexpected_effective_roles(cursor, namespace_oid, owner, *, allow_reader=False):
    # Include NOLOGIN application/group roles. The built-in broad-access roles
    # themselves are capabilities; a non-owner principal who can assume one
    # is rejected even when their current session does not inherit it.
    return _query_rows(cursor, "inspect_effective_roles", """
        SELECT r.oid
        FROM pg_catalog.pg_roles r
        WHERE NOT r.rolsuper AND r.oid <> %s::oid
          AND (%s::boolean IS FALSE OR r.rolname <> 'eih_reader')
          AND NOT (r.oid < 16384 AND NOT r.rolcanlogin
                   AND r.rolname IN ('pg_read_all_data', 'pg_write_all_data'))
          AND (
              pg_catalog.pg_has_role(r.oid, %s::oid, 'USAGE')
              OR pg_catalog.pg_has_role(r.oid, %s::oid, 'SET')
              OR (%s::boolean AND (
                  pg_catalog.pg_has_role(r.oid, (SELECT oid FROM pg_catalog.pg_roles
                                                 WHERE rolname = 'eih_reader'), 'USAGE')
                  OR pg_catalog.pg_has_role(r.oid, (SELECT oid FROM pg_catalog.pg_roles
                                                    WHERE rolname = 'eih_reader'), 'SET')
              ))
              OR EXISTS (
                  SELECT FROM pg_catalog.pg_roles b
                  WHERE b.rolname IN ('pg_read_all_data', 'pg_write_all_data')
                    AND (pg_catalog.pg_has_role(r.oid, b.oid, 'USAGE')
                         OR pg_catalog.pg_has_role(r.oid, b.oid, 'SET'))
              )
              OR pg_catalog.has_schema_privilege(r.oid, %s::oid, 'USAGE,CREATE')
              OR EXISTS (
                  SELECT FROM pg_catalog.pg_class c
                  WHERE c.relnamespace = %s::oid AND c.relkind = 'r'
                    AND (
                        pg_catalog.has_table_privilege(
                            r.oid, c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
                        )
                        OR pg_catalog.has_any_column_privilege(
                            r.oid, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES'
                        )
                    )
              )
          )
        ORDER BY r.oid
    """, (owner, allow_reader, owner, owner, allow_reader, namespace_oid, namespace_oid))


def _relation_catalog(cursor, namespace_oid, owner):
    return _query_rows(cursor, "inspect_relation_catalog", """
        SELECT c.relname, c.relkind, c.oid, c.relfilenode, c.relowner = %s::oid,
               c.relpersistence = 'p' AND NOT c.relispartition AND NOT c.relrowsecurity
                   AND NOT c.relhasrules AND NOT c.relhassubclass
                   AND NOT EXISTS (SELECT FROM pg_catalog.pg_inherits i
                                   WHERE i.inhrelid = c.oid)
                   AND NOT EXISTS (SELECT FROM pg_catalog.pg_trigger t
                                   WHERE t.tgrelid = c.oid AND NOT t.tgisinternal),
               NOT EXISTS (SELECT FROM pg_catalog.aclexplode(
                   coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))
               ) a WHERE a.grantee <> c.relowner),
               coalesce(i.indisvalid AND i.indisready, c.relkind <> 'i'),
               i.indrelid, i.indisprimary, am.amname, i.indkey::text,
               i.indisunique, i.indpred IS NULL AND i.indexprs IS NULL
        FROM pg_catalog.pg_class c
        LEFT JOIN pg_catalog.pg_index i ON i.indexrelid = c.oid
        LEFT JOIN pg_catalog.pg_am am ON am.oid = c.relam
        WHERE c.relnamespace = %s::oid ORDER BY c.relname COLLATE "C"
    """, (owner, namespace_oid))


def _safe_indexes(catalog):
    table_ids = {row[0]: row[2] for row in catalog if row[1] == "r"}
    signatures = {
        "chunks_pkey": ("chunks", True, "btree", "1"),
        "chunks_backup_pkey": ("chunks_backup", True, "btree", "1"),
        "documents_pkey": ("documents", True, "btree", "1"),
        "metadata_pkey": ("metadata", True, "btree", "1"),
        "chunks_source_path_idx": ("chunks", False, "btree", "3"),
        "chunks_fts_gin": ("chunks", False, "gin", "12"),
        "chunks_fts_simple_gin": ("chunks", False, "gin", "13"),
    }
    for row in catalog:
        if row[1] == "i":
            table, primary, method, columns = signatures[row[0]]
            if row[8:] != [table_ids[table], primary, method, columns, primary, True]:
                return False
    return True


def _relation_layout(cursor, namespace_oid):
    return _query_rows(cursor, "inspect_relation_layout", """
        SELECT c.relname, a.attname, n.nspname, t.typname, a.atttypmod,
               a.attnotnull, a.attgenerated,
               NOT EXISTS (SELECT FROM pg_catalog.aclexplode(a.attacl) x
                           WHERE x.grantee <> c.relowner)
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
        JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
        JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace
        WHERE c.relnamespace = %s::oid AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY c.relname COLLATE "C", a.attnum
    """, (namespace_oid,))


def _expected_layout(vector_schema):
    chunk_fields = [
        (name, "int4" if name in ("start_line", "end_line") else "text",
         name not in ("heading_path", "symbol", "start_line", "end_line"))
        for name in CHUNK_FIELDS
    ] + [("text", "text", True), ("embedding", "vector", True)]
    document_fields = [(name, "text", True) for name in ("source_path", "repo", "doc_type")]
    metadata_fields = [("singleton", "bool", True)] + [
        (name, kind, True) for name, kind in (
            ("format_version", "int4"), ("publication_sha256", "text"),
            ("corpus_sha256", "text"), ("recipe_sha256", "text"), ("document_count", "int4"),
            ("chunk_count", "int4"), ("required_sources", "int4"),
            ("documents_sha256", "text"), ("chunks_sha256", "text"),
        )
    ]
    result = []
    for relation, columns in (
        ("chunks", chunk_fields), ("chunks_backup", chunk_fields),
        ("documents", document_fields), ("metadata", metadata_fields),
    ):
        for name, kind, nonnull in columns:
            namespace, modifier = (vector_schema, 384) if kind == "vector" else ("pg_catalog", -1)
            result.append([relation, name, namespace, kind, modifier, nonnull, "", True])
        if relation in ("chunks", "chunks_backup"):
            result.extend(
                [relation, name, "pg_catalog", "tsvector", -1, False, "s", True]
                for name in ("fts", "fts_simple")
            )
    return result


def _read_chunks(cursor, schema, relation, vector_schema, count):
    fields = ", ".join(CHUNK_FIELDS)
    checks = " AND ".join(
        f"{name} IS NOT DISTINCT FROM ({_fts_expression(dictionary)})"
        for name, dictionary in (("fts", "english"), ("fts_simple", "simple"))
    )
    operation = "inspect_active_chunks" if relation == "chunks" else "inspect_backup_chunks"
    rows = _query_rows(cursor, operation, f"""
        SELECT {fields}, pg_catalog.encode(pg_catalog.sha256(
            pg_catalog.convert_to(text, 'UTF8')), 'hex'),
            "{vector_schema}".vector_dims(embedding),
            pg_catalog.encode(pg_catalog.sha256("{vector_schema}".vector_send(embedding)), 'hex'),
            ({checks}) AND "{vector_schema}".vector_norm(embedding) BETWEEN 0.999999 AND 1.000001
        FROM {schema}.{relation} ORDER BY chunk_id COLLATE "C" LIMIT %s
    """, (count + 1,))
    for row in rows:
        if row.pop() is not True:
            row[-1] = None
    return sorted(rows, key=lambda row: row[0])


def acquire_publication_lock(cursor, publication):
    key = int.from_bytes(bytes.fromhex(publication.publication_sha256[:16]), "big", signed=True)
    with database_operation("acquire_publication_lock"):
        cursor.execute("SELECT pg_catalog.pg_try_advisory_xact_lock(%s::bigint)", (key,))
        row = cursor.fetchone()
    if not isinstance(row, (list, tuple)) or len(row) != 1 or row[0] is not True:
        raise PublicationError("Another publication holds the benchmark lock")


def verify_expected_embeddings(cursor, publication, prepared, vector_schema):
    expected = [row[1] for row in prepared]
    for relation in ("chunks", "chunks_backup"):
        if _read_chunks(cursor, publication.schema, relation, vector_schema, len(expected)) != expected:
            raise PublicationError("Persisted embeddings differ from independently prepared vectors")


def publish_absent(cursor, publication, prepared, vector_schema, *, ddl_hooks, allow_reader=False):
    schema = publication.schema
    if not _IDENTIFIER.fullmatch(vector_schema):
        raise PublicationError("Invalid vector extension namespace")
    vector = f'"{vector_schema}".vector'
    require_safe_ddl_hooks(cursor, ddl_hooks)
    _execute(cursor, "create_schema", f"CREATE SCHEMA {schema}")
    _execute(cursor, "revoke_public_schema_access", f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC")
    _execute(cursor, "create_documents", f"""
        CREATE TABLE {schema}.documents (
            source_path text PRIMARY KEY, repo text NOT NULL, doc_type text NOT NULL
        )
    """)
    chunk_definition = f"""
        chunk_id text PRIMARY KEY, content_hash text NOT NULL,
        source_path text NOT NULL REFERENCES {schema}.documents(source_path),
        repo text NOT NULL, doc_type text NOT NULL, heading_path text, symbol text,
        start_line integer, end_line integer, text text NOT NULL, embedding {vector}(384) NOT NULL
    """
    fts = ", ".join(
        f"{name} tsvector GENERATED ALWAYS AS ({_fts_expression(dictionary)}) STORED"
        for name, dictionary in (("fts", "english"), ("fts_simple", "simple"))
    )
    _execute(cursor, "create_chunks", f"CREATE TABLE {schema}.chunks ({chunk_definition}, {fts})")
    _execute(cursor, "create_backup_chunks", f"CREATE TABLE {schema}.chunks_backup ({chunk_definition}, {fts})")
    _execute(cursor, "create_metadata", f"""
        CREATE TABLE {schema}.metadata (
            singleton boolean PRIMARY KEY CHECK (singleton), format_version integer NOT NULL,
            publication_sha256 text NOT NULL, corpus_sha256 text NOT NULL, recipe_sha256 text NOT NULL,
            document_count integer NOT NULL, chunk_count integer NOT NULL, required_sources integer NOT NULL,
            documents_sha256 text NOT NULL, chunks_sha256 text NOT NULL
        )
    """)
    _execute(cursor, "create_source_index", f"CREATE INDEX chunks_source_path_idx ON {schema}.chunks (source_path)")
    _execute(cursor, "create_english_fts_index", f"CREATE INDEX chunks_fts_gin ON {schema}.chunks USING gin (fts)")
    _execute(cursor, "create_simple_fts_index", f"CREATE INDEX chunks_fts_simple_gin ON {schema}.chunks USING gin (fts_simple)")
    tables = ", ".join(f"{schema}.{relation}" for relation in RELATIONS)
    _execute(cursor, "revoke_public_table_access", f"REVOKE ALL ON TABLE {tables} FROM PUBLIC")

    _execute_many(cursor, "insert_documents",
        f"INSERT INTO {schema}.documents (source_path, repo, doc_type) VALUES (%s, %s, %s)",
        publication.membership.documents,
    )
    columns = ", ".join((*CHUNK_FIELDS, "text", "embedding"))
    placeholders = ", ".join(["%s"] * (len(CHUNK_FIELDS) + 1) + [f"%s::{vector}"])
    _execute_many(cursor, "insert_chunks",
        f"INSERT INTO {schema}.chunks ({columns}) VALUES ({placeholders})",
        [row[0] for row in prepared],
    )
    _execute(cursor, "copy_backup_chunks",
        f"INSERT INTO {schema}.chunks_backup ({columns}) SELECT {columns} FROM {schema}.chunks"
    )
    active = _read_chunks(cursor, schema, "chunks", vector_schema, len(prepared))
    if active != [row[1] for row in prepared]:
        raise PublicationVerificationError(
            "prepared_active_rows", "unverified", ("prepared_active_rows_mismatch",),
            expected_count=len(prepared), observed_count=len(active),
        )
    _execute(cursor, "insert_metadata", f"""
        INSERT INTO {schema}.metadata (
            singleton, format_version, publication_sha256, corpus_sha256, recipe_sha256,
            document_count, chunk_count, required_sources, documents_sha256, chunks_sha256
        ) VALUES (true, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, publication.metadata(active))
    state = inspect_destination(cursor, publication)
    if state["kind"] != "complete":
        raise PublicationVerificationError(
            "post_insert_verification", state["kind"],
            state["conflicts"] or ("destination_absent",),
            matched_documents=len(state["matching_documents"]),
            matched_chunks=len(state["matching_chunks"]),
        )
    if allow_reader:
        _execute(cursor, "grant_reader_schema_usage", f"GRANT USAGE ON SCHEMA {schema} TO eih_reader")
        _execute(cursor, "grant_reader_table_select", f"GRANT SELECT ON TABLE {tables} TO eih_reader")
        reader_state = inspect_destination(cursor, publication, allow_reader=True)
        if reader_state["kind"] != "complete":
            raise PublicationVerificationError(
                "reader_grant_verification", reader_state["kind"],
                reader_state["conflicts"] or ("reader_access_not_verified",),
                matched_documents=len(reader_state["matching_documents"]),
                matched_chunks=len(reader_state["matching_chunks"]),
            )


def _fts_expression(dictionary):
    return " || ".join(
        f"setweight(to_tsvector('pg_catalog.{dictionary}'::regconfig, "
        f"coalesce({column}, '')), '{weight}')"
        for column, weight in (
            ("repo", "A"), ("source_path", "A"), ("heading_path", "B"),
            ("symbol", "B"), ("text", "C"),
        )
    )
