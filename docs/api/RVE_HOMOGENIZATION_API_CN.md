# RVE 均匀化 API

## 1. 核心模块

```python
from material_ai_workbench.rve_homogenization import (
    HomogenizationDataError,
    assemble_homogenized_stiffness,
    engineering_constants_from_stiffness,
    orthotropic_stiffness_from_engineering_constants,
)
```

Voigt 顺序：

```python
stress = ("S11", "S22", "S33", "S12", "S13", "S23")
strain = ("E11", "E22", "E33", "G12", "G13", "G23")
cases = ("EXX", "EYY", "EZZ", "GXY", "GXZ", "GYZ")
```

## 2. 从六工况记录重建刚度

每行至少包含：

```python
row = {
    "case": "EXX",
    "status": "ok",
    "average_stress_components_mpa": {
        "S11": 100.0, "S22": 20.0, "S33": 20.0,
        "S12": 0.0, "S13": 0.0, "S23": 0.0,
    },
    "average_strain_components": {
        "E11": 0.001, "E22": 0.0, "E33": 0.0,
        "G12": 0.0, "G13": 0.0, "G23": 0.0,
    },
}
```

调用：

```python
result = assemble_homogenized_stiffness(rows)

print(result["stiffness_matrix_symmetrized_mpa"])
print(result["compliance_matrix_per_mpa"])
print(result["engineering_constants"])
print(result["quality_gates"])
```

重要字段：

| 字段 | 含义 |
|---|---|
| `stiffness_matrix_raw_mpa` | 六工况直接求得的原始刚度 |
| `stiffness_matrix_symmetrized_mpa` | 报告非对称误差后得到的对称矩阵 |
| `compliance_matrix_per_mpa` | 柔度矩阵 |
| `engineering_constants` | 九个主工程常数和三个互易泊松比 |
| `quality_metrics` | 条件数、特征值、对称误差、耦合比例 |
| `quality_gates` | 本构有效性和材料卡放行状态 |

数据缺失、NaN、重复工况或应变矩阵奇异时抛出 `HomogenizationDataError`。

## 3. 解析矩阵工具

```python
C = orthotropic_stiffness_from_engineering_constants(
    E1=130000.0,
    E2=9000.0,
    E3=9000.0,
    nu12=0.28,
    nu13=0.28,
    nu23=0.32,
    G12=5000.0,
    G13=5000.0,
    G23=3400.0,
)

constants = engineering_constants_from_stiffness(C)
```

这两个函数用于解析测试、回归测试和均质材料验收。

## 4. 复合材料工作流

```python
from pathlib import Path

from material_ai_workbench.composite_workflow import (
    CompositePlateConfig,
    refresh_rve_training_evidence,
    run_composite_plate_workflow,
)

result = run_composite_plate_workflow(
    CompositePlateConfig(
        name="ud_cfrp_pbc",
        output_dir=Path("workspace/verification"),
        fiber_geometry_mode="ud",
        fiber_orientation_spread_deg=0.0,
        run_pbc_homogenization=True,
        use_abaqus_homogenization=True,
    )
)
```

关键输出：

```text
micro_rve/pbc_jobs/micro_rve_pbc_*.inp
micro_rve/pbc_jobs/*.odb
micro_rve/pbc_jobs/rve_effective_stiffness.json
rve_homogenization_summary.json
rve_training_quality.json
effective_properties.json
abaqus/effective_orthotropic_material.inp
```

## 5. 刷新已有运行证据

已有 ODB 和 manifest 时，不提交新 Job：

```python
quality = refresh_rve_training_evidence(
    "workspace/verification/<run_name>"
)
print(quality["fidelity_level"])
```

该函数重新计算微结构质量门、更新 manifest、RVE summary 和 Markdown 报告。

## 6. 使用边界

- `material_card_ready=true` 只表示九常数正交材料卡在数值上可用。
- `pilot_training_label_ready=true` 表示可以进入试验性数据集。
- `production_training_label_ready=false` 时，不应把结果称为已验证工程真值。
- 有明显法向-剪切耦合时，应保留完整刚度矩阵或先求材料主轴，不能强行丢弃耦合项。
