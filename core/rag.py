"""RAG building blocks: read FHIR docs, split them into chunks, embed them, store and retrieve.

Pipeline:   HTML page -> sections -> chunks -> embeddings -> a vector store (core/vectorstore.py)
Query:      question -> embedding -> nearest chunks in the store

The store is Chroma on the host and pgvector inside Astro; this module does not care which.
"""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

from core import vectorstore
from core.llm import embed

ROOT = Path(__file__).resolve().parent.parent
CHROMA_DIR = ROOT / ".chroma"
COLLECTION = "fhir_spec"
MAX_CHARS = 1200  # chunk size: small enough to stay focused, big enough to keep context
MIN_CHARS = 80  # drop tiny fragments (menus, captions)

# Where the FHIR R4 pages come from (the specification is CC0). One list for the download script and for
# the Astro ingestion job.
SPEC_BASE = "https://hl7.org/fhir/R4/"
SPEC_PAGES = [
    "patient.html", "observation.html", "condition.html", "medicationrequest.html",
    "encounter.html", "procedure.html",
    "search.html",  # search syntax: prefixes, modifiers, _sort, _count, paging
    "http.html",  # the RESTful API: read, search, paging
    "bundle.html",
    "search-parameters.json",  # every search parameter, machine readable
]

# nomic-embed-text was trained with a task prefix: documents and queries get different ones.
DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "

# Only index search parameters of the resources this lab uses (plus the ones every resource has).
SEARCH_PARAM_RESOURCES = {
    "Patient", "Observation", "Condition", "MedicationRequest", "Encounter", "Procedure",
    "Resource", "DomainResource",
}


def _norm(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"(\s*\|\s*){2,}", " | ", text)  # empty table cells
    return text.strip(" |")


class _SectionParser(HTMLParser):
    """Extracts the main content of a FHIR page as (heading, text) sections.

    FHIR pages wrap the real content in <div id="segment-content">; everything else is menus
    and boilerplate. Code samples (<pre>) are skipped: they are huge and add noise.
    """

    SKIP = {"script", "style", "pre", "svg"}
    BREAK = {"p", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "div", "table", "ul", "ol", "dd", "dt"}
    HEADINGS = {"h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.sections: list[tuple[str, str]] = []
        self._heading = ""
        self._heading_buf: list[str] = []
        self._in_heading = False
        self._buf: list[str] = []
        self._lines: list[str] = []
        self._div_depth = 0  # 0 = outside the content div
        self._skip = 0

    def _flush_line(self):
        text = _norm("".join(self._buf))
        self._buf = []
        if text:
            self._lines.append(text)

    def _close_section(self):
        self._flush_line()
        if self._lines:
            self.sections.append((self._heading, "\n".join(self._lines)))
        self._lines = []

    def handle_starttag(self, tag, attrs):
        if self._div_depth == 0:
            if tag == "div" and dict(attrs).get("id") == "segment-content":
                self._div_depth = 1
            return
        if tag == "div":
            self._div_depth += 1
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.HEADINGS:
            self._close_section()
            self._in_heading, self._heading_buf = True, []
        elif tag in self.BREAK:
            self._flush_line()

    def handle_endtag(self, tag):
        if self._div_depth == 0:
            return
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.HEADINGS and self._in_heading:
            self._heading = _norm(" ".join(self._heading_buf))
            self._in_heading = False
            self.title = self.title or self._heading
        elif tag in ("td", "th"):
            self._buf.append(" | ")
        elif tag in self.BREAK:
            self._flush_line()
        if tag == "div":
            self._div_depth -= 1
            if self._div_depth == 0:
                self._close_section()

    def handle_data(self, data):
        if self._div_depth == 0 or self._skip:
            return
        (self._heading_buf if self._in_heading else self._buf).append(data)


def _pack(lines: list[str]) -> list[str]:
    """Group consecutive lines into blocks of at most MAX_CHARS."""
    pieces = []
    for line in lines:
        pieces += [line[i : i + MAX_CHARS] for i in range(0, len(line), MAX_CHARS)]
    blocks, current, size = [], [], 0
    for piece in pieces:
        if current and size + len(piece) > MAX_CHARS:
            blocks.append("\n".join(current))
            current, size = [], 0
        current.append(piece)
        size += len(piece) + 1
    if current:
        blocks.append("\n".join(current))
    return blocks


def page_chunks(html: str, source: str) -> list[dict]:
    """One FHIR HTML page -> chunks. Each chunk repeats 'page > section' so it makes sense alone."""
    parser = _SectionParser()
    parser.feed(html)
    chunks = []
    for heading, text in parser.sections:
        for n, block in enumerate(_pack(text.split("\n"))):
            if len(block) < MIN_CHARS:
                continue
            label = f"{parser.title} > {heading}" if heading else parser.title
            chunks.append({
                "id": f"{source}|{heading}|{n}",
                "text": f"{label}\n{block}",
                "meta": {"source": source, "title": parser.title, "section": heading},
            })
    return chunks


def search_parameter_chunks(path: Path) -> list[dict]:
    return search_parameter_chunks_from_json(path.read_text())


def search_parameter_chunks_from_json(text: str) -> list[dict]:
    """FHIR publishes every search parameter as structured JSON: one precise chunk each."""
    chunks = []
    for entry in json.loads(text)["entry"]:
        sp = entry["resource"]
        for base in sp.get("base", []):
            if base not in SEARCH_PARAM_RESOURCES:
                continue
            text = _norm(
                f"Search parameter `{sp['code']}` for {base} resources (type: {sp['type']}). "
                f"{sp.get('description', '')} FHIRPath expression: {sp.get('expression', '')}"
            )
            chunks.append({
                "id": f"searchparam|{base}.{sp['code']}",
                "text": text,
                "meta": {
                    "source": "https://hl7.org/fhir/R4/search-parameters.json",
                    "title": "Search parameters",
                    "section": f"{base}.{sp['code']}",
                },
            })
    return chunks


def get_collection(reset: bool = False):
    import chromadb  # lazy: the Astro image has no Chroma
    from chromadb.config import Settings

    # Telemetry off: nothing leaves the machine, which is the point of this lab.
    client = chromadb.PersistentClient(path=str(CHROMA_DIR), settings=Settings(anonymized_telemetry=False))
    if reset:
        try:
            client.delete_collection(COLLECTION)
        except Exception:
            pass
    # cosine distance: 0 = same direction (same meaning), larger = less related
    return client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})


def index(chunks: list[dict], batch: int = 32, progress=print) -> int:
    """Embed every chunk (in batches) and store text + vector + metadata in Chroma."""
    collection = get_collection(reset=True)
    seen = set()
    chunks = [c for c in chunks if not (c["id"] in seen or seen.add(c["id"]))]
    for i in range(0, len(chunks), batch):
        part = chunks[i : i + batch]
        vectors = embed([DOC_PREFIX + c["text"] for c in part])
        collection.add(
            ids=[c["id"] for c in part],
            documents=[c["text"] for c in part],
            embeddings=vectors,
            metadatas=[c["meta"] for c in part],
        )
        progress(f"  indexed {min(i + batch, len(chunks))}/{len(chunks)}")
    return len(chunks)


def sync(chunks: list[dict], store=None, batch: int = 32, progress=print) -> dict:
    """Incremental indexing into a PgVectorStore: embeds only new or changed chunks, deletes vanished ones."""
    store = store or vectorstore.PgVectorStore()
    return store.sync(chunks, lambda texts: embed([DOC_PREFIX + t for t in texts]), batch, progress)


def retrieve(query: str, k: int = 4) -> list[dict]:
    """The k chunks whose meaning is closest to the query."""
    vector = embed([QUERY_PREFIX + query])[0]
    return vectorstore.get_store().query(vector, k)
