from django.urls import path

from records.views import PatientDetail, PatientList

urlpatterns = [
    path("api/patients/", PatientList.as_view(), name="patient-list"),
    path("api/patients/<int:pk>/", PatientDetail.as_view(), name="patient-detail"),
]
