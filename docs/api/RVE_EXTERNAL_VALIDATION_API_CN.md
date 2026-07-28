# RVE 外部文献验证 API

模块：`material_ai_workbench.rve_external_validation`

## 1. 配置

```python
from material_ai_workbench.rve_external_validation import (
    RVEExternalValidationConfig,
)

config = RVEExternalValidationConfig(
    benchmark_id="ye_wang_2017_boron_aluminum_square_vf047",
    transverse_elements=64,
    extrusion_elements=2,
    cpus=2,
    modulus_relative_error_tolerance_percent=5.0,
    poisson_absolute_error_tolerance=0.03,
    volume_fraction_absolute_tolerance=0.015,
)
```

`benchmark_id` 必须存在于打包资源
`material_ai_workbench/resources/rve_benchmarks.json`。

## 2. 同步流程

```python
from material_ai_workbench.rve_external_validation import (
    create_rve_external_validation,
    run_rve_external_validation,
)

study = create_rve_external_validation(config)
study = run_rve_external_validation(study.study_dir)

assert study.result["external_validation_verified"]
print(study.comparison_path)
print(study.report_path)
```

`create_rve_external_validation()` 生成 SVE、六工况 INP 和持久化计划。
`run_rve_external_validation()` 调用 Abaqus、读取标签、计算误差并写质量门。

## 3. 非阻塞客户端流程

```python
from material_ai_workbench.rve_external_validation import (
    start_rve_external_validation,
    wait_for_rve_external_validation,
)

task = start_rve_external_validation(study.study_dir)
state = wait_for_rve_external_validation(
    study.study_dir,
    timeout_seconds=1800,
)
```

客户端可轮询
`load_rve_external_validation_task_status(study.study_dir)`。任务状态持久化在
`rve_external_validation_task.json`，进程中断后会标记为 `interrupted`。

## 4. 查询已有研究

```python
from material_ai_workbench.rve_external_validation import (
    list_rve_external_validations,
    load_rve_external_validation,
)

for path in list_rve_external_validations():
    loaded = load_rve_external_validation(path)
    print(loaded.study_dir, loaded.result.get("status"))
```

`RVEExternalValidationStudy` 的主要属性：

| 属性 | 内容 |
|---|---|
| `study_dir` | 研究根目录 |
| `run_dir` | 六工况 Abaqus 运行目录 |
| `result` | 结果与质量门字典 |
| `comparison_path` | 误差 CSV |
| `plot_path` | 对照图 |
| `report_path` | 中文报告 |
| `task` | 后台任务状态 |

## 5. 提升到统计研究

```python
from material_ai_workbench.rve_external_validation import (
    promote_external_validation_to_statistical_study,
)

promotion = promote_external_validation_to_statistical_study(
    external_study_dir=study.study_dir,
    statistical_study_dir="workspace/periodic_sves/<study>/statistical_studies/<id>",
)
```

只有 `external_validation_verified=true` 的研究可以提升。函数会：

1. 给统计研究的每个 Abaqus 标签写入同一份外部证据。
2. 将证据范围标为 `solver_protocol`。
3. 重新分析统计研究和训练数据集。
4. 返回提升数量和生产标签数量。

## 6. CLI

```powershell
materialai-rve-external-validation --create --mesh 64 --cpus 2
materialai-rve-external-validation --study-dir "<dir>" --run
materialai-rve-external-validation `
  --study-dir "<dir>" `
  --promote-statistical-study "<statistics_dir>"
```

等价模块调用：

```powershell
python -m material_ai_workbench.run_rve_external_validation --create
```

## 7. 异常语义

- 未识别基准：`ValueError`
- Abaqus 未产出有效六工况标签：`RuntimeError`
- 未通过的外部验证被提升：`ValueError`
- 同一进程已有后台验证任务：`RuntimeError`
- 等待超时：`TimeoutError`

调用方应显示异常并保留研究目录，不能把失败任务显示成已验证。
