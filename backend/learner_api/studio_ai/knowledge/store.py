"""SQL access through the existing Django connection; never configures a database."""
import json
import struct
import uuid
from django.db import connections, transaction


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


class Store:
    def __init__(self, using='enrolment'):
        self.using = using

    def atomic(self):
        return transaction.atomic(using=self.using)

    def rows(self, sql, params=()):
        with connections[self.using].cursor() as cursor:
            cursor.execute(sql, params)
            if not cursor.description:
                return []
            keys = [column[0] for column in cursor.description]
            return [dict(zip(keys, row)) for row in cursor.fetchall()]

    def one(self, sql, params=()):
        rows = self.rows(sql, params)
        return rows[0] if rows else None

    def insert_embeddings(self, profile, rows, vectors):
        """COPY exact float32 vectors instead of uploading large decimal JSON.

        Caller holds the embedding-profile lock and validates vectors inside its
        fenced transaction. PostgreSQL still enforces every FK and unique key.
        pgvector's binary value is dimension/reserved int16s, then float32 values.
        """
        if len(rows) != len(vectors):
            raise ValueError('embedding_count')
        dimensions = profile['dimensions']
        payload = bytearray(b'PGCOPY\n\xff\r\n\0' + struct.pack('!ii', 0, 0))
        for row, vector in zip(rows, vectors):
            if len(vector) != dimensions:
                raise ValueError('embedding_dimensions')
            fields = (uuid.UUID(str(row['id'])).bytes, uuid.UUID(str(profile['id'])).bytes,
                struct.pack('!i', dimensions), bytes(row['text_sha256']),
                struct.pack('!hh', dimensions, 0) + struct.pack('!'+str(dimensions)+'f', *vector),
                struct.pack('!i', row['token_count']))
            payload.extend(struct.pack('!h', len(fields)))
            for field in fields:
                payload.extend(struct.pack('!i', len(field)))
                payload.extend(field)
        payload.extend(struct.pack('!h', -1))
        with connections[self.using].cursor() as cursor:
            with cursor.copy('''COPY studio_knowledge.embeddings
                (chunk_text_id,profile_id,dimensions,input_sha256,vector,input_tokens)
                FROM STDIN WITH (FORMAT BINARY)''') as copy:
                copy.write(bytes(payload))

    def revision(self, source):
        row = self.one('SELECT studio_knowledge.source_revision(%s,%s,%s) AS value',
            [source['module_id'], source['week_id'], source.get('component_id')])
        return bytes(row['value']) if row and row['value'] is not None else None
