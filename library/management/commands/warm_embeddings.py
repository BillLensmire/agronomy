"""Download and load the local embedding model once, so the first search does not wait for it."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from library import embeddings


class Command(BaseCommand):
    help = "Download the embedding model into EMBEDDING_CACHE_DIR (run by deploy/local-install.sh)."

    def handle(self, *args, **options):
        if not settings.SEMANTIC_SEARCH:
            self.stdout.write("SEMANTIC_SEARCH is off; nothing to do.")
            return
        try:
            vec = embeddings.get_model().embed(["warm up"]).__next__()
        except Exception as exc:  # network, disk, or a bad cache
            raise CommandError(f"Could not load {settings.EMBEDDING_MODEL}: {exc}")
        self.stdout.write(self.style.SUCCESS(f"Model ready ({len(vec)} dimensions) in {settings.EMBEDDING_CACHE_DIR}"))
