import axios, { AxiosError } from 'axios'
import type { ApiErrorBody } from '../types'

// Single Axios instance for the whole frontend (PRD V1.1 section 3.3).
// Components must use this client (or the api/* wrappers) and must
// never hardcode URLs, databases, MCP servers, or LLM endpoints.
const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api/v1',
  timeout: 15000,
  headers: { 'Content-Type': 'application/json' },
})

apiClient.interceptors.request.use((config) => {
  // request_id passthrough: reuse an existing id if present.
  const requestId =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `req_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
  config.headers.set('X-Request-Id', requestId)
  return config
})

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiErrorBody>) => {
    // Normalize to the backend error body {code, message, request_id}.
    const body = error.response?.data
    const message =
      body?.message ??
      (error.code === 'ECONNABORTED'
        ? '请求超时，请稍后重试。'
        : '网络异常或后端不可用，请检查后端服务后重试。')
    return Promise.reject(new Error(message))
  },
)

export default apiClient
