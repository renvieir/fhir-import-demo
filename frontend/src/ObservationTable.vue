<script setup>
defineProps({
  observations: { type: Array, required: true },
});

function resultText(measurement) {
  return (
    measurement.value ||
    measurement.absent_reason ||
    (measurement.value_type ? `${measurement.value_type} value unavailable` : "No value recorded")
  );
}
</script>

<template>
  <div class="table-scroll">
    <table aria-labelledby="observations-title">
      <thead>
        <tr>
          <th scope="col">Observation</th>
          <th scope="col">Result</th>
          <th scope="col">Effective date</th>
          <th scope="col">Status</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="observation in observations" :key="observation.id">
          <th scope="row">
            {{ observation.label }}
            <small v-if="observation.code">{{ observation.code }}</small>
          </th>
          <td>
            <span v-if="observation.status === 'entered-in-error'">Retracted result</span>
            <template v-else>
              <span
                v-if="!observation.components.length || observation.value || observation.value_type || observation.absent_reason"
              >
                {{ resultText(observation) }}
              </span>
              <ul v-if="observation.components.length" class="components">
                <li v-for="(component, index) in observation.components" :key="index">
                  {{ component.label || component.code || "Component" }}: {{ resultText(component) }}
                </li>
              </ul>
            </template>
          </td>
          <td>{{ observation.effective || "—" }}</td>
          <td>{{ observation.status }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
