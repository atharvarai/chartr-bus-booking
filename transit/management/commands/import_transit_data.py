import csv
import json
from decimal import Decimal
from functools import partial
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from transit.models import Fare, Route, Stop

BATCH_SIZE = 5000


def parse_bool(value):
    return value.strip().lower() in ("t", "true", "1")


class Command(BaseCommand):
    help = "Load routes, stops and fares from the Chartr CSV export. Re-runs upsert."

    def add_arguments(self, parser):
        parser.add_argument("--dir", default=str(settings.BASE_DIR / "data"))
        parser.add_argument("--prefix", default="23112026", help="Filename prefix of the export")

    def handle(self, *args, **options):
        data_dir = Path(options["dir"])
        prefix = options["prefix"]
        files = {
            name: data_dir / f"{prefix}_{name}.csv" for name in ("routes", "stops", "stops_pair")
        }
        missing = [str(p) for p in files.values() if not p.exists()]
        if missing:
            raise CommandError(f"Missing input files: {', '.join(missing)}")

        with transaction.atomic():
            routes = self.load_routes(files["routes"])
            stops = self.load_stops(files["stops"], routes)
            fares = self.load_fares(files["stops_pair"], routes)

        self.stdout.write(
            self.style.SUCCESS(f"Imported {len(routes)} routes, {stops} stops, {fares} fares")
        )

    def load_routes(self, path):
        # The export has one row per (route, AC flag); the route itself is the same.
        routes = {}
        with path.open(newline="") as fh:
            for row in csv.DictReader(fh):
                route_id = int(row["route_id"])
                routes.setdefault(
                    route_id,
                    Route(
                        id=route_id,
                        code=row["name"].strip(),
                        agency=row["agency"].strip(),
                        is_active=parse_bool(row["is_active"]),
                    ),
                )
        Route.objects.bulk_create(
            routes.values(),
            update_conflicts=True,
            unique_fields=["id"],
            update_fields=["code", "agency", "is_active"],
        )
        return set(routes)

    def load_stops(self, path, route_ids):
        save = partial(
            Stop.objects.bulk_create,
            update_conflicts=True,
            unique_fields=["route", "sequence"],
            update_fields=["code", "name", "latitude", "longitude"],
        )
        batch = []
        count = 0
        with path.open(newline="") as fh:
            for row in csv.DictReader(fh):
                route_id = int(row["route_id"])
                if route_id not in route_ids:
                    continue
                batch.append(
                    Stop(
                        route_id=route_id,
                        sequence=int(row["sequence_in_route"]),
                        code=row["code"].strip(),
                        name=row["name"].strip(),
                        latitude=round(Decimal(row["latitude"]), 7),
                        longitude=round(Decimal(row["longitude"]), 7),
                    )
                )
                if len(batch) >= BATCH_SIZE:
                    save(batch)
                    count += len(batch)
                    batch = []
        save(batch)
        return count + len(batch)

    def load_fares(self, path, route_ids):
        # The pair file lists both directions. A route only runs one way (UP and DOWN
        # are separate routes), so pairs going backwards along the route are skipped.
        save = partial(
            Fare.objects.bulk_create,
            update_conflicts=True,
            unique_fields=["route", "is_ac", "boarding_sequence", "destination_sequence"],
            update_fields=["amount_paise"],
        )
        batch = []
        count = 0
        with path.open(newline="") as fh:
            for row in csv.DictReader(fh):
                route_id = int(row["route_id"])
                start, end = int(row["start_sequence"]), int(row["end_sequence"])
                if route_id not in route_ids or start >= end:
                    continue
                details = json.loads(row["fare_details"])
                rupees = details["bf"] + details.get("tl", 0)
                batch.append(
                    Fare(
                        route_id=route_id,
                        is_ac=parse_bool(row["is_ac"]),
                        boarding_sequence=start,
                        destination_sequence=end,
                        amount_paise=rupees * 100,
                    )
                )
                if len(batch) >= BATCH_SIZE:
                    save(batch)
                    count += len(batch)
                    batch = []
        save(batch)
        return count + len(batch)
