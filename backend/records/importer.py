from collections.abc import Callable
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from .fhir import FHIRClient, FHIRImportError, ObservationPageLimit
from .mapping import MappingError, map_observation, map_patient
from .models import ImportRun, Observation, Patient, PendingPatient

FULL_BATCH_SIZE = 20


@dataclass
class ImportSummary:
    patients: int = 0
    observations: int = 0
    skipped_patients: int = 0
    skipped_observations: int = 0
    patients_over_page_limit: int = 0


def import_records(client: FHIRClient, limit: int) -> ImportSummary:
    summary = ImportSummary()
    for resource in client.patients(limit):
        try:
            patient = map_patient(resource)
        except MappingError:
            summary.skipped_patients += 1
            continue

        patient_id = patient["fhir_id"]
        # Fetch every upstream page before opening the patient's transaction.
        try:
            resources = list(client.observations(patient_id))
        except ObservationPageLimit:
            summary.patients_over_page_limit += 1
            continue

        observations, skipped = _map_observations(resources, {patient_id})

        _save_records([patient], observations)
        summary.patients += 1
        summary.observations += len(observations)
        summary.skipped_observations += skipped
    return summary


def import_full_records(
    client: FHIRClient, limit: int, *, report: Callable[[str], None]
) -> ImportSummary:
    run, _ = ImportRun.objects.get_or_create(patient_limit=limit, completed_at=None)
    if run.inventory_size is None:
        report(f"Import {run.pk}: building the patient inventory.")
        _stage_inventory(client, run)
        run.refresh_from_db()

    pending = run.pending_patients.count()
    report(f"Import {run.pk}: {pending} of {run.inventory_size} inventoried patient(s) pending.")
    if run.inventory_size < limit:
        report(f"The sandbox yielded {run.inventory_size} valid unique patient(s) of {limit} requested.")
    summary = ImportSummary(skipped_patients=run.skipped_patients)
    next_report = 1_000

    while batch := list(run.pending_patients.order_by("pk")[:FULL_BATCH_SIZE]):
        patients = [item.data for item in batch]
        patient_ids = {patient["fhir_id"] for patient in patients}
        observations, skipped = _map_observations(client.batch_observations(patient_ids), patient_ids)

        if _complete_batch(batch, patients, observations):
            summary.patients += len(patients)
            summary.observations += len(observations)
            summary.skipped_observations += skipped
        if summary.patients >= next_report:
            report(f"Import {run.pk}: saved {summary.patients} of {pending} pending patient(s).")
            next_report += 1_000

    run.completed_at = timezone.now()
    run.save(update_fields=["completed_at"])
    return summary


def _stage_inventory(client, run):
    patients = {}
    skipped = 0
    for resource in client.patient_inventory(run.patient_limit):
        try:
            patient = map_patient(resource)
        except MappingError:
            skipped += 1
            continue
        patients[patient["fhir_id"]] = patient
        if len(patients) == run.patient_limit:
            break

    with transaction.atomic():
        # Only the worker that sets the inventory size may publish the snapshot.
        staged = ImportRun.objects.filter(pk=run.pk, inventory_size__isnull=True).update(
            inventory_size=len(patients), skipped_patients=skipped
        )
        if staged:
            PendingPatient.objects.bulk_create(
                [PendingPatient(run=run, data=patient) for patient in patients.values()],
                batch_size=500,
            )


def _map_observations(resources, patient_ids):
    observations = {}
    skipped = 0
    for resource in resources:
        try:
            patient_id, mapped = map_observation(resource, patient_ids)
        except MappingError:
            skipped += 1
            continue
        observations[mapped["fhir_id"]] = (patient_id, mapped)
    return observations, skipped


@transaction.atomic
def _complete_batch(batch, patients, observations):
    deleted, _ = PendingPatient.objects.filter(pk__in=[item.pk for item in batch]).delete()
    if not deleted:
        return False
    if deleted != len(batch):
        raise FHIRImportError("Another importer advanced this checkpoint. Rerun the command.")
    _save_records(patients, observations)
    return True


@transaction.atomic
def _save_records(patients, observations):
    stored_patients = Patient.objects.bulk_create(
        [Patient(**patient) for patient in patients],
        update_conflicts=True,
        unique_fields=["fhir_id"],
        update_fields=["name", "birth_date", "gender"],
    )
    patient_pks = {patient.fhir_id: patient.pk for patient in stored_patients}
    Observation.objects.bulk_create(
        [
            Observation(patient_id=patient_pks[patient_id], **item)
            for patient_id, item in observations.values()
        ],
        update_conflicts=True,
        unique_fields=["fhir_id"],
        update_fields=[
            "patient", "status", "code", "code_system", "label", "effective",
            "value_type", "value", "absent_reason", "components",
        ],
    )
