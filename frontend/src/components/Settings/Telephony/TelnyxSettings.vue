<template>
  <SettingsLayoutBase>
    <template #title>
      <div class="flex gap-1 items-center">
        <Button
          variant="ghost"
          icon-left="lucide-chevron-left"
          :label="__('Telnyx Settings')"
          size="md"
          class="cursor-pointer -ml-4 hover:bg-transparent focus:bg-transparent focus:outline-none focus:ring-0 text-2xl-semibold hover:opacity-70 !pr-0 !max-w-96 !justify-start"
          @click="emit('updateStep', 'telephony-settings')"
        />
        <Badge
          v-if="isDirty"
          :label="__('Not Saved')"
          variant="subtle"
          theme="amber"
        />
      </div>
    </template>
    <template #header-actions>
      <div v-if="telnyx.doc?.enabled" class="flex gap-2">
        <Button :label="__('Disable')" variant="subtle" @click="disable" />
        <Button
          variant="solid"
          :label="__('Update')"
          :loading="telnyx.save.loading"
          :disabled="!isDirty"
          @click="update"
        />
      </div>
    </template>
    <template #content>
      <div v-if="telnyx.doc" class="h-full">
        <div v-if="telnyx.doc.enabled" class="space-y-4">
          <div class="grid grid-cols-2 gap-4">
            <Password
              v-model="telnyx.doc.api_key"
              :label="__('API Key')"
              placeholder="************"
              required
            />
            <FormControl
              v-model="telnyx.doc.public_key"
              :label="__('Public Key')"
              required
              autocomplete="off"
            />
            <FormControl
              v-model="telnyx.doc.credential_connection_id"
              :label="__('Credential Connection ID')"
              required
              autocomplete="off"
            />
            <FormControl
              v-model="telnyx.doc.call_control_app_id"
              :label="__('Call Control Application ID')"
              required
              autocomplete="off"
            />
          </div>
          <div class="flex items-center justify-between">
            <div class="text-p-base-medium text-ink-gray-7">
              {{ __('Record Calls') }}
            </div>
            <Switch v-model="telnyx.doc.record_calls" size="sm" />
          </div>
          <ErrorMessage :message="telnyx.save.error" />
        </div>
        <div v-else class="flex flex-col items-center gap-3 pt-32 text-center">
          <span class="text-lg-medium text-ink-gray-8">
            {{ __('Telnyx Integration Disabled') }}
          </span>
          <Button :label="__('Enable')" variant="solid" @click="enable" />
        </div>
      </div>
      <div v-else class="flex items-center justify-center mt-[35%]">
        <LoadingIndicator class="size-6" />
      </div>
    </template>
  </SettingsLayoutBase>
</template>
<script setup>
import { setEnabled } from '@/composables/telephony'
import { useDocument } from '@/data/document'
import { ErrorMessage, Switch } from 'frappe-ui'
import { computed } from 'vue'

const emit = defineEmits(['updateStep'])

const { document: telnyx } = useDocument(
  'CRM Telnyx Settings',
  'CRM Telnyx Settings',
)

function enable() {
  telnyx.doc.enabled = true
}

function disable() {
  telnyx.doc.enabled = false
  update()
}

function update() {
  telnyx.save.submit(null, {
    onSuccess: () => {
      setEnabled('telnyx', telnyx.doc.enabled)
      telnyx.reload()
    },
  })
}

const isDirty = computed(
  () =>
    telnyx.doc &&
    telnyx.originalDoc &&
    JSON.stringify(telnyx.doc) !== JSON.stringify(telnyx.originalDoc),
)
</script>
