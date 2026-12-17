"""Finding tables and columns that may or may not exist in the connected database, and quoting their names safely."""


LEARNER_EVIDENCE_FILES_RELATION_CANDIDATES = (
    '"Learner"."evidence_files"',
    '"learner"."evidence_files"',
)


def find_existing_relation(connection, relation_candidates: tuple[str, ...]) -> str | None:
    with connection.cursor() as cursor:
        for relation in relation_candidates:
            cursor.execute("select to_regclass(%s)", [relation])
            result = cursor.fetchone()
            if result and result[0]:
                return relation
    return None


def relation_schema_and_table(relation: str) -> tuple[str, str]:
    parts = [part.strip('"') for part in relation.split(".")]
    if len(parts) != 2:
        raise ValueError(f"Expected a schema-qualified relation, got {relation}")
    return parts[0], parts[1]


def quote_sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def relation_columns(connection, relation: str) -> dict[str, str]:
    schema, table = relation_schema_and_table(relation)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            select column_name
            from information_schema.columns
            where table_schema = %s and table_name = %s
            """,
            [schema, table],
        )
        return {str(row[0]).lower(): str(row[0]) for row in cursor.fetchall()}


def first_existing_column(columns: dict[str, str], *candidates: str) -> str | None:
    for candidate in candidates:
        match = columns.get(candidate.lower())
        if match:
            return match
    return None
