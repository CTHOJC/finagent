<template>
  <section>
    <h2>分析任务详情</h2>
    <p>任务 ID：{{ taskId }}</p>
    <el-alert v-if="error" :title="error" type="error" show-icon class="alert" />
    <div v-else-if="status">
      <p>
        状态：{{ status.status }}　进度：{{ status.progress }}%
        <span v-if="status.current_step">　当前步骤：{{ status.current_step }}</span>
      </p>
      <p v-if="status.total_tokens !== undefined || status.cost_usd !== undefined">
        Token：{{ status.total_tokens ?? '—' }}　成本：{{ costText }}
        <span v-if="status.cost_basis">（{{ status.cost_basis }}）</span>
      </p>
      <el-progress :percentage="status.progress" :status="progressStatus" />
      <el-alert
        v-if="skippedSteps.length > 0"
        :title="`部分数据暂不可用：${skippedSteps.map((s) => s.name).join('、')}，报告将标注缺失，不会用模拟数字补全。`"
        type="warning"
        show-icon
        class="alert"
      />
      <h3>步骤</h3>
      <ul>
        <li v-for="step in status.steps" :key="step.name">
          {{ step.name }} — {{ stepLabel(step.status) }}
          <span v-if="step.status === 'skipped'">（数据暂不可用）</span>
          <span v-if="step.started_at">（{{ step.started_at }}）</span>
        </li>
      </ul>
      <h3>事件</h3>
      <p v-if="streamNote">{{ streamNote }}</p>
      <ul v-if="events.length > 0">
        <li v-for="(event, index) in events" :key="index">
          {{ event.created_at }}　{{ event.event_type
          }}<span v-if="event.step"> / {{ event.step }}</span>
          <span v-if="event.message"> — {{ event.message }}</span>
        </li>
      </ul>
      <p v-else>暂无事件。</p>
      <p v-if="status.status === 'PENDING'">
        任务已创建，等待 Worker 接手。若长时间停留在 PENDING，请检查
        Redis / Worker 是否在运行（后端事件里会记录 dispatch_failed）。
      </p>
      <p v-if="status.status === 'SUCCEEDED' && status.report_id">
        <RouterLink :to="`/reports/${status.report_id}`">查看研究报告 →</RouterLink>
      </p>
    </div>
    <p v-else>加载中…</p>
    <RouterLink to="/">返回工作台</RouterLink>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  getTaskEvents,
  getTaskStatus,
  subscribeTaskEvents,
  type TaskStreamEvent,
} from '../api/tasks'
import type { TaskEventResponse, TaskStatusResponse } from '../types'

const props = defineProps<{ taskId: string }>()

const status = ref<TaskStatusResponse | null>(null)
const events = ref<TaskEventResponse[]>([])
const error = ref('')
const progressStatus = ref<'' | 'success' | 'exception'>('')
const streamNote = ref('')

// Day 5: step statuses in Chinese, so "skipped" (data unavailable)
// reads as a data gap, not a failure. Unavailable steps are
// reported as missing, never filled in with mock figures.
const STEP_LABELS: Record<string, string> = {
  pending: '待处理',
  running: '进行中',
  completed: '已完成',
  failed: '失败',
  skipped: '暂不可用',
}
function stepLabel(status: string): string {
  return STEP_LABELS[status] ?? status
}
const skippedSteps = computed(() =>
  (status.value?.steps ?? []).filter((s) => s.status === 'skipped'),
)

// Day 8: per-task LLM cost from GET /tasks/{id}. cost_usd is null
// when the model is unpriced (reason in cost_basis); Mock mode
// reports 0 tokens / $0.00.
const costText = computed(() => {
  const cost = status.value?.cost_usd
  if (cost === null || cost === undefined) return '未计价'
  return `$${cost.toFixed(4)}`
})

const TERMINAL = ['SUCCEEDED', 'FAILED', 'CANCELLED']
let timer: ReturnType<typeof setInterval> | null = null
let closeStream: (() => void) | null = null
let streamErrors = 0
const seenEventIds = new Set<number>()

function applyStatus(next: TaskStatusResponse) {
  status.value = next
  progressStatus.value =
    next.status === 'SUCCEEDED'
      ? 'success'
      : next.status === 'FAILED'
        ? 'exception'
        : ''
}

async function refreshStatus() {
  applyStatus(await getTaskStatus(props.taskId))
}

async function refresh() {
  try {
    await refreshStatus()
    const fetched = await getTaskEvents(props.taskId)
    events.value = fetched
    for (const e of fetched) {
      if (e.id != null) seenEventIds.add(e.id)
    }
    error.value = ''
    if (status.value && TERMINAL.includes(status.value.status)) {
      stopAll()
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : '任务查询失败，请稍后重试。'
    stopAll()
  }
}

// Day 12 SSE (PRD 11.3): live events replace 2-3s polling.
// EventSource auto-reconnects with Last-Event-ID after a drop;
// the server closes the stream once the task is terminal, so
// on terminal status we close our side too. If the stream
// keeps failing (proxy without SSE support, backend down),
// fall back to the original polling instead of going dark.
function startStream() {
  streamNote.value = '实时事件连接中…'
  closeStream = subscribeTaskEvents(props.taskId, {
    onOpen: () => {
      streamErrors = 0
      streamNote.value = '实时事件已连接（SSE）。'
    },
    onEvent: (event: TaskStreamEvent) => {
      if (event.id != null) {
        if (seenEventIds.has(event.id)) return
        seenEventIds.add(event.id)
      }
      events.value = [...events.value, event]
      void refreshStatus()
        .then(() => {
          if (status.value && TERMINAL.includes(status.value.status)) {
            stopAll()
            streamNote.value = '任务已结束，实时事件已关闭。'
          }
        })
        .catch(() => undefined)
    },
    onError: () => {
      if (status.value && TERMINAL.includes(status.value.status)) {
        stopAll()
        return
      }
      streamErrors += 1
      if (streamErrors >= 3) {
        streamNote.value = '实时事件连接失败，已切换为轮询。'
        closeStream?.()
        closeStream = null
        startPolling()
      } else {
        streamNote.value = '实时事件断开，正在自动重连…'
      }
    },
  })
}

function startPolling() {
  if (timer !== null) return
  void refresh()
  timer = setInterval(() => void refresh(), 2500)
}

function stopAll() {
  if (timer !== null) {
    clearInterval(timer)
    timer = null
  }
  closeStream?.()
  closeStream = null
}

onMounted(async () => {
  try {
    await refresh()
  } catch {
    return
  }
  if (status.value && !TERMINAL.includes(status.value.status)) {
    startStream()
  }
})

onUnmounted(() => stopAll())
</script>

<style scoped>
.alert {
  margin: 12px 0;
}
</style>
