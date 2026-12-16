<template>
  <section>
    <h2>研究报告</h2>
    <el-alert v-if="error" :title="error" type="error" show-icon class="alert" />
    <p v-else-if="loading">报告加载中…</p>
    <div v-else-if="report">
      <h3>{{ report.title }}</h3>
      <p>{{ report.summary }}</p>
      <el-alert
        v-if="report.warnings.length > 0"
        :title="`提醒：${report.warnings.join('；')}`"
        type="warning"
        show-icon
        class="alert"
      />
      <article v-for="section in report.sections" :key="section.title" class="section">
        <h4>{{ section.title }}</h4>
        <p v-if="section.available">{{ section.content }}</p>
        <el-alert
          v-else
          :title="`本节暂不可用：${section.unavailable_reason ?? '数据缺失'}`"
          type="info"
          show-icon
          class="alert"
        />
      </article>
      <h4>证据</h4>
      <ul v-if="report.evidence.length > 0">
        <li v-for="(item, index) in report.evidence" :key="index">
          {{ item.source }}<span v-if="item.reference">（{{ item.reference }}）</span>
          — 数据时间 {{ item.data_timestamp ?? '未记录' }}，抓取时间
          {{ item.retrieved_at ?? '未记录' }}
        </li>
      </ul>
      <p v-else>无可追溯的证据条目。</p>
      <p class="disclaimer">{{ report.disclaimer }}</p>
    </div>
    <p v-else>报告不存在。</p>
    <RouterLink to="/">返回工作台</RouterLink>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getReport } from '../api/reports'
import type { ReportResponse } from '../types'

const props = defineProps<{ reportId: string }>()

const report = ref<ReportResponse | null>(null)
const loading = ref(true)
const error = ref('')

onMounted(async () => {
  try {
    report.value = await getReport(props.reportId)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '报告加载失败，请稍后重试。'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.alert {
  margin: 12px 0;
}
.section {
  margin: 16px 0;
}
.disclaimer {
  color: #909399;
  font-size: 13px;
}
</style>
