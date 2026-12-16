import { createRouter, createWebHistory } from 'vue-router'
import WorkspaceView from '../views/WorkspaceView.vue'
import TaskDetailView from '../views/TaskDetailView.vue'
import ReportView from '../views/ReportView.vue'
import McpAdminView from '../views/McpAdminView.vue'

// PRD V1.1 section 5.1: 4 pages only. Stock detail is merged into
// the task/report pages; no separate /stocks/:symbol page in MVP.
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'workspace', component: WorkspaceView },
    { path: '/tasks/:taskId', name: 'task-detail', component: TaskDetailView, props: true },
    { path: '/reports/:reportId', name: 'report', component: ReportView, props: true },
    { path: '/admin/mcp', name: 'mcp-admin', component: McpAdminView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

export default router
