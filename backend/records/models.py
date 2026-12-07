from django.db import models


class Patient(models.Model):
    fhir_id = models.CharField(max_length=64, unique=True)
    name = models.TextField(blank=True)
    # FHIR also allows year-only and year-month birth dates.
    birth_date = models.CharField(max_length=10, blank=True)
    gender = models.CharField(max_length=16, blank=True)

    class Meta:
        ordering = ["name", "fhir_id"]


class Observation(models.Model):
    patient = models.ForeignKey(
        Patient, on_delete=models.CASCADE, related_name="observations"
    )
    fhir_id = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=32)
    code = models.TextField(blank=True)
    code_system = models.TextField(blank=True)
    label = models.TextField()
    effective = models.TextField(blank=True)
    value_type = models.CharField(max_length=20, blank=True)
    value = models.TextField(blank=True)
    absent_reason = models.TextField(blank=True)
    components = models.JSONField(default=list)

    class Meta:
        ordering = ["-effective", "fhir_id"]


class ImportRun(models.Model):
    patient_limit = models.PositiveIntegerField()
    inventory_size = models.PositiveIntegerField(null=True)
    skipped_patients = models.PositiveIntegerField(default=0)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["patient_limit"],
                condition=models.Q(completed_at__isnull=True),
                name="records_one_pending_import_per_limit",
            ),
        ]


class PendingPatient(models.Model):
    run = models.ForeignKey(
        ImportRun, on_delete=models.CASCADE, related_name="pending_patients"
    )
    data = models.JSONField()
