<template>
  <section>
    <h2>工作台与分析</h2>
    <p>输入股票代码或名称，搜索后发起智能分析。（Day 3：搜索已接 MCP Gateway，A→B→Mock 降级；Mock 结果会标注“模拟数据”，价格为空，不作真实行情。）</p>
    <div class="row">
      <el-input v-model="query" placeholder="例如：600519.SH 或 贵州茅台" clearable @keyup.enter="onSearch" />
      <el-button type="primary" :loading="loading" @click="onSearch">搜索</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" show-icon class="alert" />
    <div v-if="searched && !loading && !error">
      <p v-if="items.length === 0">暂无结果。请确认后端服务已启动，或等待 Day 2 接入真实数据源。</p>
      <ul v-else>
        <li v-for="item in items" :key="item.symbol">
          {{ item.symbol }} — {{ item.name }}（{{ item.exchange }}）
          <el-button
            type="primary"
            size="small"
            :loading="creating"
            :disabled="creating"
            @click="onCreateTask(item.symbol)"
          >
            发起综合研究
          </el-button>
        </li>
      </ul>
    </div>
    <h3>最近任务</h3>
    <p v-if="lastTaskId">
      <RouterLink :to="`/tasks/${lastTaskId}`">{{ lastTaskId }}</RouterLink>
    </p>
    <p v-else>暂无任务。搜索股票后点击“发起综合研究”即可创建。</p>
    <h3>公告/财报知识库（RAG）</h3>
    <p>
      上传少量公告/财报 PDF（或 .txt/.md）后，综合研究会检索并在报告中
      引用原文片段。合成夹具必须选「合成夹具」，报告里会保留标注，
      不会冒充真实公告。
    </p>
    <div class="row">
      <el-input
        v-model="ragSymbol"
        placeholder="股票代码，如 600519.SH"
        clearable
      />
      <el-select v-model="ragSourceLabel" style="width: 140px">
        <el-option label="用户上传" value="user_upload" />
        <el-option label="合成夹具" value="synthetic_fixture" />
      </el-select>
      <input
        ref="ragFileInput"
        type="file"
        accept=".pdf,.txt,.md,.markdown"
        @change="onRagFileChange"
      />
      <el-button
        type="primary"
        :loading="ragUploading"
        :disabled="!ragFile || !ragSymbol.trim()"
        @click="onUploadRag"
      >
        上传并索引
      </el-button>
    </div>
    <el-alert v-if="ragError" :title="ragError" type="error" show-icon class="alert" />
    <el-alert v-if="ragNote" :title="ragNote" type="success" show-icon class="alert" />
    <ul v-if="ragDocuments.length > 0">
      <li v-for="doc in ragDocuments" :key="doc.document_id">
        {{ doc.symbol }} — {{ doc.title }}（{{ doc.filename }}，
        {{ doc.page_count }} 页 / {{ doc.chunk_count }} 片段，
        {{ doc.source_label === 'synthetic_fixture' ? '合成夹具' : '用户上传' }}，
        {{ doc.embedding_kind === 'lexical' ? '词法检索' : '语义检索' }}）
        <el-button size="small" @click="onDeleteRag(doc.document_id)">
          删除
        </el-button>
      </li>
    </ul>
    <p v-else>暂无已索引文档。无文档时 RAG 章节会标注暂不可用，不会编造引用。</p>
    <h3>系统状态</h3>
    <p v-if="healthFailed">健康状态暂不可用：后端未启动或请求失败。</p>
    <ul v-else-if="health">
      <li v-for="(value, key) in health.dependencies" :key="key">
        {{ depLabel(key) }}：{{ statusLabel(value) }}
      </li>
    </ul>
    <p v-else>正在加载健康状态…</p>
    <p v-if="health && health.dependencies['mcp_provider'] === 'degraded'">
      MCP 降级表示当前只有 Mock 数据，无真实行情。
    </p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getHealth } from '../api/health'
import { createAnalysisTask } from '../api/tasks'
import {
  deleteRagDocument,
  listRagDocuments,
  uploadRagDocument,
} from '../api/rag'
import type { RagDocumentResponse } from '../types'
import { searchStocks } from '../api/stocks'
import type { HealthResponse, StockSearchItem } from '../types'

const router = useRouter()
const query = ref('')
const items = ref<StockSearchItem[]>([])
const loading = ref(false)
const searched = ref(false)
const error = ref('')
const creating = ref(false)
const health = ref<HealthResponse | null>(null)
const healthFailed = ref(false)

// Day 8: live dependency status from GET /health (backend Day 1
// contract, now actually checked instead of hardcoded "unknown").
const depLabels: Record<string, string> = {
  mysql: 'MySQL 数据库',
  redis: 'Redis 缓存/队列',
  celery_worker: 'Celery Worker',
  mcp_provider: 'MCP 数据源',
}
const statusLabels: Record<string, string> = {
  ok: '正常',
  degraded: '降级',
  down: '不可用',
  unknown: '未知',
}

function depLabel(key: string): string {
  return depLabels[key] ?? key
}

function statusLabel(value: string): string {
  return statusLabels[value] ?? value
}

// Day 12 RAG knowledge base management.
const ragSymbol = ref('')
const ragSourceLabel = ref<'user_upload' | 'synthetic_fixture'>('user_upload')
const ragFile = ref<File | null>(null)
const ragFileInput = ref<HTMLInputElement | null>(null)
const ragUploading = ref(false)
const ragError = ref('')
const ragNote = ref('')
const ragDocuments = ref<RagDocumentResponse[]>([])

function onRagFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  ragFile.value = input.files?.[0] ?? null
}

async function refreshRagDocuments() {
  try {
    ragDocuments.value = await listRagDocuments()
  } catch {
    // Backend down or RAG unavailable: the health section and
    // upload error surface say so; listing stays empty.
    ragDocuments.value = []
  }
}

async function onUploadRag() {
  if (!ragFile.value || !ragSymbol.value.trim()) return
  ragUploading.value = true
  ragError.value = ''
  ragNote.value = ''
  try {
    const doc = await uploadRagDocument(
      ragFile.value,
      ragSymbol.value.trim(),
      '',
      ragSourceLabel.value,
    )
    ragNote.value =
      `已索引《${doc.title}》：${doc.page_count} 页 / ` +
      `${doc.chunk_count} 片段（${doc.embedding_kind === 'lexical' ? '词法检索' : '语义检索'}）。`
    ragFile.value = null
    if (ragFileInput.value) ragFileInput.value.value = ''
    await refreshRagDocuments()
  } catch (err) {
    ragError.value =
      err instanceof Error ? err.message : '上传失败，请稍后重试。'
  } finally {
    ragUploading.value = false
  }
}

async function onDeleteRag(documentId: string) {
  ragError.value = ''
  try {
    await deleteRagDocument(documentId)
    await refreshRagDocuments()
  } catch (err) {
    ragError.value =
      err instanceof Error ? err.message : '删除失败，请稍后重试。'
  }
}

onMounted(async () => {
  void refreshRagDocuments()
  try {
    health.value = await getHealth()
  } catch {
    // Backend down: show the fallback line, not a broken page.
    healthFailed.value = true
  }
})
const lastTaskId = ref(
  typeof localStorage !== 'undefined'
    ? localStorage.getItem('finagent:lastTaskId') || ''
    : '',
)

async function onSearch() {
  if (!query.value.trim()) {
    error.value = '请输入股票代码或名称。'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await searchStocks(query.value.trim())
    items.value = result.items
    searched.value = true
  } catch (err) {
    error.value = err instanceof Error ? err.message : '搜索失败，请稍后重试。'
  } finally {
    loading.value = false
  }
}

async function onCreateTask(symbol: string) {
  creating.value = true
  error.value = ''
  try {
    const task = await createAnalysisTask({
      symbol,
      task_type: 'comprehensive',
      modules: ['market', 'financial', 'news', 'rag'],
    })
    lastTaskId.value = task.task_id
    try {
      localStorage.setItem('finagent:lastTaskId', task.task_id)
    } catch {
      // localStorage unavailable (private mode etc.): the link is
      // best-effort, the task itself was created.
    }
    await router.push(`/tasks/${task.task_id}`)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '创建任务失败，请稍后重试。'
  } finally {
    creating.value = false
  }
}
</script>

<style scoped>
.row {
  display: flex;
  gap: 8px;
  max-width: 560px;
}
.alert {
  margin-top: 12px;
}
</style>
