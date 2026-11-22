<script setup lang="ts">
export interface Column {
  key: string;
  label: string;
  align?: "left" | "right";
}

defineProps<{ columns: Column[]; rows: Record<string, unknown>[] }>();
</script>

<template>
  <div class="-mx-lg overflow-x-auto px-lg">
    <table class="w-full border-collapse text-left">
      <thead>
        <tr class="caps border-b border-line text-muted">
          <th
            v-for="col in columns"
            :key="col.key"
            scope="col"
            class="whitespace-nowrap px-sm pb-sm pt-0 font-bold first:pl-0 last:pr-0"
            :class="col.align === 'right' ? 'text-right' : 'text-left'"
          >
            {{ col.label }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, i) in rows" :key="i" class="border-b border-line last:border-b-0">
          <td
            v-for="col in columns"
            :key="col.key"
            class="max-w-64 truncate px-sm py-sm first:pl-0 last:pr-0"
            :class="col.align === 'right' ? 'text-right tabular-nums' : 'text-left'"
            :title="String(row[col.key] ?? '')"
          >
            <slot :name="`cell-${col.key}`" :row="row" :value="row[col.key]">
              {{ row[col.key] }}
            </slot>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
