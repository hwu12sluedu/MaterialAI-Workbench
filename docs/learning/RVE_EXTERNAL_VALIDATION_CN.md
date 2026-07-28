# RVE 外部文献验证：从论文表格到可审计质量门

## 1. 这一阶段解决什么问题

真实 Abaqus Job 成功，只能证明求解流程能运行，不能证明均匀化结果正确。
本阶段用公开文献中参数完整、数值明确的算例，检查：

1. 几何、材料、单位和纤维方向能否一一对应。
2. 六个独立应变工况能否重建合理的三维刚度矩阵。
3. 工程常数与文献数值的误差是否进入预声明容差。
4. 验证证据能否受控回写到后续机器学习标签。

## 2. 选用的公开基准

当前内置基准来自 Fan Ye 和 Hu Wang 的 2017 年论文：

- 论文：[A simple Python code for computing effective properties of 2D and 3D representative volume element under periodic boundary conditions](https://arxiv.org/abs/1703.03930)
- 参数位置：PDF 第 5 页 Table 1
- 结果位置：PDF 第 19 页 Table 3
- 结构：单位立方体内一个居中的圆柱纤维，正方形排列
- 纤维体积分数：0.47
- 纤维：`E=379300 MPa`，`nu=0.1`
- 基体：`E=68300 MPa`，`nu=0.3`
- 宏观应变：`0.0001`

论文使用 3 轴作为纤维轴，工作台内部使用 1 轴，因此比较前做如下映射：

```text
论文 3 轴（纤维方向） -> 工作台 1 轴
论文 1/2 轴（横向）   -> 工作台 2/3 轴
```

## 3. 代码链路

```text
rve_benchmarks.json
  -> create_rve_external_validation()
  -> generate_periodic_sve()
  -> prepare_periodic_sve_abaqus()
  -> 6 个 Abaqus Job
  -> ODB 体积平均应力
  -> 6x6 刚度矩阵
  -> 工程常数
  -> 文献误差表
  -> external_validation_verified
```

基准定义保存在
`material_ai_workbench/resources/rve_benchmarks.json`，不是散落在界面代码里的常数。
主流程位于 `material_ai_workbench/rve_external_validation.py`。

## 4. 直接运行

先激活项目环境，或在命令前加
`conda run --no-capture-output -n pylabfea`。

```powershell
materialai-rve-external-validation --create
```

命令会返回 `study_dir`。再执行：

```powershell
materialai-rve-external-validation `
  --study-dir "<study_dir>" `
  --run
```

默认会运行 6 个 Abaqus Job，并生成：

| 文件 | 作用 |
|---|---|
| `rve_external_validation_plan.json` | 输入参数、论文来源、轴映射和状态 |
| `rve_external_validation_result.json` | 机器可读质量门 |
| `rve_external_validation_comparison.csv` | 每个工程常数的误差 |
| `rve_external_validation_comparison.png` | 参考值与预测值对照图 |
| `rve_external_validation_report_cn.md` | 中文结果报告 |

## 5. 当前真实验证结果

当前已执行的研究目录为：

```text
workspace/external_validations/
  20260727_193602_ye_wang_external_validation
```

| 指标 | 文献 | Abaqus | 误差 |
|---|---:|---:|---:|
| 纤维方向杨氏模量 / MPa | 213000 | 214955.392 | 0.918% |
| 横向杨氏模量 / MPa | 143000 | 144187.249 | 0.830% |
| 纵向剪切模量 / MPa | 53800 | 54402.882 | 1.121% |
| 横向剪切模量 / MPa | 45400 | 45744.390 | 0.759% |
| 纤维加载泊松比 | 0.194 | 0.194682 | 绝对误差 0.000682 |
| 横向面泊松比 | 0.256 | 0.253148 | 绝对误差 0.002852 |

六项均通过预声明容差，且求解器体积分数为 `0.46875`，与文献
`0.47` 的绝对差为 `0.00125`。

## 6. 为什么还要“证据提升”

基准只直接验证这一组材料和正方形排列样本。工作台允许把通过的结果以
`solver_protocol` 范围提升到使用同一套周期方程、网格分区和 ODB
均匀化算法的统计研究，但不会把它伪装成另一种 CFRP 材料的实验验证。

```powershell
materialai-rve-external-validation `
  --study-dir "<external_study_dir>" `
  --promote-statistical-study "<statistical_study_dir>"
```

提升后，每条标签仍保留：

- 基准编号和证据文件路径。
- `sample_specific` 或 `solver_protocol` 证据范围。
- 网格收敛、统计收敛与外部验证三个独立门。

## 7. 你需要真正讲明白的内容

面试或代码复盘时，至少能回答：

1. 为什么六个载荷工况可以恢复三维刚度矩阵。
2. 为什么论文轴向必须先映射，不能直接比较 `E1/E3`。
3. 为什么外部验证与网格收敛、统计收敛不能互相替代。
4. 为什么基准验证的是求解协议，而不是所有复合材料体系的实验精度。
5. 为什么质量门必须在训练前落到每条数据，而不是只写在报告里。

## 8. 能力边界

这一基准验证线弹性、两相、圆柱连续纤维和周期均匀化协议。它不验证塑性、
损伤、界面脱粘、随机短纤维、制造缺陷或结构级失效。后续模型若跨出这个
范围，必须增加相应实验或文献验证。
