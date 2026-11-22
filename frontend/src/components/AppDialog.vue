<script setup lang="ts">
import {
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
} from "reka-ui";
import AppButton from "./AppButton.vue";

/**
 * A modal dialog with a title, an optional description, a body and a row of
 * actions after a Cancel button.
 *
 * The body and actions sit in one form, so a `type="submit"` action and the
 * Enter key both emit `submit`. Without a description, the title is also read
 * out as the description.
 *
 * When it closes, focus goes back to the element that opened it. A listener of
 * `closeAutoFocus` can call preventDefault on the event and move focus itself,
 * for example when that element is gone.
 */
defineProps<{ title?: string; description?: string; cancelLabel: string }>();
const open = defineModel<boolean>("open", { required: true });
const emit = defineEmits<{ submit: []; closeAutoFocus: [event: Event] }>();
</script>

<template>
  <DialogRoot v-model:open="open">
    <DialogPortal>
      <DialogOverlay class="fixed inset-0 z-40 bg-black/40" />
      <DialogContent
        @close-auto-focus="emit('closeAutoFocus', $event)"
        class="fixed left-1/2 top-1/2 z-50 flex max-h-[85vh] w-[calc(100vw-2rem)] max-w-[28rem] -translate-x-1/2 -translate-y-1/2 flex-col gap-md overflow-y-auto rounded-card bg-raised p-[20px] text-fg shadow-[var(--shadow-card),0_8px_24px_rgba(0,0,0,0.18)]"
      >
        <DialogTitle class="text-[17px] font-bold">
          <slot name="title">{{ title }}</slot>
        </DialogTitle>
        <DialogDescription :class="description || $slots.description ? 'text-muted' : 'sr-only'">
          <slot name="description">{{ description ?? title }}</slot>
        </DialogDescription>
        <form class="flex flex-col gap-md" @submit.prevent="emit('submit')">
          <slot />
          <div class="mt-xs flex flex-wrap justify-end gap-sm">
            <DialogClose as-child>
              <AppButton>{{ cancelLabel }}</AppButton>
            </DialogClose>
            <slot name="actions" />
          </div>
        </form>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
