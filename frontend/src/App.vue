<script setup>
import { onMounted, onUnmounted, ref } from "vue";
import ObservationTable from "./ObservationTable.vue";

const patients = ref([]);
const patientsLoading = ref(true);
const patientsError = ref(false);
const selectedId = ref(null);
const patient = ref(null);
const detailLoading = ref(false);
const detailError = ref(false);
const listRequest = new AbortController();
let detailRequest;

async function fetchJson(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) {
    throw new Error(`Patient API returned HTTP ${response.status}`);
  }
  return response.json();
}

async function loadPatients() {
  patientsLoading.value = true;
  patientsError.value = false;
  try {
    patients.value = await fetchJson("/api/patients/", listRequest.signal);
  } catch {
    patientsError.value = !listRequest.signal.aborted;
  } finally {
    patientsLoading.value = false;
  }
}

async function selectPatient(id) {
  detailRequest?.abort();
  const request = new AbortController();
  detailRequest = request;
  selectedId.value = id;
  patient.value = null;
  detailLoading.value = true;
  detailError.value = false;

  try {
    const data = await fetchJson(`/api/patients/${id}/`, request.signal);
    if (!request.signal.aborted) {
      patient.value = data;
    }
  } catch {
    if (!request.signal.aborted) {
      detailError.value = true;
    }
  } finally {
    if (!request.signal.aborted) {
      detailLoading.value = false;
    }
  }
}

onMounted(loadPatients);
onUnmounted(() => {
  listRequest.abort();
  detailRequest?.abort();
});
</script>

<template>
  <main class="workspace">
    <header class="page-header">
      <h1>Synthetic clinical records</h1>
    </header>

    <div class="columns">
      <section aria-labelledby="patients-title">
        <h2 id="patients-title">Patients</h2>
        <p v-if="patientsLoading" role="status">Loading patients…</p>
        <div v-else-if="patientsError">
          <p role="alert">Could not load patients.</p>
          <button type="button" @click="loadPatients">Try again</button>
        </div>
        <p v-else-if="patients.length === 0">
          Run <code>python manage.py import_fhir</code> from the backend directory to import patients.
        </p>
        <ul v-else class="patient-list">
          <li v-for="item in patients" :key="item.id">
            <button
              type="button"
              :aria-pressed="selectedId === item.id"
              @click="selectPatient(item.id)"
            >
              <strong>{{ item.name || "Unnamed patient" }}</strong>
              <small>FHIR ID {{ item.fhir_id }}</small>
            </button>
          </li>
        </ul>
      </section>

      <section class="details" aria-labelledby="observations-title">
        <h2 id="observations-title">Observations</h2>
        <p v-if="selectedId === null">Select a patient to view their observations.</p>
        <p v-else-if="detailLoading" role="status">Loading observations…</p>
        <div v-else-if="detailError">
          <p role="alert">Could not load observations.</p>
          <button type="button" @click="selectPatient(selectedId)">Try again</button>
        </div>
        <template v-else-if="patient">
          <h3>{{ patient.name || "Unnamed patient" }}</h3>
          <dl v-if="patient.birth_date || patient.gender" class="demographics">
            <div v-if="patient.birth_date">
              <dt>Birth date</dt><dd>{{ patient.birth_date }}</dd>
            </div>
            <div v-if="patient.gender">
              <dt>Gender</dt><dd>{{ patient.gender }}</dd>
            </div>
          </dl>
          <ObservationTable v-if="patient.observations.length" :observations="patient.observations" />
          <p v-else>No observations were imported for this patient.</p>
        </template>
      </section>
    </div>
  </main>
</template>
