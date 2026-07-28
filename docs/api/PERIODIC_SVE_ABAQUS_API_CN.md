# 随机周期 SVE Abaqus API

模块：

```python
material_ai_workbench.periodic_sve_abaqus
```

## 配置

```python
from pathlib import Path

from material_ai_workbench.periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
)

config = PeriodicSVEAbaqusConfig(
    source_sve_dir=Path("workspace/periodic_sves/<SVE目录>"),
    transverse_elements=24,
    extrusion_elements=2,
    macro_strain=0.001,
    fiber_e=230_000.0,
    fiber_nu=0.20,
    matrix_e=3_500.0,
    matrix_nu=0.35,
    cpus=2,
)
```

`source_sve_dir` 必须包含：

- `periodic_sve_layout.json`
- `two_point_features.npz`

## 只准备，不提交 Abaqus

```python
from material_ai_workbench.periodic_sve_abaqus import (
    prepare_periodic_sve_abaqus,
)

run = prepare_periodic_sve_abaqus(config)
print(run.run_dir)
print(run.summary["status"])  # prepared
```

生成：

- 六个 `micro_rve_pbc_*.inp`
- `pbc_loadcase_plan.json`
- `run_pbc_jobs.ps1`
- `extract_rve_effective_stiffness.py`
- `solver_phase_map.npz/csv`
- manifest、summary、报告和待填充数据行

准备阶段不会声称已有 Abaqus 标签。

## 同步执行完整闭环

```python
from material_ai_workbench.periodic_sve_abaqus import (
    solve_periodic_sve_abaqus,
)

solved = solve_periodic_sve_abaqus(run.run_dir)
print(solved.summary["abaqus_labels_available"])
print(solved.summary["homogenized_properties"])
```

该接口适合命令行、自动化脚本和测试。桌面客户端应使用后台接口。

## 后台执行

```python
from material_ai_workbench.periodic_sve_abaqus import (
    load_periodic_sve_task_status,
    start_periodic_sve_solve,
)

task = start_periodic_sve_solve(run.run_dir)
status = load_periodic_sve_task_status(run.run_dir)
```

任务状态：

- `idle`
- `queued`
- `running`
- `completed`
- `failed`
- `interrupted`

同一进程只允许一个随机 SVE 六工况任务运行，避免本机 Abaqus 许可、CPU 和工作目录冲突。

## 加载与枚举

```python
from material_ai_workbench.periodic_sve_abaqus import (
    list_periodic_sve_abaqus_runs,
    load_periodic_sve_abaqus_run,
)

runs = list_periodic_sve_abaqus_runs(config.source_sve_dir)
snapshot = load_periodic_sve_abaqus_run(runs[0])
```

## 一步准备并求解

```python
from material_ai_workbench.periodic_sve_abaqus import (
    run_periodic_sve_abaqus,
)

result = run_periodic_sve_abaqus(config, solve=True)
```

## 命令行

准备：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve_abaqus `
  --source-sve-dir workspace\periodic_sves\<SVE目录> `
  --transverse-elements 24
```

求解已有运行：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve_abaqus `
  --prepared-run workspace\periodic_sves\<SVE目录>\abaqus_runs\<运行目录> `
  --solve
```

安装包脚本：

```powershell
materialai-periodic-sve-abaqus --help
```

## 关键输出语义

| 字段 | 含义 |
|---|---|
| `abaqus_labels_available` | 六工况和本构质量门均通过 |
| `pilot_training_label_ready` | 可进入研究性小样本数据集 |
| `mesh_convergence_verified` | 是否完成网格收敛 |
| `statistical_convergence_verified` | 是否完成多随机种子统计收敛 |
| `external_validation_available` | 是否有独立验证 |
| `production_training_label_ready` | 是否可作为生产级训练证据 |

不要仅根据 `Job COMPLETED` 判定标签可用。必须同时检查 ODB 提取、本构矩阵质量门和标签分级字段。
