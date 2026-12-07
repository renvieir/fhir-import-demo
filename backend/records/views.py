from rest_framework.generics import ListAPIView, RetrieveAPIView

from .models import Patient
from .serializers import PatientDetailSerializer, PatientSerializer


class PatientList(ListAPIView):
    queryset = Patient.objects.all()
    serializer_class = PatientSerializer


class PatientDetail(RetrieveAPIView):
    queryset = Patient.objects.prefetch_related("observations")
    serializer_class = PatientDetailSerializer
