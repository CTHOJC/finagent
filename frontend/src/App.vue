<template>
  <div class="app">
    <header>
      <h1>FinAgent</h1>
      <nav>
        <RouterLink to="/">工作台</RouterLink>
        <RouterLink to="/admin/mcp">MCP 管理</RouterLink>
      </nav>
    </header>
    <main>
      <RouterView />
    </main>
    <footer>本页面仅用于信息整理与研究演示，不构成投资建议。</footer>
  </div>
</template>

<style scoped>
.app {
  font-family: system-ui, -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif;
  max-width: 960px;
  margin: 0 auto;
  padding: 16px;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
nav {
  display: flex;
  gap: 16px;
}
footer {
  margin-top: 32px;
  color: #888;
  font-size: 13px;
}
</style>
