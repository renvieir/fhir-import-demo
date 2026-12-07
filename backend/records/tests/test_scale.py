from io import StringIO
from os import environ
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import TransactionTestCase

from records.fhir import FHIRClient
from records.models import ImportRun, Observation, Patient, PendingPatient

from .fixtures import observation, patient


@skipUnless(environ.get("RUN_FHIR_SCALE_TEST") == "1", "Opt-in synthetic scale test")
class FullImportScaleTests(TransactionTestCase):
    def test_imports_fifty_thousand_patients_and_half_a_million_observations(self):
        limit = 50_000
        observations_per_patient = 10
        client = Mock(spec=FHIRClient)
        client.patient_inventory.side_effect = lambda limit: (
            patient(f"p{index}") for index in range(1, limit + 1)
        )
        client.batch_observations.side_effect = lambda patient_ids: (
            observation(f"{patient_id}-o{number}", patient_id)
            for patient_id in patient_ids
            for number in range(observations_per_patient)
        )

        with patch("records.management.commands.import_fhir.FHIRClient", return_value=client):
            call_command("import_fhir", full=True, limit=limit, stdout=StringIO())

        self.assertEqual(Patient.objects.count(), limit)
        self.assertEqual(Observation.objects.count(), limit * observations_per_patient)
        self.assertEqual(
            Observation.objects.filter(patient__fhir_id="p50000").count(),
            observations_per_patient,
        )
        self.assertTrue(ImportRun.objects.filter(completed_at__isnull=False).exists())
        self.assertFalse(PendingPatient.objects.exists())
