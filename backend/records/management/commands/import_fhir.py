from django.core.management.base import BaseCommand, CommandError
from requests import Session

from records.fhir import MAX_FULL_PATIENTS, MAX_SAMPLE_PATIENTS, FHIRClient, FHIRImportError
from records.importer import import_full_records, import_records

FULL_REQUESTS_PER_SECOND = 5


class Command(BaseCommand):
    help = "Import synthetic records from the HAPI FHIR R4 sandbox."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help=f"Patient limit (10 by default, {MAX_FULL_PATIENTS} with --full).",
        )
        parser.add_argument(
            "--full",
            action="store_true",
            help="Import a paged inventory and resume unfinished batches on rerun.",
        )

    def handle(self, *args, **options):
        full = options["full"]
        maximum = MAX_FULL_PATIENTS if full else MAX_SAMPLE_PATIENTS
        limit = options["limit"]
        if limit is None:
            limit = MAX_FULL_PATIENTS if full else 10
        if not 1 <= limit <= maximum:
            hint = f" Use --full for up to {MAX_FULL_PATIENTS}." if not full else ""
            raise CommandError(f"--limit must be between 1 and {maximum}.{hint}")

        try:
            with Session() as session:
                if full:
                    client = FHIRClient(session, requests_per_second=FULL_REQUESTS_PER_SECOND)
                    summary = import_full_records(client, limit, report=self.stdout.write)
                else:
                    summary = import_records(FHIRClient(session), limit)
        except FHIRImportError as exc:
            raise CommandError(
                f"{exc} Completed patients remain saved. Rerun the same command when the source recovers."
            ) from None

        self.stdout.write(
            f"Imported {summary.patients} patient(s) and "
            f"{summary.observations} observation(s). "
            f"Skipped {summary.skipped_patients} patient(s) and "
            f"{summary.skipped_observations} observation(s)."
        )
        if summary.patients_over_page_limit:
            self.stderr.write(
                f"Skipped {summary.patients_over_page_limit} patient(s) "
                "whose observations exceeded the page limit."
            )
