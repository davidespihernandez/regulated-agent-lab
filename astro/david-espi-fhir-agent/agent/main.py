"""Phase 1 spike: a do-nothing Astro agent that reports what it can see from inside the pod.

No LLM on purpose. The questions are infrastructure questions:
  1. Does the adapter contract work with a plain Python object (no LangChain)?
  2. Does the built-in postgres sidecar have the pgvector extension?
  3. Can the agent reach a custom HAPI FHIR sidecar?
  4. Can the image import the shared core/ package from outside the project folder?
Ask it anything; it answers with a diagnostic report.
"""
import os
import urllib.request

from astropods_adapter_core import serve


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

    return f"imported core.fhir from {fhir.__file__}"


def _report() -> str:
    lines = []
    for name, fn in (("postgres", _check_postgres), ("fhir", _check_fhir), ("core import", _check_core)):
        try:
            lines.append(f"- {name}: {fn()}")
        except Exception as e:  # a spike: report every failure instead of stopping
            lines.append(f"- {name}: FAILED {type(e).__name__}: {e}")
    interesting = sorted(k for k in os.environ if k.startswith(("POSTGRES_", "KNOWLEDGE_", "ASTRO_", "GRPC_")))
    lines.append("- env keys visible: " + ", ".join(interesting))
    return "Spike report\n" + "\n".join(lines)


class SpikeAdapter:
    name = "david-espi-fhir-agent"

    async def stream(self, prompt, hooks, options):
        try:
            hooks.on_chunk(_report())
            hooks.on_finish()
        except Exception as e:  # on_finish must not follow on_error
            hooks.on_error(e)

    def get_config(self) -> dict:
        return {"system_prompt": "(spike: no model)", "tools": []}


serve(SpikeAdapter())
