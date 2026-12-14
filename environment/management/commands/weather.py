"""Fetch weather now:  manage.py weather [farm-slug] [--backfill 2026-01-01]"""
from datetime import date

from django.core.management.base import BaseCommand

from accounts.models import Farm
from environment import weather


class Command(BaseCommand):
    help = "Fetch Open-Meteo weather for one farm or all farms (optionally backfilling history)."

    def add_arguments(self, parser):
        parser.add_argument("farm", nargs="?")
        parser.add_argument("--backfill", help="Also load history from this date (YYYY-MM-DD)")

    def handle(self, *args, farm=None, backfill=None, **opts):
        farms = Farm.objects.filter(slug=farm) if farm else Farm.objects.all()
        for f in farms:
            try:
                n = weather.fetch(f)
                if backfill:
                    n += weather.backfill(f, date.fromisoformat(backfill))
                self.stdout.write(f"{f.slug}: {n} days")
            except weather.WeatherError as exc:
                self.stdout.write(self.style.WARNING(f"{f.slug}: {exc}"))
