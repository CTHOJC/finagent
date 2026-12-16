import apiClient from './client'
import type {
  CreateTaskRequest,
  CreateTaskResponse,
  TaskEventResponse,
  TaskStatusResponse,
} from '../types'

// Day 3: task create / status / events (PRD V1.1 section 11.3).
// Idempotency-Key is generated per submission so a double-click
// or retry returns the same task instead of creating a duplicate.
export async function createAnalysisTask(
  payload: CreateTaskRequest,
): Promise<CreateTaskResponse> {
  const idempotencyKey =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `key_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
  const { data } = await apiClient.post<CreateTaskResponse>(
    '/analysis/tasks',
    payload,
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )
  return data
}

export async function getTaskStatus(taskId: string): Promise<TaskStatusResponse> {
  const { data } = await apiClient.get<TaskStatusResponse>(
    `/tasks/${encodeURIComponent(taskId)}`,
  )
  return data
}

export async function getTaskEvents(taskId: string): Promise<TaskEventResponse[]> {
  const { data } = await apiClient.get<TaskEventResponse[]>(
    `/tasks/${encodeURIComponent(taskId)}/events`,
  )
  return data
}

// Day 12 SSE (PRD 11.3): subscribe to the task event stream.
// The same endpoint returns JSON without the event-stream
// Accept header, so getTaskEvents above remains the polling
// fallback. EventSource reconnects automatically and resends
// Last-Event-ID; the server resumes after that id and closes
// the stream once the task is terminal and flushed, so the
// caller must close on terminal status instead of letting the
// browser reconnect forever. onError fires on every drop --
// the caller decides when to give up and fall back to polling.
export const TASK_EVENT_TYPES = [
  'task_created',
  'dispatch_failed',
  'status_changed',
  'step_completed',
  'step_failed',
  'step_skipped',
  'task_started',
  'plan_created',
  'agent_started',
  'tool_called',
  'tool_completed',
  'agent_completed',
  'review_completed',
  'report_generated',
  'task_failed',
] as const

export interface TaskStreamEvent extends TaskEventResponse {
  task_id: string
  status: string
  progress: number
  current_step: string | null
}

export function subscribeTaskEvents(
  taskId: string,
  handlers: {
    onEvent: (event: TaskStreamEvent) => void
    onError?: () => void
    onOpen?: () => void
  },
): () => void {
  const base = import.meta.env.VITE_API_BASE_URL || '/api/v1'
  const source = new EventSource(
    `${base}/tasks/${encodeURIComponent(taskId)}/events`,
  )
  const listener = (raw: MessageEvent) => {
    try {
      handlers.onEvent(JSON.parse(raw.data) as TaskStreamEvent)
    } catch {
      // A malformed frame must not kill the subscription.
    }
  }
  for (const type of TASK_EVENT_TYPES) {
    source.addEventListener(type, listener)
  }
  source.onmessage = listener
  source.onopen = () => handlers.onOpen?.()
  source.onerror = () => handlers.onError?.()
  return () => source.close()
}
