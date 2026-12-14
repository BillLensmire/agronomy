"""Local embeddings with fastembed (BAAI/bge-small-en-v1.5, 384 dims), stored in pgvector."""
import threading

from django.conf import settings

from .models import Chunk, Item

CHUNK_CHARS = 1200
OVERLAP = 200
MAX_CHUNKS_PER_ITEM = 60

_model = None
_lock = threading.Lock()


def get_model():
    global _model
    with _lock:
        if _model is None:
            from fastembed import TextEmbedding
            settings.EMBEDDING_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            _model = TextEmbedding(settings.EMBEDDING_MODEL, cache_dir=str(settings.EMBEDDING_CACHE_DIR))
        return _model


def item_text(item: Item) -> str:
    parts = [item.display_title, item.notes, item.content_text]
    parts += [a.extracted_text for a in item.attachments.all() if a.extracted_text]
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def chunk_text(text: str) -> list[str]:
    text = " ".join(text.split())
    chunks, start = [], 0
    while text and start < len(text) and len(chunks) < MAX_CHUNKS_PER_ITEM:
        end = min(len(text), start + CHUNK_CHARS)
        if end < len(text):
            cut = text.rfind(". ", start + CHUNK_CHARS // 2, end)
            end = cut + 1 if cut != -1 else end
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
    return chunks


def embed_item(item: Item) -> int:
    Chunk.objects.filter(item=item).delete()
    pieces = chunk_text(item_text(item))
    if not pieces:
        return 0
    docs = [f"{item.display_title}\n{p}" if i else p for i, p in enumerate(pieces)]
    vectors = list(get_model().passage_embed(docs))
    Chunk.objects.bulk_create([Chunk(item=item, position=i, text=p, embedding=list(map(float, v)))
                               for i, (p, v) in enumerate(zip(pieces, vectors))])
    return len(pieces)


def embed_query(q: str):
    return list(map(float, next(iter(get_model().query_embed([q])))))
