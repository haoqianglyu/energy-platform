<script setup>
import { useRoute } from 'vue-router'
const route = useRoute()
</script>

<template>
  <main class="placeholder">
    <section class="panel">
      <div class="ph"><h2>{{ route.meta.title }}</h2></div>
      <p class="todo">待做</p>
    </section>
  </main>
</template>
