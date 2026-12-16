import apiClient from './client'
import type { RagDocumentResponse, RagSearchResponse } from '../types'

// Day 12 RAG restricted edition: upload announcement /
// financial-report documents, list / delete them, and search
// cited chunks. source_label is chosen by the uploader and
// stays attached to every citation.
export async function uploadRagDocument(
  file: File,
  symbol: string,
  title: string,
  sourceLabel: 'user_upload' | 'synthetic_fixture',
): Promise<RagDocumentResponse> {
  const form = new FormData()
  form.append('file', file)
  form.append('symbol', symbol)
  form.append('title', title)
  form.append('source_label', sourceLabel)
  const { data } = await apiClient.post<RagDocumentResponse>(
    '/rag/documents',
    form,
    { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120000 },
  )
  return data
}

export async function listRagDocuments(
  symbol?: string,
): Promise<RagDocumentResponse[]> {
  const { data } = await apiClient.get<RagDocumentResponse[]>(
    '/rag/documents',
    { params: symbol ? { symbol } : {} },
  )
  return data
}

export async function deleteRagDocument(documentId: string): Promise<void> {
  await apiClient.delete(`/rag/documents/${encodeURIComponent(documentId)}`)
}

export async function searchRag(
  symbol: string,
  query: string,
  topK = 4,
): Promise<RagSearchResponse> {
  const { data } = await apiClient.post<RagSearchResponse>('/rag/search', {
    symbol,
    query,
    top_k: topK,
  })
  return data
}
