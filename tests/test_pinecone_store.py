"""Step 7 Pinecone unit tests with mocked Pinecone v11 client (no live API call or key)."""
from __future__ import annotations

from types import SimpleNamespace

from app.providers.pinecone_store import MAX_METADATA_TEXT_BYTES, PineconeVectorStore
from app.providers.vector_store import VectorChunk, get_vector_store


class _FakePineconeIndex:
    def __init__(self) -> None:
        self.namespaces: dict[str, dict[str, dict]] = {}
        self.delete_calls: list[dict] = []

    def upsert(self, *, vectors: list[dict], namespace: str = "") -> None:
        ns = self.namespaces.setdefault(namespace, {})
        for v in vectors:
            ns[v["id"]] = v

    def query(self, *, vector, top_k: int, namespace: str = "", include_metadata: bool = True, **kwargs):
        ns = self.namespaces.get(namespace, {})
        matches = [
            SimpleNamespace(id=vid, score=0.92, metadata=item["metadata"])
            for vid, item in list(ns.items())[:top_k]
        ]
        return SimpleNamespace(matches=matches)

    def delete(self, *, filter: dict | None = None, namespace: str = "", **kwargs) -> None:
        self.delete_calls.append({"filter": filter, "namespace": namespace})
        ns = self.namespaces.get(namespace, {})
        if filter and "doc_id" in filter:
            target_doc = filter["doc_id"].get("$eq")
            for vid in [k for k, v in ns.items() if v["metadata"].get("doc_id") == target_doc]:
                del ns[vid]


class _FakeIndexesResource:
    def __init__(self, parent: "_FakePineconeClient") -> None:
        self.parent = parent
        self.create_calls: list[dict] = []

    def create(self, **kwargs) -> None:
        self.create_calls.append(kwargs)
        self.parent.existing_indexes.add(kwargs["name"])


class _FakePineconeClient:
    def __init__(self, existing: set[str] | None = None) -> None:
        self.existing_indexes: set[str] = set(existing or set())
        self.indexes = _FakeIndexesResource(self)
        self._index_objs: dict[str, _FakePineconeIndex] = {}

    def has_index(self, name: str) -> bool:
        return name in self.existing_indexes

    def Index(self, name: str) -> _FakePineconeIndex:
        return self._index_objs.setdefault(name, _FakePineconeIndex())


def test_pinecone_create_if_missing_schema_style():
    client = _FakePineconeClient()
    store = PineconeVectorStore(client=client, index_name="kb__gemini-embedding-001__768", dim=768)

    chunk = VectorChunk(
        id="c1",
        vector=[0.1] * 768,
        business_id=101,
        doc_id=5,
        chunk_id=0,
        source="faq.txt",
        page=1,
        version=1,
        text="Salon opens at 10 AM.",
    )
    store.upsert([chunk])
    assert len(client.indexes.create_calls) == 1
    call = client.indexes.create_calls[0]
    assert call["name"] == "kb__gemini-embedding-001__768"
    assert call["schema"]["fields"]["values"]["dimension"] == 768
    assert call["schema"]["fields"]["values"]["metric"] == "cosine"
    assert call["deployment"] == {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"}

    # Second upsert must NOT re-create index
    store.upsert([chunk])
    assert len(client.indexes.create_calls) == 1


def test_pinecone_upsert_shape_and_namespace_isolation():
    client = _FakePineconeClient(existing={"kb__gemini-embedding-001__768"})
    store = PineconeVectorStore(client=client, index_name="kb__gemini-embedding-001__768")

    huge_text = "A" * 50000
    c_a = VectorChunk(
        id="a1",
        vector=[0.2] * 768,
        business_id=1,
        doc_id=10,
        chunk_id=0,
        source="a.pdf",
        page=1,
        version=1,
        text=huge_text,
    )
    c_b = VectorChunk(
        id="b1",
        vector=[0.3] * 768,
        business_id=2,
        doc_id=20,
        chunk_id=0,
        source="b.pdf",
        page=2,
        version=1,
        text="Business B secret policy",
    )
    store.upsert([c_a, c_b])

    idx = client.Index("kb__gemini-embedding-001__768")
    assert "1" in idx.namespaces and "2" in idx.namespaces
    md_a = idx.namespaces["1"]["a1"]["metadata"]
    assert set(md_a.keys()) == {"business_id", "doc_id", "chunk_id", "source", "page", "version", "text"}
    assert len(md_a["text"].encode("utf-8")) <= MAX_METADATA_TEXT_BYTES

    hits_a = store.search([0.2] * 768, business_id=1, top_k=4)
    assert len(hits_a) == 1
    assert hits_a[0].source == "a.pdf"

    hits_other = store.search([0.2] * 768, business_id=999, top_k=4)
    assert hits_other == []


def test_pinecone_delete_by_document_filter():
    client = _FakePineconeClient(existing={"kb__gemini-embedding-001__768"})
    store = PineconeVectorStore(client=client, index_name="kb__gemini-embedding-001__768")

    store.upsert(
        [
            VectorChunk(
                id="d1",
                vector=[0.1] * 768,
                business_id=7,
                doc_id=42,
                chunk_id=0,
                source="policy.md",
                page=1,
                version=1,
                text="Refund policy",
            )
        ]
    )
    store.delete_by_document(document_id=42, business_id=7)

    idx = client.Index("kb__gemini-embedding-001__768")
    assert idx.delete_calls == [{"filter": {"doc_id": {"$eq": 42}}, "namespace": "7"}]
    assert idx.namespaces["7"] == {}


def test_vector_store_switch_selects_provider(monkeypatch):
    from app.providers.qdrant_store import QdrantVectorStore

    assert isinstance(get_vector_store("qdrant"), QdrantVectorStore)
    monkeypatch.setenv("PINECONE_API_KEY", "dummy-test-key")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        assert isinstance(get_vector_store("pinecone"), PineconeVectorStore)
    finally:
        get_settings.cache_clear()
