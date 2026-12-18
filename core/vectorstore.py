"""Where the RAG chunks live: one interface, two backends.

  ChromaStore    files in .chroma/        (steps 5-9, on the host)
  PgVectorStore  a Postgres table + pgvector (the Astro sidecar)

Both answer the same question: "which stored chunks are closest in meaning to this vector?".
Chunking and embedding are not their business (see core/rag.py); they only store and search vectors.

Only PgVectorStore can be updated incrementally (`sync`): it keeps a hash of every chunk, so a
re-run embeds only what is new or changed and deletes what disappeared. Chroma is rebuilt from
scratch by step 5b.
"""

import hashlib
import os
import re
import time

from core import llm


def content_hash(text: str) -> str:
    """A short fingerprint of a chunk's text. Same text -> same hash -> no need to embed it again."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def table_name() -> str:
    """One table per embedding model: vectors from different models live in different spaces and must
    never be compared. Changing EMBED_MODEL therefore creates a fresh, empty table."""
    return "fhir_spec__" + re.sub(r"[^a-z0-9]+", "_", llm.EMBED_MODEL.lower()).strip("_")


class ChromaStore:
    def query(self, vector: list[float], k: int) -> list[dict]:
        from core import rag  # lazy: rag imports this module

        r = rag.get_collection().query(query_embeddings=[vector], n_results=k)
        return [
            {"id": i, "text": doc, "distance": dist, **meta}
            for i, doc, dist, meta in zip(r["ids"][0], r["documents"][0], r["distances"][0], r["metadatas"][0])
        ]

    def count(self) -> int:
        from core import rag

        return rag.get_collection().count()


class PgVectorStore:
    """Connection settings come from the env vars Astro injects for a `postgres` knowledge entry."""

    def __init__(self, table: str | None = None):
        self.table = table or table_name()

    @staticmethod
    def _connect(wait_s: float = 0):
        """Open a connection, retrying for `wait_s` seconds (a sidecar may still be starting)."""
        import psycopg

        params = dict(
            host=os.environ["POSTGRES_HOST"],
            port=int(os.environ.get("POSTGRES_PORT", "5432")),
            user=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            dbname=os.environ["POSTGRES_DB"],
            connect_timeout=5,
            autocommit=True,
        )
        deadline = time.time() + wait_s
        while True:
            try:
                return psycopg.connect(**params)
            except psycopg.OperationalError:
                if time.time() >= deadline:
                    raise
                time.sleep(3)

    def _ident(self):
        from psycopg import sql

        return sql.Identifier(self.table)

    def ensure(self, dim: int, conn) -> None:
        """Create the extension, the table and the index if they are missing (idempotent)."""
        from psycopg import sql

        conn.execute("create extension if not exists vector")
        conn.execute(
            sql.SQL(
                "create table if not exists {t} (id text primary key, content text not null, source text not null, "
                "title text not null, section text not null, content_hash text not null, "
                "embedding vector({d}) not null)"
            ).format(t=self._ident(), d=sql.Literal(dim))
        )
        # HNSW = approximate nearest neighbours. With ~550 rows an exact scan would do; the index is here
        # because it is what a real corpus needs, and it uses the same cosine distance as Chroma.
        conn.execute(
            sql.SQL("create index if not exists {i} on {t} using hnsw (embedding vector_cosine_ops)").format(
                i=sql.Identifier(self.table + "_hnsw"), t=self._ident()
            )
        )

    def hashes(self, conn) -> dict[str, str]:
        import psycopg
        from psycopg import sql

        try:
            rows = conn.execute(sql.SQL("select id, content_hash from {t}").format(t=self._ident())).fetchall()
        except psycopg.errors.UndefinedTable:
            return {}
        return dict(rows)

    def sync(self, chunks: list[dict], embed_docs, batch: int = 32, progress=print, wait_s: float = 90) -> dict:
        """Make the table match `chunks`, embedding only what changed. Returns counts."""
        from psycopg import sql

        seen: set[str] = set()
        chunks = [c for c in chunks if not (c["id"] in seen or seen.add(c["id"]))]
        for c in chunks:
            c["hash"] = content_hash(c["text"])

        with self._connect(wait_s) as conn:
            have = self.hashes(conn)
            todo = [c for c in chunks if have.get(c["id"]) != c["hash"]]
            added = sum(1 for c in todo if c["id"] not in have)
            gone = [i for i in have if i not in seen]

            for i in range(0, len(todo), batch):
                part = todo[i : i + batch]
                vectors = embed_docs([c["text"] for c in part])
                if i == 0:
                    self.ensure(len(vectors[0]), conn)
                for c, v in zip(part, vectors):
                    conn.execute(
                        sql.SQL(
                            "insert into {t} (id, content, source, title, section, content_hash, embedding) "
                            "values (%s, %s, %s, %s, %s, %s, %s::vector) "
                            "on conflict (id) do update set content = excluded.content, source = excluded.source, "
                            "title = excluded.title, section = excluded.section, "
                            "content_hash = excluded.content_hash, embedding = excluded.embedding"
                        ).format(t=self._ident()),
                        (c["id"], c["text"], c["meta"]["source"], c["meta"]["title"], c["meta"]["section"], c["hash"],
                         "[" + ",".join(f"{x:.7g}" for x in v) + "]"),
                    )
                progress(f"  embedded and stored {min(i + batch, len(todo))}/{len(todo)}")
            if gone:
                conn.execute(sql.SQL("delete from {t} where id = any(%s)").format(t=self._ident()), (gone,))
        return {"added": added, "updated": len(todo) - added, "unchanged": len(chunks) - len(todo), "removed": len(gone)}

    def query(self, vector: list[float], k: int) -> list[dict]:
        from psycopg import sql

        literal = "[" + ",".join(f"{x:.7g}" for x in vector) + "]"
        with self._connect() as conn:
            rows = conn.execute(
                sql.SQL(
                    "select id, content, source, title, section, embedding <=> %s::vector as distance "
                    "from {t} order by embedding <=> %s::vector limit %s"
                ).format(t=self._ident()),
                (literal, literal, k),
            ).fetchall()
        return [
            {"id": i, "text": text, "distance": float(dist), "source": src, "title": title, "section": sec}
            for i, text, src, title, sec, dist in rows
        ]

    def count(self) -> int:
        from psycopg import sql

        with self._connect() as conn:
            return conn.execute(sql.SQL("select count(*) from {t}").format(t=self._ident())).fetchone()[0]


def get_store():
    """pgvector when running next to a Postgres sidecar (Astro injects POSTGRES_HOST), Chroma otherwise.
    RAG_BACKEND=chroma|pgvector forces one."""
    backend = os.environ.get("RAG_BACKEND") or ("pgvector" if os.environ.get("POSTGRES_HOST") else "chroma")
    return PgVectorStore() if backend == "pgvector" else ChromaStore()
