# 随机周期 SVE API

## 1. 一键生成

```python
from material_ai_workbench.periodic_sve import (
    PeriodicSVEConfig,
    generate_periodic_sve,
)

result = generate_periodic_sve(
    PeriodicSVEConfig(
        target_vf=0.30,
        fiber_count=20,
        raster_size=128,
        random_seed=20260726,
    )
)
print(result.run_dir)
print(result.summary["quality"])
```

## 2. 几何函数

```python
from material_ai_workbench.periodic_sve import (
    periodic_pair_distances,
    place_periodic_fibers,
    validate_periodic_layout,
)

centers = place_periodic_fibers(
    fiber_count=20,
    radius=0.06,
    minimum_gap=0.002,
    random_seed=7,
)
quality = validate_periodic_layout(
    centers,
    radius=0.06,
    minimum_gap=0.002,
)
```

`periodic_pair_distances(first, second)` 返回两组二维中心在最小镜像约定下的全配对距离矩阵。

## 3. 相图与特征

```python
from material_ai_workbench.periodic_sve import (
    rasterize_periodic_fibers,
    two_point_autocorrelation,
)

phase = rasterize_periodic_fibers(
    centers,
    radius=0.06,
    raster_size=128,
)
s2 = two_point_autocorrelation(phase)
```

`phase` 为二维 `uint8` 数组，纤维为 1、基体为 0。`s2` 与相图同形状，并经过 `fftshift`，零位移位于数组中心。

## 4. 输出对象

`PeriodicSVEResult`：

| 字段 | 文件 |
|---|---|
| `layout_path` | 解析中心、半径、配置和质量门 JSON |
| `phase_map_csv` | 与现有 RVE 特征链兼容的相图 |
| `feature_path` | 相图、二点相关、中心和半径 NPZ |
| `preview_path` | 显示跨边界连续纤维的 PNG |
| `summary` | 内存中的完整布局字典 |

## 5. 失败语义

- 参数范围错误：`ValueError`；
- 给定体积分数、纤维数和间隙下无法完成随机放置：`RuntimeError`；
- 失败不会输出伪造的“近似无重叠”几何；
- 当前 API 不创建 Abaqus 模型，`abaqus_labels_available=false`。
