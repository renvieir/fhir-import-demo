from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from requests import Session, Timeout

from records.fhir import FHIR_BASE_URL, FHIRClient
from records.importer import import_records
from records.models import ImportRun, Observation, Patient, PendingPatient

from .fixtures import bundle, observation, patient


class ImportCommandTests(TestCase):
    @patch("records.management.commands.import_fhir.Session")
    def test_import_feeds_read_api_and_rerun_updates_without_duplicates(self, session_class):
        session = session_class.return_value.__enter__.return_value
        next_page = f"{FHIR_BASE_URL}?_getpages=synthetic-observations"
        session.get.side_effect = [
            bundle(patient("p1"), patient("p2", "Second Synthetic Patient")),
            bundle(observation("o1", "p1"), next_url=next_page),
            bundle(observation("o2", "p1"), observation("wrong-subject", "p2")),
            bundle(),
            bundle(patient("p1", "Updated Synthetic Patient")),
            bundle(
                observation("o1", "p1", valueQuantity={"value": 0, "comparator": "<", "unit": "mg"}),
                observation("o2", "p1"),
            ),
        ]

        output = StringIO()
        call_command("import_fhir", limit=2, stdout=output)
        self.assertIn("Skipped 0 patient(s) and 1 observation(s).", output.getvalue())
        self.assertEqual(session.get.call_args_list[2].args, (next_page,))
        self.assertIsNone(session.get.call_args_list[2].kwargs["params"])
        patient_id = Patient.objects.get(fhir_id="p1").pk
        call_command("import_fhir", limit=1, stdout=StringIO())

        self.assertEqual(Patient.objects.count(), 2)
        self.assertEqual(Observation.objects.count(), 2)
        listing = self.client.get(reverse("patient-list"))
        self.assertEqual(listing.status_code, 200)
        self.assertEqual({item["fhir_id"] for item in listing.json()}, {"p1", "p2"})
        self.assertNotIn("observations", listing.json()[0])

        detail_url = reverse("patient-detail", args=[patient_id])
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        record = detail.json()
        self.assertEqual(record["name"], "Updated Synthetic Patient")
        self.assertEqual(record["birth_date"], "1980-03")
        self.assertEqual([item["value"] for item in record["observations"]], ["<0 mg", "1 mg"])
        self.assertEqual(self.client.post(detail_url).status_code, 405)
        self.assertEqual(self.client.get(reverse("patient-detail", args=[999])).status_code, 404)
        second = Patient.objects.get(fhir_id="p2")
        self.assertEqual(
            self.client.get(reverse("patient-detail", args=[second.pk])).json()["observations"],
            [],
        )

    @patch("records.management.commands.import_fhir.Session")
    def test_invalid_limit_has_no_external_side_effects(self, session_class):
        with self.assertRaisesMessage(CommandError, "--limit must be between"):
            call_command("import_fhir", limit=0)
        session_class.assert_not_called()

    @patch("records.fhir.MAX_OBSERVATION_PAGES", 1)
    @patch("records.management.commands.import_fhir.Session")
    def test_skips_oversized_patient_without_truncating_it_or_stopping_import(self, session_class):
        session = session_class.return_value.__enter__.return_value
        session.get.side_effect = [
            bundle(patient("large"), patient("small")),
            bundle(observation("o1", "large"), next_url="?_getpages=more"),
            bundle(observation("o2", "small")),
        ]

        warnings = StringIO()
        call_command("import_fhir", stdout=StringIO(), stderr=warnings)

        self.assertIn("Skipped 1 patient(s) whose observations exceeded", warnings.getvalue())
        self.assertEqual(list(Patient.objects.values_list("fhir_id", flat=True)), ["small"])
        self.assertEqual(list(Observation.objects.values_list("fhir_id", flat=True)), ["o2"])


class ImportTransactionTests(TransactionTestCase):
    @patch("records.fhir.sleep")
    @patch("records.management.commands.import_fhir.Session")
    def test_late_page_failure_keeps_completed_patients_and_never_saves_partial_one(
        self, session_class, sleep
    ):
        session = session_class.return_value.__enter__.return_value
        session.get.side_effect = [
            bundle(patient("p1"), patient("p2")),
            bundle(observation("o1", "p1")),
            bundle(observation("o2", "p2"), next_url="?_getpages=synthetic-second-page"),
            Timeout("do not leak URL or resource data"),
            Timeout(),
            Timeout(),
        ]

        with self.assertRaisesMessage(CommandError, "Completed patients remain saved") as error:
            call_command("import_fhir")

        self.assertNotIn("do not leak", str(error.exception))
        self.assertEqual(list(Patient.objects.values_list("fhir_id", flat=True)), ["p1"])
        self.assertEqual(list(Observation.objects.values_list("fhir_id", flat=True)), ["o1"])
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

    def test_database_failure_rolls_back_the_patient_update(self):
        existing = Patient.objects.create(fhir_id="p1", name="Previous synthetic name")
        session = Mock(spec=Session)
        session.get.side_effect = [
            bundle(patient("p1", "Incomplete update")),
            bundle(observation("o1", "p1")),
        ]

        with patch.object(Observation.objects, "bulk_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                import_records(FHIRClient(session), 1)

        existing.refresh_from_db()
        self.assertEqual(existing.name, "Previous synthetic name")
        self.assertFalse(Observation.objects.exists())


@patch("records.importer.FULL_BATCH_SIZE", 2)
@patch("records.management.commands.import_fhir.FULL_REQUESTS_PER_SECOND", 0)
@patch("records.fhir.sleep")
@patch("records.management.commands.import_fhir.Session")
class FullImportTests(TransactionTestCase):
    def test_inventory_paging_batch_fetch_and_resume_from_last_complete_batch(
        self, session_class, sleep
    ):
        session = session_class.return_value.__enter__.return_value
        session.get.side_effect = [
            bundle(patient("p1"), patient("p2"), next_url="?_getpages=inventory"),
            bundle(patient("p2"), patient("p3")),
            bundle(observation("o1", "p1"), next_url="?_getpages=batch-one"),
            bundle(observation("o2", "p2")),
            bundle(observation("o3", "p3"), next_url="?_getpages=batch-two"),
            Timeout(),
            Timeout(),
            Timeout(),
        ]

        with self.assertRaisesMessage(CommandError, "Completed patients remain saved"):
            call_command("import_fhir", full=True, limit=50_000, stdout=StringIO())

        run = ImportRun.objects.get()
        self.assertEqual(run.inventory_size, 3)
        self.assertIsNone(run.completed_at)
        self.assertEqual(list(Patient.objects.values_list("fhir_id", flat=True)), ["p1", "p2"])
        self.assertEqual(list(PendingPatient.objects.values_list("data__fhir_id", flat=True)), ["p3"])
        self.assertEqual(Observation.objects.count(), 2)
        first_call_params = session.get.call_args_list[0].kwargs["params"]
        self.assertEqual(first_call_params["_count"], 500)
        self.assertNotIn("_has:Observation:patient:status", first_call_params)
        batch_params = session.get.call_args_list[2].kwargs["params"]
        self.assertEqual(set(batch_params["subject"].split(",")), {"Patient/p1", "Patient/p2"})
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

        session.get.reset_mock()
        session.get.side_effect = [bundle(observation("o3", "p3"))]
        call_command("import_fhir", full=True, limit=50_000, stdout=StringIO())

        session.get.assert_called_once()
        self.assertEqual(session.get.call_args.kwargs["params"]["subject"], "Patient/p3")
        run.refresh_from_db()
        self.assertIsNotNone(run.completed_at)
        self.assertFalse(PendingPatient.objects.exists())
        self.assertEqual(Patient.objects.count(), 3)
        self.assertEqual(
            dict(Observation.objects.values_list("fhir_id", "patient__fhir_id")),
            {"o1": "p1", "o2": "p2", "o3": "p3"},
        )

    def test_database_failure_does_not_advance_batch_checkpoint(self, session_class, _sleep):
        session = session_class.return_value.__enter__.return_value
        session.get.side_effect = [
            bundle(patient("p1"), patient("p2")),
            bundle(observation("o1", "p1")),
        ]

        with patch.object(Observation.objects, "bulk_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                call_command("import_fhir", full=True, limit=2, stdout=StringIO())

        self.assertEqual(PendingPatient.objects.count(), 2)
        self.assertFalse(Patient.objects.exists())
        self.assertFalse(Observation.objects.exists())

    def test_failed_inventory_is_rebuilt_before_importing_observations(self, session_class, _sleep):
        session = session_class.return_value.__enter__.return_value
        session.get.side_effect = [
            bundle(patient("p1"), next_url="?_getpages=inventory"),
            Timeout(),
            Timeout(),
            Timeout(),
        ]
        with self.assertRaises(CommandError):
            call_command("import_fhir", full=True, limit=2, stdout=StringIO())

        self.assertIsNone(ImportRun.objects.get().inventory_size)
        self.assertFalse(PendingPatient.objects.exists())
        session.get.reset_mock()
        session.get.side_effect = [bundle(patient("p2")), bundle()]
        call_command("import_fhir", full=True, limit=2, stdout=StringIO())

        self.assertEqual(session.get.call_args_list[0].args, (f"{FHIR_BASE_URL}/Patient",))
        self.assertEqual(list(Patient.objects.values_list("fhir_id", flat=True)), ["p2"])
