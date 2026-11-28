<template>
  <section class="settings-card">
    <header v-if="title || $slots.header" class="settings-card__header">
      <slot name="header">
        <div>
          <h3>{{ title }}</h3>
          <p v-if="description">{{ description }}</p>
        </div>
      </slot>
      <slot name="actions" />
    </header>
    <div class="settings-card__body">
      <slot />
    </div>
    <footer v-if="$slots.footer" class="settings-card__footer">
      <slot name="footer" />
    </footer>
  </section>
</template>

<script setup>
defineProps({
  title: { type: String, default: '' },
  description: { type: String, default: '' },
})
</script>

<style scoped>
.settings-card {
  border: 1px solid var(--border-light);
  border-radius: var(--radius-md);
  background: var(--white);
  box-shadow: 0 8px 28px rgba(31, 41, 55, 0.04);
  overflow: hidden;
}
.settings-card__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  padding: 20px 22px 0;
}
h3 { margin: 0; color: var(--text-dark); font-size: 16px; line-height: 1.35; }
p { margin: 6px 0 0; color: var(--text-light); font-size: 12px; line-height: 1.65; }
.settings-card__body { padding: 20px 22px; }
.settings-card__footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 22px;
  border-top: 1px solid var(--border-light);
  background: var(--bg-lighter);
}
@media (max-width: 640px) {
  .settings-card__header { padding: 17px 16px 0; }
  .settings-card__body { padding: 17px 16px; }
  .settings-card__footer { padding: 12px 16px; }
}
</style>
