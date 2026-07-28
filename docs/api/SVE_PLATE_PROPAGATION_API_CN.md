# SVE 材料卡三维带孔板传播 API

模块：`material_ai_workbench.sve_plate_propagation`

## 1. 创建

```python
from pathlib import Path

from material_ai_workbench.sve_plate_propagation import (
    SVEPlatePropagationConfig,
    create_sve_plate_propagation,
)

run = create_sve_plate_propagation(
    SVEPlatePropagationConfig(
        parameter_study_dir=Path("<validated_parameter_study>"),
        mesh_size=2.0,
        cpus=2,
    )
)
```

创建阶段验证参数代理结果、重建挑战组材料卡、检查正定性，并生成四套
Abaqus 建模和 ODB 后处理脚本，不提交 Job。

## 2. 运行与恢复

```python
from material_ai_workbench.sve_plate_propagation import (
    run_sve_plate_propagation,
)

partial = run_sve_plate_propagation(
    run.run_dir,
    max_cases=1,
    analyze=False,
)

completed = run_sve_plate_propagation(
    partial.run_dir,
    analyze=True,
)
```

已完成结构 Job 不会重复运行。若有效 `plate_odb_summary.json` 已存在，流程
会恢复该结果，即使上一次兼容后处理步骤返回非零。

## 3. 单独分析

```python
from material_ai_workbench.sve_plate_propagation import (
    analyze_sve_plate_propagation,
)

run = analyze_sve_plate_propagation(run.run_dir)
print(run.result["plate_propagation_verified"])
```

四个结构 Job 必须全部完成。

## 4. 后台任务

```python
from material_ai_workbench.sve_plate_propagation import (
    ACTION_RUN_NEXT,
    ACTION_RUN_REMAINING,
    ACTION_ANALYZE,
    start_sve_plate_propagation_action,
)

task = start_sve_plate_propagation_action(
    run.run_dir,
    ACTION_RUN_REMAINING,
)
```

状态查询：

```python
from material_ai_workbench.sve_plate_propagation import (
    load_sve_plate_propagation_task_status,
    wait_for_sve_plate_propagation_task,
)
```

## 5. 查询

```python
from material_ai_workbench.sve_plate_propagation import (
    list_sve_plate_propagations,
    load_sve_plate_propagation,
)

runs = list_sve_plate_propagations()
latest = load_sve_plate_propagation(runs[0])
```

主要属性：

| 属性 | 内容 |
|---|---|
| `cases` | 四个 Job 的材料卡、脚本、状态和响应 |
| `completed_count` | 已完成结构 Job 数 |
| `remaining_count` | 剩余 Job 数 |
| `result` | 误差与质量门 |
| `comparison_path` | 响应对照 CSV |
| `plot_path` | 真值/代理柱状图 |
| `report_path` | 中文报告 |
| `task` | 后台任务状态 |

## 6. CLI

```powershell
materialai-sve-plate-propagation --create `
  --parameter-study-dir "<parameter_study>"

materialai-sve-plate-propagation --run-dir "<run_dir>" --run-next
materialai-sve-plate-propagation --run-dir "<run_dir>" --run-all
materialai-sve-plate-propagation --run-dir "<run_dir>" --analyze
```

## 7. 结果文件

```text
sve_plate_propagation_plan.json
sve_plate_propagation_result.json
sve_plate_propagation_comparison.csv
sve_plate_propagation_comparison.png
sve_plate_propagation_report_cn.md
challenge_01_surrogate_prediction/
challenge_01_rve_truth/
challenge_02_surrogate_prediction/
challenge_02_rve_truth/
```

每个案例目录保留材料卡、建模脚本、INP、ODB、求解日志和提取摘要。

## 8. 异常

- 参数代理未通过：`ValueError`
- 挑战预测目标缺失：`ValueError`
- 材料卡无法投影到正定区域：`HomogenizationDataError`
- Abaqus 或 ODB 结果不完整：`RuntimeError`
- 配对案例缺失：`RuntimeError`
- 后台任务冲突：`RuntimeError`
