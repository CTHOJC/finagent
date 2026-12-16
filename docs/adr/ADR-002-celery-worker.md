# ADR-002 — Celery + Redis 独立 Worker，不用 FastAPI BackgroundTasks

- 状态：已接受（Accepted），2026-11-18 落地，2026-11-24 记录
- 相关：PRD V1.1 §3.4、§9；`backend/app/worker/`；`docker-compose.yml`

## 背景

分析任务是长耗时多步工作（LangGraph 图执行 + LLM 调用），不能占住 API
进程；同时任务需要可重试、可恢复、可横向扩展，且失败后状态必须如实
持久化，而不是谎报成功。

## 决定

- 任务执行由独立的 Celery Worker 进程承担，Redis 做 broker 与 result
  backend；API 只负责建任务、查状态，绝不在请求进程里跑分析。
- `POST /analysis/tasks` 支持 `Idempotency-Key`，重复 Key 返回 409；
  任务有 6 步计划与状态机，600 秒超时可恢复；Worker 在每步后持久化
  进度（如 market 步后仍停 RUNNING 30%，Reviewer 80 / 报告 95），
  不谎报 SUCCEEDED。
- Worker 与 backend 共用同一镜像与同一 `backend/.env`（docker-compose
  的 `env_file` 配置），保证两端配置一致。

## 后果

- 好处：API 与执行解耦；任务可重试、可观测进度；部署时 Worker 可独立
  扩容。
- 代价：本地开发多一个进程与 Redis 依赖；本机无 Redis/MySQL 时 Worker
  无法独立运行验证。
- 未解决：真实 Celery Worker + Redis 尚未独立运行验证，待 Day 9 Docker
  Compose 验证（`docker compose up --build` 后 `curl /health` 与跑一个
  真实任务确认）。
