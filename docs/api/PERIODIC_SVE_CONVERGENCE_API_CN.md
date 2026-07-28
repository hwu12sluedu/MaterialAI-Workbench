# 随机周期 SVE 网格收敛 API

模块：

```python
material_ai_workbench.periodic_sve_convergence
```

## 创建研究

```python
from pathlib import Path

from material_ai_workbench.periodic_sve_convergence import (
    MeshConvergenceConfig,
    create_mesh_convergence_study,
)

study = create_mesh_convergence_study(
    MeshConvergenceConfig(
        source_sve_dir=Path("workspace/periodic_sves/<SVE目录>"),
        resolutions=(16, 24, 32, 48),
        cpus=2,
        modulus_tolerance_percent=5.0,
        poisson_absolute_tolerance=0.02,
        volume_fraction_tolerance=0.01,
        reuse_completed_runs=True,
    )
)
```

创建阶段会：

1. 检查源 SVE。
2. 查找参数完全匹配的历史有效标签。
3. 复用匹配结果。
4. 为其余网格准备六工况 INP。
5. 写入可续跑计划。

创建阶段不提交 Abaqus。

## 运行下一级

```python
from material_ai_workbench.periodic_sve_convergence import (
    run_mesh_convergence_study,
)

partial = run_mesh_convergence_study(
    study.study_dir,
    max_levels=1,
    analyze=False,
)
```

适合每日运行一个网格或故障后续跑。

## 运行全部并分析

```python
finished = run_mesh_convergence_study(
    study.study_dir,
    analyze=True,
)

print(finished.result["mesh_convergence_verified"])
```

程序跳过 `completed` 级别，只处理尚未完成的级别。

## 单独重新分析

```python
from material_ai_workbench.periodic_sve_convergence import (
    analyze_mesh_convergence,
)

reanalyzed = analyze_mesh_convergence(study.study_dir)
```

全部计划网格必须已经完成。

## 后台执行

```python
from material_ai_workbench.periodic_sve_convergence import (
    ACTION_RUN_REMAINING,
    start_mesh_convergence_action,
)

task = start_mesh_convergence_action(
    study.study_dir,
    ACTION_RUN_REMAINING,
)
```

可用操作：

- `ACTION_RUN_NEXT`
- `ACTION_RUN_REMAINING`
- `ACTION_ANALYZE`

后台状态写入 `mesh_convergence_task.json`。

## 枚举与加载

```python
from material_ai_workbench.periodic_sve_convergence import (
    list_mesh_convergence_studies,
    load_mesh_convergence_study,
)

paths = list_mesh_convergence_studies(source_sve_dir)
snapshot = load_mesh_convergence_study(paths[0])
```

## 主要输出

| 文件 | 含义 |
|---|---|
| `mesh_convergence_plan.json` | 固定参数、网格级别和运行状态 |
| `mesh_convergence_result.json` | 判据、误差和证据门 |
| `mesh_convergence_results.csv` | 每级材料常数和相对误差 |
| `mesh_convergence_plot.png` | 六个模量相对最细网格的趋势 |
| `mesh_convergence_report_cn.md` | 中文工程报告 |

## 命令行

PowerShell 中的分辨率列表需要加引号：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve_convergence `
  --source-sve-dir workspace\periodic_sves\<SVE目录> `
  --resolutions "16,24,32,48"
```

运行全部：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve_convergence `
  --study-dir workspace\periodic_sves\<SVE目录>\convergence_studies\<研究目录> `
  --run-all
```

安装包入口：

```powershell
materialai-periodic-sve-convergence --help
```

## 证据升级

分析结束后，API 调用：

```python
apply_mesh_convergence_evidence(...)
```

将结论回写到最细网格运行摘要和 `periodic_sve_label_row.csv`。即使网格收敛通过，只要统计收敛或外部验证仍为 false，生产标签就不会被错误置为 true。
