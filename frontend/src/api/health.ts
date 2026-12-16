import axios from 'axios'
import type { HealthResponse } from '../types'

// Day 8: /health lives outside /api/v1 (see backend/app/main.py),
// so it cannot go through the /api/v1 client. Dev proxy and
// production nginx both forward /health to the backend
// (frontend/vite.config.ts, frontend/nginx.conf).
const healthClient = axios.create({
  baseURL: '/',
  timeout: 10000,
})

export async function getHealth(): Promise<HealthResponse> {
  const { data } = await healthClient.get<HealthResponse>('/health')
  return data
}
