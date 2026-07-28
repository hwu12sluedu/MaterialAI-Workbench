# 复合材料机器学习研究闭环发布验证

## 验证范围

本记录汇总 2026-07-27 至 2026-07-28 完成的三道连续质量门：

1. 外部文献基准复现；
2. 隔离挑战组的 SVE 参数空间代理模型；
3. 未见 SVE 材料卡向三维带孔板的 Abaqus 结构响应传播。

三道质量门依次验证“微观有限元标签是否可信”“机器学习是否能泛化到未见参数组合”
以及“材料卡误差在结构模型中是否可接受”。第三道质量门不是独立实验验证，也不包含损伤、
脱粘、断裂或极限载荷预测。

## Gate 1：外部文献基准

- 文献：Ye and Wang, 2017, *A simple Python code for computing effective properties of 2D and 3D representative volume element under periodic boundary conditions* 的周期均匀化算例数据。
- 实际运行：`workspace/external_validations/20260727_193602_ye_wang_external_validation`
- Abaqus 标签：6/6 完成并通过。
- 最大弹性模量相对误差：`1.121%`
- 最大泊松比绝对误差：`0.002852`
- 结论：当前周期边界、六工况求解和刚度重建协议可用于后续统计 SVE 标签。

详细记录见 [RVE 外部文献验证](rve_external_validation_20260727.md)。

## Gate 2：隔离参数挑战

- 实际运行：`workspace/sve_parameter_studies/20260727_195212_cfrp_parameter_surrogate`
- 设计：6 个训练参数组，每组 2 个随机实现；另设 1 个完全隔离挑战参数组，共 14 个 SVE。
- Abaqus 求解：84/84 个 Job 完成。
- 验证：Leave-One-Design-Group-Out 交叉验证；挑战组不参与缩放、选模和拟合。
- 9/9 个目标在分组交叉验证中优于分组均值基线。
- 挑战组最大模量相对误差：`6.338857%`
- 挑战组最大泊松比绝对误差：`0.0159979`

挑战组目前只有两个相近随机实现，挑战集 `R2` 多数为负，因此不能宣称已经获得广泛材料空间
的高精度代理模型。当前结论仅限预定义参数范围内的可行性验证。

详细记录见 [SVE 参数代理模型](sve_parameter_surrogate_20260727.md)。

## Gate 3：三维结构传播

- 实际运行：`workspace/sve_plate_propagations/20260728_134432_unseen_sve_plate_propagation`
- 模型：`120 x 40 x 2 mm` 三维带孔板，孔半径 `5 mm`，轴向应变 `0.003`。
- 对比：两个挑战 SVE 分别使用代理材料卡和 RVE 真值材料卡，共 4 个相同结构 Job。
- 4/4 个 Abaqus Job 完成。
- 最大孔边应力相对误差：`2.817617%`
- 最大反力相对误差：`1.462639%`
- 最大位移相对误差：`0.000964%`

详细记录见 [SVE 三维结构传播](sve_plate_propagation_20260728.md)。

## 软件质量验证

```powershell
conda run --no-capture-output -n pylabfea python -m pytest tests material_ai_workbench\tests -q
conda run --no-capture-output -n pylabfea mkdocs build --strict
conda run --no-capture-output -n pylabfea python -m twine check workspace\release_checks\python-dist-v040-release-candidate-20260728-03\*
```

结果：

- 测试：`210 passed, 5 skipped`，包含 slow 数值回归
- 文档：严格模式构建通过
- sdist 和 wheel：Twine 检查通过
- wheel 隔离安装：版本、模块来源、文献资源和三个新增 CLI 入口均通过
- Streamlit AppTest：无异常，Stage 5 至 Stage 7 可加载
- Windows 便携客户端：从独立 Python 3.11 发布环境构建并通过解压后黑盒自检
- 黑盒环境：工作目录位于解压目录，且已移除 Conda、虚拟环境和 `PYTHONPATH`
- EXE 自检：WebView 运行库、RVE 文献资源、J2 材料训练和 Streamlit 健康检查均通过
- 本机发布候选未压缩目录：`329.3 MiB`
- 本机发布候选 ZIP：`139.3 MiB`
- 本机发布候选 SHA256：`fe19150578b37c03d72328fcd55d695e558b5b6d75dddc0286bcc120b23e50f4`
- 正式 GitHub Release 由云端 Windows runner 重新构建，用户应以 Release 中
  同名 `.zip.sha256` 附件为校验依据。

测试中保留了 40 条小样本 MLP 候选的 `ConvergenceWarning`。该候选在 1200 次
L-BFGS 迭代后未完全收敛；警告不影响其他候选模型的选择与质量门判定，但属于后续扩大样本量、
改进缩放和超参数搜索时必须继续处理的模型风险。

## 当前可公开陈述

可以陈述：

> 项目已打通随机纤维微结构生成、Abaqus 周期均匀化、文献基准校核、泄漏隔离的代理模型训练，
> 以及未见材料卡向三维结构响应传播的可复现研究闭环。

暂时不能陈述：

> 项目已经准确预测真实复合材料失效，或已经替代实验和高保真非线性有限元。

## 可交付客户端

- `dist/MaterialAI-Workbench-Windows-x64-v0.4.0.zip`
- `dist/MaterialAI-Workbench-Windows-x64-v0.4.0.zip.sha256`

首次使用前应核对 SHA256。当前客户端未进行商业代码签名，因此只应从项目正式
GitHub Release 下载公开版本。
