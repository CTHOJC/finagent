# RAG 示例文档（合成夹具）

本目录两份文档均为**合成夹具**：公司、数字、事项全部虚构，只用于演示
FinAgent RAG 受限版的上传 → 切分 → 检索 → 引用链路，**不是真实公告**，
不得作为任何投资或研究依据。

使用：在工作台「公告/财报知识库」区选择文件、填股票代码、来源选
「合成夹具」上传；或用 API：

```bash
curl -F file=@samples/rag/合成夹具-年度报告摘要.md \
     -F symbol=600519.SH -F source_label=synthetic_fixture \
     http://localhost:8000/api/v1/rag/documents
```

上传后发起包含 rag 模块的综合研究，报告「五、新闻与公告」章节会带
引用（标题 + 页码 + 原文片段），并保留「合成夹具，非真实公告」标注。
