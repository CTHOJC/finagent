import apiClient from './client'
import type { QuoteResponse, StockSearchResponse } from '../types'

export async function searchStocks(q: string): Promise<StockSearchResponse> {
  const { data } = await apiClient.get<StockSearchResponse>('/stocks/search', {
    params: { q },
  })
  return data
}

export async function getQuote(symbol: string): Promise<QuoteResponse> {
  const { data } = await apiClient.get<QuoteResponse>(
    `/stocks/${encodeURIComponent(symbol)}/quote`,
  )
  return data
}
