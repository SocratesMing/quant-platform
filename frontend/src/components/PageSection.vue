<script setup lang="ts">
withDefaults(
  defineProps<{
    title: string
    description?: string
    compact?: boolean
  }>(),
  {
    description: '',
    compact: false,
  },
)
</script>

<template>
  <section class="page-section" :class="{ compact }">
    <header class="page-section__head">
      <div class="page-section__copy">
        <h2>{{ title }}</h2>
        <p v-if="description">{{ description }}</p>
      </div>
      <div v-if="$slots.actions" class="page-section__actions">
        <slot name="actions" />
      </div>
    </header>
    <div class="page-section__body">
      <slot />
    </div>
  </section>
</template>

<style scoped>
.page-section {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 10px;
}

.page-section__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  min-height: 32px;
}

.page-section__copy {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

h2 {
  margin: 0;
  color: var(--qp-text);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.35;
}

p {
  max-width: 720px;
  margin: 0;
  color: var(--qp-muted);
  font-size: 12px;
  line-height: 1.55;
}

.page-section__actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  flex-wrap: wrap;
}

.page-section__body {
  min-width: 0;
}

.compact h2 {
  font-size: 14px;
}

@media (max-width: 700px) {
  .page-section__head {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }

  .page-section__copy {
    align-items: flex-start;
    flex-direction: column;
    gap: 2px;
  }

  .page-section__actions {
    width: 100%;
    justify-content: flex-start;
  }
}
</style>
