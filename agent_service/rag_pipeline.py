import os
import hashlib
from threading import Lock
from uuid import NAMESPACE_URL, uuid5

from brand_profile import knowledge_dir, load_profile
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_ollama import OllamaEmbeddings
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, Filter, FieldCondition, MatchValue

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
COLLECTION_NAME = load_profile().get("qdrant_collection", "lead_documents")
OLLAMA_MODEL = "nomic-embed-text"
EMBEDDING_DIM = 768  # nomic-embed-text output dimension


def get_qdrant_client() -> QdrantClient:
    client = QdrantClient(url=QDRANT_URL)
    collections = [c.name for c in client.get_collections().collections]
    if COLLECTION_NAME not in collections:
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
        )
    return client


def get_vector_store() -> QdrantVectorStore:
    client = get_qdrant_client()
    embeddings = OllamaEmbeddings(model=OLLAMA_MODEL, base_url=os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434", client_kwargs={"timeout": 8})
    return QdrantVectorStore(
        client=client,
        collection_name=COLLECTION_NAME,
        embedding=embeddings,
    )


def scrape_business_site(base_url: str, max_pages: int = 3) -> str:
    """Scrapes homepage plus About/Services/Contact links if found."""
    if not base_url:
        return ""
    if not base_url.startswith(("http://", "https://")):
        base_url = "https://" + base_url

    headers = {"User-Agent": "Mozilla/5.0 (compatible; LeadDeskBot/1.0)"}
    visited = set()
    to_visit = [base_url]
    domain = urlparse(base_url).netloc
    collected_text = []

    target_keywords = ("about", "service", "contact", "portfolio", "work")

    while to_visit and len(visited) < max_pages:
        url = to_visit.pop(0)
        if url in visited:
            continue
        visited.add(url)

        try:
            from public_web import public_url
            if not public_url(url):
                continue
            resp = requests.get(url, headers=headers, timeout=10, allow_redirects=False)
            if resp.status_code != 200 or "text/html" not in resp.headers.get("Content-Type", ""):
                continue
        except requests.RequestException:
            continue

        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        text = " ".join(soup.get_text(separator=" ").split())
        if text:
            collected_text.append(f"[PAGE: {url}]\n{text}")

        # Discover relevant subpages on the same domain
        for a in soup.find_all("a", href=True):
            full_url = urljoin(base_url, a["href"])
            parsed = urlparse(full_url)
            if parsed.netloc == domain and any(k in parsed.path.lower() for k in target_keywords):
                if full_url not in visited and full_url not in to_visit:
                    to_visit.append(full_url)

    return "\n\n".join(collected_text)


def index_lead_website(lead_id: int, website_url: str, extra_context: str = "") -> int:
    """Chunks scraped text and indexes it into Qdrant tagged with lead_id."""
    raw_text = scrape_business_site(website_url)
    combined = f"{extra_context}\n\n{raw_text}".strip()
    if not combined:
        return 0

    splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
    chunks = splitter.create_documents(
        texts=[combined],
        metadatas=[{"lead_id": int(lead_id), "domain_url": website_url or "none"}],
    )

    vector_store = get_vector_store()
    vector_store.add_documents(chunks)
    return len(chunks)


def retrieve_lead_context(lead_id: int, query: str, k: int = 4) -> str:
    """Retrieves top-k chunks filtered strictly to one lead_id."""
    vector_store = get_vector_store()
    lead_filter = Filter(
        must=[FieldCondition(key="metadata.lead_id", match=MatchValue(value=int(lead_id)))]
    )
    docs = vector_store.similarity_search(query=query, k=k, filter=lead_filter)
    return "\n---\n".join(doc.page_content for doc in docs)


def knowledge_files():
    """Return only nonempty UTF-8 text under the configured directory, never linked targets."""
    folder = knowledge_dir()
    if not folder.is_dir():
        return []
    documents = []
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() not in {".md", ".txt"} or path.name.lower() == "readme.md":
            continue
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()) or not path.is_file():
                continue
            content = path.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError):
            continue
        if content:
            documents.append((path.relative_to(folder).as_posix(), content))
    return documents


_index_lock = Lock()
_indexed_revision = None


def index_brand_knowledge() -> str | None:
    """Use deterministic IDs on restarts. Exclude old chunks by filtering on revision."""
    global _indexed_revision
    docs = knowledge_files()
    if not docs:
        return None
    revision = hashlib.sha256(repr((load_profile()["company_name"], docs)).encode()).hexdigest()
    with _index_lock:
        if _indexed_revision != revision:
            splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
            chunks = splitter.create_documents(
                texts=[content for _, content in docs],
                metadatas=[{"kind": "brand", "revision": revision} for _ in docs])
            ids = [str(uuid5(NAMESPACE_URL, f"brand:{revision}:{i}")) for i in range(len(chunks))]
            get_vector_store().add_documents(chunks, ids=ids)
            _indexed_revision = revision
    return revision


def retrieve_brand_context(query: str, k: int = 3) -> str:
    revision = index_brand_knowledge()
    if not revision:
        return ""
    brand_filter = Filter(must=[
        FieldCondition(key="metadata.kind", match=MatchValue(value="brand")),
        FieldCondition(key="metadata.revision", match=MatchValue(value=revision)),
    ])
    docs = get_vector_store().similarity_search(query=query, k=k, filter=brand_filter)
    return "\n---\n".join(doc.page_content for doc in docs)
