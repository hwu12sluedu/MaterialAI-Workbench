# RVE 研究任务服务 API

`material_ai_workbench.rve_study_service` 是科学内核与客户端之间的产品服务层。它不实现均匀化或机器学习算法，而是负责研究发现、状态汇总、后台互斥、断点续跑和证据导出。

## 1. 创建与发现

```python
from material_ai_workbench.rve_pilot import RVEPilotConfig
from material_ai_workbench.rve_study_service import (
    RVE_STUDIES_ROOT,
    create_rve_study,
    list_rve_studies,
)

snapshot = create_rve_study(
    RVEPilotConfig(
        name="my_rve_study",
        output_dir=RVE_STUDIES_ROOT,
        cpus=4,
        run_plate_validation=False,
    )
)

for path in list_rve_studies():
    print(path)
```

创建计划不会调用 Abaqus。

## 2. 读取统一快照

```python
from material_ai_workbench.rve_study_service import load_rve_study

snapshot = load_rve_study("workspace/rve_pilots/<study>")
print(snapshot.completed_count, snapshot.total_samples)
print(snapshot.accepted_training_count)
print(snapshot.metrics)
```

`RVEStudySnapshot` 主要字段：

| 字段 | 含义 |
|---|---|
| `samples` | 计划中的全部样本 |
| `status_counts` | 各样本状态数量 |
| `completed_count` | 已求解且终态样本数 |
| `remaining_count` | 需要续跑的样本数 |
| `accepted_training_count` | 可用于训练的有限元标签数 |
| `metrics` | 代理模型指标 |
| `unseen_prediction` | 未见结构九常数 |
| `plate_validation` | 两套带孔板对比 |
| `action` | 最近一次后台任务状态 |

读取函数对正在原子更新的 JSON 做短时重试，适合页面刷新。

## 3. 启动后台动作

```python
from material_ai_workbench.rve_study_service import (
    ACTION_ANALYZE,
    ACTION_RUN_NEXT,
    ACTION_RUN_REMAINING,
    ACTION_VALIDATE_PLATE,
    start_rve_study_action,
)

task = start_rve_study_action(snapshot.run_dir, ACTION_RUN_NEXT)
print(task["task_id"], task["status"])
```

动作含义：

| 常量 | 行为 |
|---|---|
| `ACTION_RUN_NEXT` | 运行一个剩余 RVE，不训练 |
| `ACTION_RUN_REMAINING` | 运行全部剩余 RVE，不训练 |
| `ACTION_ANALYZE` | 重建数据集并训练/评估代理模型 |
| `ACTION_VALIDATE_PLATE` | 只重跑成对带孔板验证 |

同一客户端进程一次只允许一个 RVE 后台动作。调用立即返回，实际工作由守护线程执行，状态写入研究目录中的 `workbench_task.json`。

## 4. 等待与状态

```python
from material_ai_workbench.rve_study_service import (
    load_rve_action_status,
    wait_for_rve_study_action,
)

current = load_rve_action_status(snapshot.run_dir)
finished = wait_for_rve_study_action(
    snapshot.run_dir,
    timeout_seconds=600,
)
```

`wait_for_rve_study_action` 主要用于测试或 CLI 集成；Streamlit 页面应轮询快照，不应阻塞主线程。

任务状态：

```text
idle -> queued -> running -> completed
                         -> failed
                         -> interrupted
```

若客户端重启时发现遗留的 `queued/running` 状态且本进程没有对应线程，会标记为 `interrupted`。这不会修改 RVE 样本状态。

## 5. UI 表格助手

```python
from material_ai_workbench.rve_study_service import (
    plate_comparison_rows,
    selected_model_rows,
    unseen_material_rows,
)

model_table = selected_model_rows(snapshot.metrics)
material_table = unseen_material_rows(snapshot.unseen_prediction)
plate_table = plate_comparison_rows(snapshot.plate_validation)
```

这些函数只做固定字段的展示层扁平化，不参与模型训练。

## 6. 导出审计证据

```python
from pathlib import Path

from material_ai_workbench.rve_study_service import build_rve_evidence_archive

payload = build_rve_evidence_archive(snapshot.run_dir)
Path("rve_evidence.zip").write_bytes(payload)
```

归档采用白名单，包含 CSV/JSON/Markdown/PNG 和各样本质量摘要；明确排除：

```text
*.odb
*.cae
*.inp
*.pkl
```

## 7. 进程边界

- 后台线程用于保持桌面页面响应，不是分布式队列；
- 关闭客户端会中断 Python 编排，但已经提交的 Abaqus 进程可能仍由 Abaqus 自身继续处理；
- 再次启动后应以 `pilot_plan.json`、Abaqus 状态文件和样本目录为准；
- 后续生产版将把取消、进程树跟踪和许可证感知调度纳入统一 Job 服务。
