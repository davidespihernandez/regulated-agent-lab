"""Diagnostics kept from the phase-1 spike. Send the message `diag` to the agent to run them.

Reports what the agent can see from inside its container: Postgres + pgvector, the HAPI FHIR sidecar,
whether the shared core/ package was imported, and which platform env vars were injected.
"""
import os
import urllib.request


def _check_postgres() -> str:
    import psycopg

    keys = ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
    missing = [k for k in keys if not os.environ.get(k)]
    if missing:
        return f"missing env vars: {missing}"
    with psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=int(os.environ["POSTGRES_PORT"]),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
        connect_timeout=5,
    ) as conn:
        version = conn.execute("select version()").fetchone()[0].split(",")[0]
        ext = conn.execute("select extname, extversion from pg_extension order by 1").fetchall()
        avail = conn.execute("select count(*) from pg_available_extensions where name = 'vector'").fetchone()[0]
        out = f"{version}; installed extensions={ext}; 'vector' available={bool(avail)}"
        role = conn.execute(
            "select rolname, rolsuper, rolcreatedb from pg_roles where rolname = current_user"
        ).fetchone()
        out += f"; role={role[0]} superuser={role[1]} createdb={role[2]}"
        # The real question: can THIS user enable pgvector and run a similarity query?
        try:
            conn.execute("create extension if not exists vector")
            conn.execute("drop table if exists spike_vec")
            conn.execute("create table spike_vec (id int primary key, embedding vector(3))")
            conn.execute("insert into spike_vec values (1, '[1,0,0]'), (2, '[0,1,0]'), (3, '[0.9,0.1,0]')")
            nearest = conn.execute(
                "select id from spike_vec order by embedding <=> '[1,0,0]' limit 2"
            ).fetchall()
            conn.execute("drop table spike_vec")
            conn.commit()
            out += f"; CREATE EXTENSION vector OK; nearest to [1,0,0] = {[r[0] for r in nearest]}"
        except Exception as e:
            conn.rollback()
            out += f"; CREATE EXTENSION/vector query FAILED: {type(e).__name__}: {e}"
        return out


def _check_fhir() -> str:
    host, port = os.environ.get("KNOWLEDGE_FHIR_HOST"), os.environ.get("KNOWLEDGE_FHIR_PORT")
    if not host:
        return "KNOWLEDGE_FHIR_HOST is not set"
    url = f"http://{host}:{port}/fhir/metadata"
    with urllib.request.urlopen(url, timeout=10) as r:
        return f"GET {url} -> HTTP {r.status}"


def _check_core() -> str:
    from core import fhir  # noqa: F401  (lives in the repo root, outside this project folder)

    # FHIR_URL is what every tool really uses: it should be the sidecar (knowledge-fhir), not the host.
    return f"imported core.fhir from {fhir.__file__}; tools query {fhir.FHIR_URL}; Patients there: {fhir.count('Patient')}"


def report() -> str:
    lines = []
    for name, fn in (("postgres", _check_postgres), ("fhir", _check_fhir), ("core import", _check_core)):
        try:
            lines.append(f"- {name}: {fn()}")
        except Exception as e:  # a spike: report every failure instead of stopping
            lines.append(f"- {name}: FAILED {type(e).__name__}: {e}")
    interesting = sorted(k for k in os.environ if k.startswith(("POSTGRES_", "KNOWLEDGE_", "ASTRO_", "GRPC_")))
    lines.append("- env keys visible: " + ", ".join(interesting))
    return "Spike report\n" + "\n".join(lines)


def retrieve(query: str, k: int = 4) -> str:
    """Top-k chunk ids and cosine distances for a query, from whatever store this container uses.

    Lets a script compare the pgvector retriever with the local Chroma one (steps/11_rag_parity.py).
    """
    from core import rag

    store = rag.vectorstore.get_store()
    hits = rag.retrieve(query, k=k)
    head = f"store={type(store).__name__} rows={store.count()}"
    return head + "\n" + "\n".join(f"{h['id']}\t{h['distance']:.4f}" for h in hits)
