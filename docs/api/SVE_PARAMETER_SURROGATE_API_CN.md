# SVE 参数空间代理模型 API

模块：`material_ai_workbench.sve_parameter_surrogate`

## 1. 创建研究

```python
from pathlib import Path

from material_ai_workbench.sve_parameter_surrogate import (
    SVEParameterStudyConfig,
    create_sve_parameter_study,
)

study = create_sve_parameter_study(
    SVEParameterStudyConfig(
        external_validation_result=Path("<external_result.json>"),
        design_point_count=6,
        realizations_per_point=2,
        challenge_realizations=2,
        transverse_elements=48,
        extrusion_elements=2,
        cpus=2,
    )
)
```

创建阶段会生成全部随机周期 SVE 和 Abaqus 输入文件，但不会提交 Job。
传入的外部验证必须存在且 `external_validation_verified=true`。

## 2. 同步运行与恢复

```python
from material_ai_workbench.sve_parameter_surrogate import (
    run_sve_parameter_study,
)

# 先执行一个样本，不训练
study = run_sve_parameter_study(
    study.study_dir,
    max_samples=1,
    analyze=False,
)

# 从持久化状态继续其余样本，完成后自动训练
study = run_sve_parameter_study(
    study.study_dir,
    analyze=True,
)
```

已经标记为 `completed` 的样本不会重复运行。失败样本保留错误、开始时间和
结束时间，修复环境后可从同一研究目录恢复。

## 3. 单独分析

```python
from material_ai_workbench.sve_parameter_surrogate import (
    analyze_sve_parameter_study,
)

study = analyze_sve_parameter_study(study.study_dir)
print(study.result["parameter_surrogate_verified"])
```

只有全部样本完成后才能分析。分析步骤生成数据集、分组交叉验证、模型选择、
挑战组预测、不确定区间、图表和报告。

## 4. 非阻塞客户端 API

```python
from material_ai_workbench.sve_parameter_surrogate import (
    ACTION_ANALYZE,
    ACTION_RUN_NEXT,
    ACTION_RUN_REMAINING,
    load_sve_parameter_task_status,
    start_sve_parameter_action,
)

task = start_sve_parameter_action(study.study_dir, ACTION_RUN_NEXT)
state = load_sve_parameter_task_status(study.study_dir)
```

支持的动作：

| 常量 | 行为 |
|---|---|
| `ACTION_RUN_NEXT` | 运行一个未完成样本 |
| `ACTION_RUN_REMAINING` | 运行剩余样本并训练 |
| `ACTION_ANALYZE` | 对已完成数据重新训练 |

测试或编排代码可使用：

```python
from material_ai_workbench.sve_parameter_surrogate import (
    wait_for_sve_parameter_task,
)

state = wait_for_sve_parameter_task(
    study.study_dir,
    timeout_seconds=3600,
)
```

## 5. 查询对象

```python
from material_ai_workbench.sve_parameter_surrogate import (
    list_sve_parameter_studies,
    load_sve_parameter_study,
)

paths = list_sve_parameter_studies()
study = load_sve_parameter_study(paths[0])
```

`SVEParameterStudy` 主要属性：

| 属性 | 内容 |
|---|---|
| `samples` | 样本计划和状态 |
| `completed_count` | 已完成 SVE 数量 |
| `remaining_count` | 剩余 SVE 数量 |
| `result` | 模型、挑战组与质量门 |
| `dataset_path` | FE 数据集 |
| `model_comparison_path` | 分组 CV 指标 |
| `challenge_path` | 未见参数预测 |
| `learning_curve_path` | 学习曲线数据 |
| `report_path` | 中文结果报告 |
| `task` | 后台任务状态 |

## 6. 模型文件格式

`models/<target>_<model>.pkl` 包含：

```python
{
    "model": fitted_sklearn_model,
    "features": (...),
    "target": "E1",
    "model_name": "ridge",
    "training_design_groups": [...],
    "external_validation_result": "...",
}
```

加载示例：

```python
import pickle

with open("<model.pkl>", "rb") as handle:
    artifact = pickle.load(handle)

prediction = artifact["model"].predict(feature_matrix)
```

调用者必须严格按 `artifact["features"]` 的顺序构造二维特征矩阵。

## 7. CLI

```powershell
materialai-sve-parameter-surrogate --create `
  --external-validation-result "<result.json>"

materialai-sve-parameter-surrogate --study-dir "<dir>" --run-next
materialai-sve-parameter-surrogate --study-dir "<dir>" --run-all
materialai-sve-parameter-surrogate --study-dir "<dir>" --analyze
```

等价模块入口：

```powershell
python -m material_ai_workbench.run_sve_parameter_surrogate --help
```

## 8. 异常与调用约束

- 外部验证缺失或未通过：`ValueError`
- 设计组少于 4：`ValueError`
- 样本未全部完成就分析：`ValueError`
- 训练与挑战组重叠：`RuntimeError`
- Abaqus 标签无效：`RuntimeError`
- 同一进程重复启动后台任务：`RuntimeError`

界面层应保留失败研究，展示错误，并提供恢复动作；不要自动删除 Job 证据。
