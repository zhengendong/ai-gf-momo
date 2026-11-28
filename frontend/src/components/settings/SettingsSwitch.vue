<template>
  <label class="switch-row" :class="{ 'switch-row--disabled': disabled }">
    <span class="switch-copy">
      <span class="switch-title">{{ title }}</span>
      <span v-if="description" class="switch-description">{{ description }}</span>
    </span>
    <input
      class="switch-input"
      type="checkbox"
      :checked="modelValue"
      :disabled="disabled"
      @change="$emit('update:modelValue', $event.target.checked)"
    />
    <span class="switch-control" aria-hidden="true"><span /></span>
  </label>
</template>

<script setup>
defineProps({
  modelValue: { type: Boolean, required: true },
  title: { type: String, required: true },
  description: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
defineEmits(['update:modelValue'])
</script>

<style scoped>
.switch-row {
  display: flex;
  align-items: center;
  gap: 18px;
  cursor: pointer;
}
.switch-copy { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.switch-title { color: var(--text-dark); font-size: 14px; font-weight: 650; }
.switch-description { margin-top: 5px; color: var(--text-light); font-size: 12px; line-height: 1.6; }
.switch-input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.switch-control {
  position: relative;
  width: 46px;
  height: 26px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: #d7dbe3;
  transition: background var(--transition-fast), box-shadow var(--transition-fast);
}
.switch-control span {
  position: absolute;
  top: 3px;
  left: 3px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.18);
  transition: transform var(--transition-fast);
}
.switch-input:checked + .switch-control { background: var(--primary); }
.switch-input:checked + .switch-control span { transform: translateX(20px); }
.switch-input:focus-visible + .switch-control { box-shadow: 0 0 0 4px rgba(99, 102, 241, 0.16); }
.switch-row--disabled { cursor: not-allowed; opacity: 0.58; }
</style>
