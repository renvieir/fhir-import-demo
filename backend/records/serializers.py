from rest_framework import serializers

from .models import Observation, Patient


class ObservationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Observation
        fields = (
            "id", "status", "code", "code_system", "label", "effective",
            "value_type", "value", "absent_reason", "components",
        )


class PatientSerializer(serializers.ModelSerializer):
    class Meta:
        model = Patient
        fields = ("id", "fhir_id", "name", "birth_date", "gender")


class PatientDetailSerializer(PatientSerializer):
    observations = ObservationSerializer(many=True, read_only=True)

    class Meta(PatientSerializer.Meta):
        fields = (*PatientSerializer.Meta.fields, "observations")
