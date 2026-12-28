<template>
  <audio id="telnyx-remote-audio" autoplay />
  <div
    v-if="state"
    class="fixed bottom-6 right-6 z-20 flex w-64 flex-col items-center gap-3 rounded-6 bg-surface-gray-10 p-4 text-ink-gray-2 shadow-2xl"
  >
    <div class="flex flex-col items-center gap-1">
      <div class="text-2xl-medium">
        {{ contact?.full_name ?? __('Unknown') }}
      </div>
      <div class="text-sm text-ink-gray-5">{{ number }}</div>
      <div class="text-base">{{ statusLabel }}</div>
    </div>
    <div class="flex gap-2">
      <Button
        v-if="state === 'incoming'"
        variant="solid"
        theme="green"
        :label="__('Accept')"
        @click="accept"
      />
      <Button
        v-if="state === 'active'"
        :icon="muted ? 'lucide-mic-off' : 'lucide-mic'"
        :tooltip="muted ? __('Unmute') : __('Mute')"
        @click="toggleMute"
      />
      <Button
        v-if="state === 'active'"
        :icon="NoteIcon"
        :tooltip="__('Add a Note')"
        @click="openNoteModal"
      />
      <Button
        variant="solid"
        theme="red"
        :label="state === 'incoming' ? __('Reject') : __('Hang Up')"
        @click="hangUp"
      />
    </div>
  </div>
</template>

<script setup>
import NoteIcon from '@/components/Icons/NoteIcon.vue'
import { useDoctypeModal } from '@/composables/doctypeModal'
import { TelnyxRTC } from '@telnyx/webrtc'
import { useTelemetry } from '@framework/ui/telemetry'
import { call, toast } from 'frappe-ui'
import { computed, onBeforeUnmount, ref } from 'vue'

const TOKEN_EXPIRING_SOON = 34001

const { capture } = useTelemetry()
const { showModal } = useDoctypeModal()

let client = null
let activeCall = null
let fromNumber = ''
let clientState = ''
let ready = false

// '', 'calling', 'incoming' or 'active'
const state = ref('')
const number = ref('')
const contact = ref(null)
const muted = ref(false)
let note = { name: '' }

const statusLabel = computed(
  () =>
    ({
      calling: __('Calling...'),
      incoming: __('Incoming call...'),
      active: __('On call'),
    })[state.value],
)

async function fetchToken() {
  const data = await call('crm.integrations.telnyx.api.generate_access_token')
  if (!data.ok) throw new Error(data.error)
  fromNumber = data.from_number
  clientState = data.client_state
  return data.token
}

async function setup() {
  if (client) return
  try {
    client = new TelnyxRTC({ login_token: await fetchToken() })
  } catch (error) {
    console.warn('Telnyx:', error.message)
    return
  }
  client.remoteElement = 'telnyx-remote-audio'
  client.on('telnyx.ready', () => (ready = true))
  client.on('telnyx.error', (event) => console.error('Telnyx:', event))
  client.on('telnyx.warning', async ({ warning }) => {
    if (warning.code !== TOKEN_EXPIRING_SOON) return
    await client.login({ creds: { login_token: await fetchToken() } })
  })
  client.on('telnyx.notification', onNotification)
  client.connect()
}

function onNotification({ type, call: updated }) {
  if (type !== 'callUpdate' || !updated) return
  // a second call while busy is declined, so the current one is not replaced
  if (activeCall && updated.id !== activeCall.id) {
    if (updated.state === 'ringing' && updated.direction === 'inbound') {
      updated.hangup()
    }
    return
  }

  if (updated.state === 'ringing' && updated.direction === 'inbound') {
    activeCall = updated
    state.value = 'incoming'
    showContact(updated.options.remoteCallerNumber)
  } else if (updated.state === 'active') {
    activeCall = updated
    state.value = 'active'
  } else if (['hangup', 'destroy'].includes(updated.state)) {
    reset()
  }
}

async function showContact(phoneNumber) {
  number.value = phoneNumber
  contact.value = await call(
    'crm.integrations.api.get_contact_by_phone_number',
    { phone_number: phoneNumber },
  )
}

function makeOutgoingCall(phoneNumber) {
  if (!client || !ready) {
    toast.error(__('Telnyx is not connected yet'))
    return
  }
  if (activeCall) return

  // Telnyx needs E.164, e.g. +14035550100
  const destination = phoneNumber.replace(/[^\d+]/g, '')
  if (!destination.startsWith('+')) {
    toast.error(__('Enter the number with its country code, starting with +'))
    return
  }

  state.value = 'calling'
  showContact(destination)
  activeCall = client.newCall({
    destinationNumber: destination,
    callerNumber: fromNumber,
    clientState,
    audio: true,
  })
  capture('make_outgoing_call')
}

function accept() {
  activeCall.answer()
}

function hangUp() {
  activeCall?.hangup()
  reset()
}

function toggleMute() {
  muted.value ? activeCall.unmuteAudio() : activeCall.muteAudio()
  muted.value = !muted.value
}

function openNoteModal() {
  const callId = activeCall.telnyxIDs.telnyxSessionId
  showModal({
    name: note.name || null,
    doctype: 'CRM Call Log',
    title: 'Call Log',
    callbacks: {
      afterInsert: async (saved) => {
        note = saved
        await call('crm.integrations.api.add_note_to_call_log', {
          call_sid: callId,
          note: saved,
        })
        capture('note_created')
      },
      afterUpdate: (saved) => (note = saved),
    },
  })
}

function reset() {
  activeCall = null
  state.value = ''
  number.value = ''
  contact.value = null
  muted.value = false
  note = { name: '' }
}

onBeforeUnmount(() => client?.disconnect())

defineExpose({ makeOutgoingCall, setup })
</script>
