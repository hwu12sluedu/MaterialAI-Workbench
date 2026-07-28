# 随机周期 SVE 多种子统计 API

模块：

```python
material_ai_workbench.periodic_sve_statistics
```

## 1. 创建研究

统计研究必须显式引用已经通过的网格收敛结果。程序会同时读取相邻的
`mesh_convergence_plan.json`，核对源 SVE、材料参数、宏观应变和挤出层数，
避免把其他模型的网格证据错误套用到当前研究。

```python
from pathlib import Path

from material_ai_workbench.periodic_sve_statistics import (
    SVEStatisticalConfig,
    create_sve_statistical_study,
)

study = create_sve_statistical_study(
    SVEStatisticalConfig(
        source_sve_dir=Path("workspace/periodic_sves/<SVE目录>"),
        mesh_convergence_result=Path(
            "workspace/periodic_sves/<SVE目录>/"
            "convergence_studies/<研究目录>/mesh_convergence_result.json"
        ),
        random_seeds=(20260727, 20260728, 20260729, 20260730, 20260731),
        cpus=2,
        minimum_samples=5,
        modulus_relative_ci_tolerance_percent=10.0,
        poisson_absolute_ci_tolerance=0.02,
        volume_fraction_absolute_ci_tolerance=0.01,
    )
)
```

创建阶段会：

1. 验证网格收敛结果和原始计划。
2. 复用与模板随机种子相同的最细网格标签。
3. 为其他随机种子生成新的周期纤维几何和二点相关特征。
4. 为每个新 SVE 准备六工况 Abaqus INP。
5. 写入可恢复的统计研究计划。

创建阶段不会提交新 Abaqus Job。

## 2. 运行与续跑

只运行下一个随机种子：

```python
from material_ai_workbench.periodic_sve_statistics import (
    run_sve_statistical_study,
)

partial = run_sve_statistical_study(
    study.study_dir,
    max_samples=1,
    analyze=False,
)
```

运行剩余样本并自动分析：

```python
finished = run_sve_statistical_study(
    study.study_dir,
    analyze=True,
)
```

程序跳过状态为 `completed` 的样本。先前失败或中断的样本可从原计划继续，
不会重新生成已经完成的随机结构。

## 3. 单独重新分析

```python
from material_ai_workbench.periodic_sve_statistics import (
    analyze_sve_statistics,
)

reanalyzed = analyze_sve_statistics(study.study_dir)
print(reanalyzed.result["statistical_convergence_verified"])
```

只有全部计划样本均获得有效 Abaqus 标签后才能分析。

## 4. 后台操作

```python
from material_ai_workbench.periodic_sve_statistics import (
    ACTION_RUN_REMAINING,
    start_sve_statistical_action,
)

task = start_sve_statistical_action(
    study.study_dir,
    ACTION_RUN_REMAINING,
)
```

可用操作：

- `ACTION_RUN_NEXT`
- `ACTION_RUN_REMAINING`
- `ACTION_ANALYZE`

任务状态写入 `sve_statistical_task.json`。客户端重启后，已经完成的种子仍可复用。

## 5. 统计判据

对每一个工程常数计算：

- 样本均值。
- 样本标准差。
- 变异系数。
- 标准误。
- 双侧 95% Student t 置信区间。
- 前半样本均值与最终均值的差异。

默认质量门：

| 量 | 默认门槛 |
|---|---:|
| 样本数 | 至少 5 |
| `E1/E2/E3/G12/G13/G23` | 相对 95% CI 半宽不超过 10% |
| `nu12/nu13/nu23` | 绝对 95% CI 半宽不超过 0.02 |
| 求解器 Vf | 绝对 95% CI 半宽不超过 0.01 |

所有样本还必须具有有效 Abaqus 标签和网格协议证据。

## 6. 主要输出

| 文件 | 含义 |
|---|---|
| `sve_statistical_plan.json` | 固定协议、随机种子和断点状态 |
| `sve_statistical_result.json` | 统计量、质量门和证据边界 |
| `sve_statistical_samples.csv` | 每个随机结构的 FE 标签 |
| `sve_statistical_summary.csv` | 每个输出量的均值、标准差和置信区间 |
| `sve_training_dataset.csv` | 几何描述符、二点相关特征路径和 Abaqus 标签 |
| `sve_statistical_convergence.png` | 累计均值收敛曲线 |
| `sve_statistical_report_cn.md` | 中文工程报告 |

## 7. 命令行

创建研究：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve_statistics `
  --source-sve-dir workspace\periodic_sves\<SVE目录> `
  --mesh-convergence-result workspace\periodic_sves\<SVE目录>\convergence_studies\<研究目录>\mesh_convergence_result.json `
  --seeds "20260727,20260728,20260729,20260730,20260731"
```

运行全部：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve_statistics `
  --study-dir workspace\periodic_sves\<SVE目录>\statistical_studies\<研究目录> `
  --run-all
```

安装后的入口：

```powershell
materialai-periodic-sve-statistics --help
```

## 8. 标签证据升级

分析完成后，程序对每个样本调用：

```python
apply_statistical_convergence_evidence(...)
```

生产标签的最终逻辑为：

```text
pilot_training_label_ready
and mesh_convergence_verified
and statistical_convergence_verified
and external_validation_available
```

因此统计收敛通过但外部验证缺失时，`production_training_label_ready`
仍为 `false`。
