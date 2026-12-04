<template>
  <aside class="delivery-panel" data-testid="delivery-panel">
    <header class="delivery-head">
      <div>
        <h3>数字化交付 · {{ job.办理标识 }}</h3>
        <p class="page-desc">按原办理标识续做；刷新或服务重启后读回同一条记录。</p>
      </div>
      <button class="btn ghost" type="button" data-testid="delivery-close" @click="$emit('close')">
        收起
      </button>
    </header>

    <div class="delivery-summary">
      <span class="pill" :data-status="job.交付状态">交付状态：{{ job.交付状态 }}</span>
      <span class="pill" :data-status="job.底本状态">底本：{{ job.底本状态 }}</span>
      <span>底本身份：{{ job.底本身份 || '—' }}</span>
      <span>交付回执：{{ job.交付回执号 || '—' }}</span>
    </div>

    <form class="delivery-form" @submit.prevent="deliver">
      <label>
        <span>目标格式</span>
        <input v-model="form.target_format" data-testid="delivery-format" placeholder="如 PDF/A、TIFF" />
      </label>
      <label>
        <span>分辨率</span>
        <input v-model="form.resolution" data-testid="delivery-resolution" placeholder="如 600dpi" />
      </label>
      <label class="wide">
        <span>声明底本身份（默认取档案核定值）</span>
        <input v-model="form.identity" data-testid="delivery-identity" :placeholder="job.底本身份 || '标题#索引@版本'" />
      </label>
      <div class="delivery-actions">
        <button class="btn" data-testid="delivery-prepare" type="button" :disabled="busy" @click="prepare">
          续做（生成半成品）
        </button>
        <button class="btn primary" data-testid="delivery-deliver" type="submit" :disabled="busy">
          核对并交付
        </button>
        <button class="btn" data-testid="delivery-withdraw" type="button" :disabled="busy" @click="withdraw">
          暂时撤回底本
        </button>
        <button class="btn" data-testid="delivery-restore" type="button" :disabled="busy" @click="restore">
          复核后恢复底本
        </button>
      </div>
    </form>

    <p v-if="message" class="delivery-message" :class="{ error: !lastOk }" data-testid="delivery-message">
      {{ message }}
      <span v-if="replayed" class="replay-tag">（重放已答复结果）</span>
    </p>

    <div v-if="checks.length" class="checks" data-testid="delivery-checks">
      <article v-for="check in checks" :key="check.key" class="check-item" :data-ok="check.ok">
        <strong>{{ check.key }}</strong>
        <span>{{ check.ok ? '核对通过' : '核对未通过' }}</span>
        <small>{{ check.detail }}</small>
      </article>
    </div>

    <div class="delivery-lists">
      <section>
        <h4>已交付产物</h4>
        <p v-if="!deliveredArtifacts.length" class="muted">暂无已交付产物</p>
        <p v-for="item in deliveredArtifacts" :key="item.产物编号" class="artifact" data-state="已交付">
          {{ item.产物编号 }} · {{ item.版本 }} · {{ item.目标格式 }} · {{ item.分辨率 }}
          <span class="artifact-tag">已交付</span>
        </p>
      </section>
      <section>
        <h4>待复核 / 半成品</h4>
        <p v-if="!reviewArtifacts.length" class="muted">暂无待复核产物</p>
        <p v-for="item in reviewArtifacts" :key="item.产物编号" class="artifact" :data-state="item.状态">
          {{ item.产物编号 }} · {{ item.状态 }} · 不能视为已交付
        </p>
      </section>
      <section>
        <h4>交付回执</h4>
        <p v-if="!job.receipts.length" class="muted">暂未签发回执</p>
        <p v-for="item in job.receipts" :key="item.回执号" class="artifact" data-state="回执">
          {{ item.回执号 }} · {{ item.产物编号 }} · {{ item.版本 }} · {{ item.审批 }}
        </p>
      </section>
    </div>

    <form class="answer-lookup" @submit.prevent="lookupAnswer">
      <label>
        <span>按原办理标识查回已答复结果</span>
        <input v-model="answerRequestId" data-testid="delivery-answer-request" placeholder="原请求标识" />
      </label>
      <button class="btn" type="submit" data-testid="delivery-answer-lookup" :disabled="busy">查回答复</button>
    </form>
  </aside>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'

import {
  deliverJob,
  getDeliveryAnswer,
  getDeliveryJob,
  prepareDelivery,
  restoreJob,
  withdrawJob,
} from '@/api/backend-service'
import type { DeliveryResult } from '@/data/types'

const props = defineProps<{ jobKey: string; initial?: DeliveryResult | null }>()
const emit = defineEmits<{ close: []; updated: [job: DeliveryResult] }>()

const job = ref<DeliveryResult>(props.initial ?? ({} as DeliveryResult))
const busy = ref(false)
const message = ref('')
const lastOk = ref(true)
const replayed = ref(false)
const answerRequestId = ref('')
const form = reactive({ target_format: '', resolution: '', identity: '' })

const deliveredArtifacts = computed(() => (job.value.artifacts ?? []).filter((item) => item.状态 === '已交付'))
const reviewArtifacts = computed(() =>
  (job.value.artifacts ?? []).filter((item) => item.状态 !== '已交付'),
)
const checks = computed(() => {
  const raw = job.value.checks ?? {}
  return Object.entries(raw).map(([key, value]) => ({ key, ...value }))
})

function apply(payload: DeliveryResult) {
  job.value = payload
  message.value = payload.message ?? ''
  lastOk.value = Boolean(payload.ok)
  replayed.value = Boolean(payload.replayed)
  if (payload.目标格式) form.target_format = payload.目标格式
  if (payload.分辨率) form.resolution = payload.分辨率
}

async function reload() {
  try {
    apply(await getDeliveryJob(props.jobKey))
  } catch (error) {
    message.value = error instanceof Error ? error.message : '办理状态读取失败'
    lastOk.value = false
  }
}

function requestId(action: string): string {
  // 同一办理 + 同一动作的请求标识在响应丢失时沿用，重试即可拿回原答复。
  const storageKey = `digital-request:${props.jobKey}:${action}`
  let id = sessionStorage.getItem(storageKey)
  if (!id) {
    id = `${action}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`
    sessionStorage.setItem(storageKey, id)
  }
  return id
}

function clearRequestId(action: string) {
  sessionStorage.removeItem(`digital-request:${props.jobKey}:${action}`)
}

async function run(action: 'prepare' | 'deliver' | 'withdraw' | 'restore') {
  busy.value = true
  const rid = requestId(action)
  const payload = {
    request_id: rid,
    target_format: form.target_format || undefined,
    resolution: form.resolution || undefined,
    identity: form.identity || undefined,
  }
  try {
    const result =
      action === 'prepare'
        ? await prepareDelivery(props.jobKey, payload)
        : action === 'deliver'
          ? await deliverJob(props.jobKey, payload)
          : action === 'withdraw'
            ? await withdrawJob(props.jobKey, payload)
            : await restoreJob(props.jobKey, payload)
    clearRequestId(action)
    apply(result)
    emitUpdated(result)
  } catch (error) {
    // 网络中断时保留请求标识，便于按原标识重试拿回同一答复。
    message.value = error instanceof Error ? error.message : '办理失败，可重试'
    lastOk.value = false
  } finally {
    busy.value = false
  }
}

function emitUpdated(result: DeliveryResult) {
  // 让父工作台同步最新行状态。
  emit('updated', result)
}

function prepare() {
  return run('prepare')
}
function deliver() {
  return run('deliver')
}
function withdraw() {
  return run('withdraw')
}
function restore() {
  return run('restore')
}

async function lookupAnswer() {
  if (!answerRequestId.value.trim()) return
  busy.value = true
  try {
    const result = await getDeliveryAnswer(props.jobKey, answerRequestId.value.trim())
    apply(result)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '查回答复失败'
    lastOk.value = false
  } finally {
    busy.value = false
  }
}

watch(
  () => props.jobKey,
  () => {
    form.target_format = ''
    form.resolution = ''
    form.identity = ''
    void reload()
  },
  { immediate: !props.initial },
)

if (props.initial) apply(props.initial)
</script>

<style scoped>
.delivery-panel { border: 1px solid var(--border); border-radius: 12px; background: #fff; padding: 16px; margin: 16px 0; }
.delivery-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.delivery-head h3 { margin: 0 0 4px; }
.delivery-summary { display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; color: var(--muted); margin: 10px 0; }
.pill { padding: 2px 8px; border-radius: 999px; background: #e6ede7; color: #163e32; }
.pill[data-status='已交付'] { background: #dce9cc; }
.pill[data-status='已撤回'] { background: #f3dede; color: #8a2c2c; }
.delivery-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin: 10px 0; }
.delivery-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.delivery-form .wide { flex: 1 1 260px; }
.delivery-form input, .answer-lookup input { padding: 8px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.delivery-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.delivery-message { font-size: 13px; margin: 10px 0; }
.delivery-message.error { color: #b42318; }
.replay-tag { color: #ab6e29; }
.checks { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; margin: 10px 0; }
.check-item { border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; font-size: 12px; }
.check-item[data-ok='true'] { border-color: #8ab27a; background: #f3f8ee; }
.check-item[data-ok='false'] { border-color: #d7a3a3; background: #fbf0f0; }
.check-item small { color: var(--muted); }
.delivery-lists { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-top: 8px; }
.delivery-lists h4 { margin: 0 0 6px; font-size: 13px; }
.artifact { font-size: 12px; padding: 6px 8px; border: 1px dashed var(--border); border-radius: 6px; margin: 0 0 6px; }
.artifact[data-state='已交付'], .artifact[data-state='回执'] { border-style: solid; background: #f3f8ee; }
.muted { color: var(--muted); font-size: 12px; }
.answer-lookup { display: flex; gap: 10px; align-items: flex-end; margin-top: 12px; flex-wrap: wrap; }
.answer-lookup label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
</style>
