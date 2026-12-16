import apiClient from './client'
import type { ReportResponse } from '../types'

// Day 6: report query (PRD V1.1 section 11.3).
export async function getReport(reportId: string): Promise<ReportResponse> {
  const { data } = await apiClient.get<ReportResponse>(
    `/reports/${encodeURIComponent(reportId)}`,
  )
  return data
}
