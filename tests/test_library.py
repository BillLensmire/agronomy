"""Library: chunking, keyword search, Core vs farm visibility and copying."""
from library import capture
from library.embeddings import CHUNK_CHARS, MAX_CHUNKS_PER_ITEM, chunk_text
from library.models import Item
from library.search import index_item, search


def test_chunk_text_splits_with_overlap_and_caps():
    text = ("Soil biology drives nutrient cycling. " * 400)
    chunks = chunk_text(text)
    assert 1 < len(chunks) <= MAX_CHUNKS_PER_ITEM
    assert all(len(c) <= CHUNK_CHARS + 5 for c in chunks)
    assert chunk_text("") == [] and chunk_text("short text") == ["short text"]


def test_keyword_search_ranks_title_over_body(farm_a):
    a = Item.objects.create(farm=farm_a, title="Calcium and tomatoes", content_text="Fruit quality notes.")
    b = Item.objects.create(farm=farm_a, title="Weeds", content_text="Calcium is mentioned once here.")
    for i in (a, b):
        index_item(i)
    ids, snippets, info = search(Item.objects.all(), "calcium", "keyword")
    assert ids == [a.pk, b.pk] and info["keyword"] == 2
    assert "<mark>" in snippets[b.pk]


def test_search_only_returns_items_in_the_queryset(farm_a, farm_b):
    mine = Item.objects.create(farm=farm_a, title="Brix notes", content_text="Brix brix brix")
    theirs = Item.objects.create(farm=farm_b, title="Brix secrets", content_text="Brix")
    core = Item.objects.create(farm=None, title="Core Brix guide", content_text="Brix")
    for i in (mine, theirs, core):
        index_item(i)
    ids, _, _ = search(Item.objects.visible_to(farm_a), "brix", "keyword")
    assert set(ids) == {mine.pk, core.pk}


def test_library_pages_and_core_copy(farm_a, users, login):
    core = Item.objects.create(farm=None, title="Core guide", content_text="Cover crops for zone 5.")
    index_item(core)
    c = login(users["manager"])
    assert "Core guide" in c.get("/f/farm-a/library/").content.decode()
    assert "Core guide" in c.get("/f/farm-a/library/?q=cover").content.decode()
    assert c.post(f"/f/farm-a/library/item/{core.pk}/save/", {"title": "Hacked"}).status_code == 403
    c.post(f"/f/farm-a/library/item/{core.pk}/copy/")
    mine = Item.objects.get(farm=farm_a)
    assert mine.copied_from == core and mine.title == "Core guide"
    c.post(f"/f/farm-a/library/item/{mine.pk}/save/", {"title": "My edit"})
    core.refresh_from_db()
    assert core.title == "Core guide"


def test_viewer_cannot_add_and_note_creation(farm_a, users, login):
    assert login(users["viewer"]).post("/f/farm-a/library/add/", {"text": "hello"}).status_code == 403
    item = capture.create_note(farm_a, users["manager"], "soil", "A note", "body", "soil, brix")
    assert item.tags.count() == 2 and item.farm == farm_a
