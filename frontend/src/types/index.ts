// TypeScript types aligned with backend Pydantic schemas
// (backend/app/schemas/*, PRD V1.1 section 3.1). Contract frozen Day 1;
// any field change must update both sides and be logged in CHANGELOG.md.

export interface ApiErrorBody {
  code: string
  message: string
  request_id: string
}

export interface HealthResponse {
  status: string
  app: string
  dependencies: Record<string, string>
}

export interface StockSearchItem {
  symbol: string
  name: string
  exchange: string
}

export interface StockSearchResponse {
  items: StockSearchItem[]
}

export interface QuoteMetadata {
  source: string
  data_timestamp: string | null
  retrieved_at: string | null
  is_delayed: boolean
  data_mode: 'real' | 'mock' | 'mixed' | string
}

export interface QuoteResponse {
  symbol: string
  name: string
  quote: Record<string, unknown>
  metadata: QuoteMetadata
}

export type TaskStatus = 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED'

export interface CreateTaskRequest {
  symbol: string
  task_type: string
  modules: string[]
}

export interface CreateTaskResponse {
  task_id: string
  status: TaskStatus | string
  created_at: string
}

export interface TaskStep {
  name: string
  status: string
  started_at: string | null
  finished_at: string | null
}

export interface TaskStatusResponse {
  task_id: string
  status: TaskStatus | string
  progress: number
  current_step: string | null
  steps: TaskStep[]
  // Day 6: the persisted report for a SUCCEEDED task, if any.
  report_id?: string | null
  // Day 8: per-task LLM cost, returned by GET /tasks/{id}
  // (backend/app/schemas/task.py). Null when unpriced/unknown.
  total_tokens?: number | null
  cost_usd?: number | null
  cost_basis?: string | null
}

export interface TaskEventResponse {
  // Day 12: event-log row id, shared with the SSE stream cursor.
  id?: number | null
  event_type: string
  step: string | null
  message: string | null
  created_at: string
}

export interface ReportSection {
  title: string
  content: string
  available: boolean
  unavailable_reason: string | null
}

export interface EvidenceItem {
  source: string
  data_timestamp: string | null
  retrieved_at: string | null
  reference: string | null
}

export interface ReportResponse {
  report_id: string
  task_id: string
  symbol: string
  title: string
  summary: string
  sections: ReportSection[]
  evidence: EvidenceItem[]
  warnings: string[]
  disclaimer: string
}

// Day 12 RAG restricted edition (backend/app/schemas/rag.py).
// source_label / embedding_kind stay visible in the UI: a
// synthetic fixture is never presented as a real announcement,
// and lexical retrieval is never presented as semantic search.
export interface RagDocumentResponse {
  document_id: string
  symbol: string
  title: string
  filename: string
  source_label: 'user_upload' | 'synthetic_fixture' | string
  storage_backend: string
  page_count: number
  chunk_count: number
  embedding_model: string
  embedding_kind: 'semantic' | 'lexical' | string
  created_at: string
}

export interface RagCitation {
  document_id: string
  title: string
  filename: string
  symbol: string
  page: number
  chunk_index: number
  excerpt: string
  score: number
  source_label: string
  embedding_kind: string
}

export interface RagSearchResponse {
  symbol: string
  query: string
  embedding_model: string
  embedding_kind: string
  citations: RagCitation[]
}
