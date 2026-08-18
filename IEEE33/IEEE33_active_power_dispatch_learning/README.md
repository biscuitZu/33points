# 基于 IEEE33 节点系统的有功调度教学程序

本文件夹提供一个面向师弟学习的 IEEE33 节点配电网有功调度程序。程序从 Excel 文件读取电网拓扑、时序负荷和光伏出力，先计算无光伏调度时的基准潮流，再优化各光伏节点的有功出力，帮助学习者理解有功注入对配电网潮流、节点电压、上级电网购电功率和网损的影响规律。

## 1. 任务说明

配电网有功调度的基本问题是：在给定网络拓扑、节点负荷和分布式光伏可用功率的条件下，决定各光伏电源的实际并网有功功率，使系统满足电压约束，同时降低上级电网购电功率、运行成本和网损。

本教学程序关注单时刻静态调度。默认读取同一个 `time_index` 对应的负荷和光伏数据：

- 电网拓扑：`Data_33bus_simple.xlsx`
- 负荷数据：`IEEE33_Load_data.xlsx`
- 光伏数据：`node_33_solar_6_profiles_17520.xlsx`

程序默认采用 IEEE33 系统的基础径向结构，即 `Data_33bus_simple.xlsx` 的前 32 条线路闭合，后 5 条联络线打开。潮流方向以 1 号节点为平衡节点，从上游节点流向下游节点。

## 2. 数学模型

### 2.1 集合与变量

设：

- `N` 为节点集合，IEEE33 系统中 `|N| = 33`。
- `E` 为闭合支路集合，默认径向结构下 `|E| = 32`。
- `G` 为光伏接入节点集合，默认光伏节点为 `7, 14, 18, 25, 30, 33`。
- `P_load,i`、`Q_load,i` 为节点 `i` 的有功和无功负荷。
- `P_pv,i^max` 为节点 `i` 的光伏可用有功功率，由光伏曲线读取。
- `P_pv,i` 为调度后实际并网的光伏有功功率，是优化变量。
- `P_grid`、`Q_grid` 为上级电网注入功率。
- `V_i` 为节点电压幅值。
- `P_ij`、`Q_ij` 为支路 `i-j` 的有功和无功潮流。
- `l_ij` 为支路电流平方的标幺表达。

### 2.2 目标函数

程序采用一个适合教学的小型经济调度目标：

```text
min F = c_grid * P_grid + sum(c_pv,i * P_pv,i) + penalty
```

其中：

- `c_grid` 是上级电网购电价格，默认 `125 USD/MWh`。
- `c_pv,i` 是光伏发电边际成本，默认设置为 0，表示优先消纳光伏。
- `penalty` 是软惩罚项，用于在数值优化过程中惩罚电压越限和不允许倒送时的反向购电。

当光伏成本为 0 且上级电价大于 0 时，优化器会尽量消纳光伏；如果光伏过多导致反向潮流或电压越限，则会自动限发部分光伏。

### 2.3 光伏有功约束

每个光伏节点满足：

```text
0 <= P_pv,i <= P_pv,i^max
```

`P_pv,i^max` 来自 `node_33_solar_6_profiles_17520.xlsx` 在指定 `time_index` 的 6 列光伏曲线。

### 2.4 电压约束

每个节点满足：

```text
V_min <= V_i <= V_max
```

默认：

```text
V_min = 0.95 p.u.
V_max = 1.05 p.u.
```

### 2.5 上级电网功率约束

默认不允许系统向上级电网倒送有功：

```text
P_grid >= 0
```

如果需要允许倒送，可以在运行时加入：

```powershell
--allow-reverse-grid
```

### 2.6 径向 DistFlow 潮流模型

程序使用径向配电网 DistFlow 前推回代法。对支路 `i-j`，有：

```text
l_ij = (P_ij^2 + Q_ij^2) / V_i^2
V_j^2 = V_i^2 - 2(r_ij P_ij + x_ij Q_ij) + (r_ij^2 + x_ij^2) l_ij
```

对每个非平衡节点，功率平衡可理解为：

```text
上游送入功率 = 本节点净负荷 + 下游支路功率 + 支路损耗
```

其中节点净有功为：

```text
P_net,i = P_load,i - P_pv,i
```

因此，当下游光伏出力增加时，下游节点的净负荷下降，上游支路输送的有功功率通常会下降，节点电压也通常会上升。这正是本程序希望帮助学习者观察的核心规律。

## 3. 输入文件关系

### 3.1 `Data_33bus_simple.xlsx`

用于读取网络拓扑和线路参数。程序使用其中的 `Linedata` 工作表：

- `NO`：线路编号
- `From bus`：线路起点
- `To bus`：线路终点
- `R`：线路电阻，单位欧姆
- `X`：线路电抗，单位欧姆

程序会自动识别线路端点是 0-based 还是 1-based。默认闭合前 32 条线路，打开后 5 条联络线。

### 3.2 `IEEE33_Load_data.xlsx`

用于读取时序负荷。程序默认使用前 66 列：

- 前 33 列：33 个节点的有功负荷 `P_load`，单位 MW
- 第 34 到 66 列：33 个节点的无功负荷 `Q_load`，单位 Mvar

运行参数 `--time-index` 指定读取哪一行。程序默认：

```text
time_index = 12
```

即第 13 行数据，通常对应白天光伏较强的时刻。

### 3.3 `node_33_solar_6_profiles_17520.xlsx`

用于读取 6 路光伏可用出力曲线。程序优先读取列名以 `solar_` 开头的前 6 列，并默认映射到以下节点：

```text
7, 14, 18, 25, 30, 33
```

如果需要改变光伏接入节点，可使用：

```powershell
--pv-buses 6,13,18,24,30,33
```

## 4. 程序输入参数

常用参数如下：

```powershell
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py `
  --network-file Data_33bus_simple.xlsx `
  --load-file IEEE33_Load_data.xlsx `
  --solar-file node_33_solar_6_profiles_17520.xlsx `
  --time-index 12
```

主要参数说明：

- `--network-file`：电网拓扑和线路参数文件，默认 `Data_33bus_simple.xlsx`。
- `--load-file`：时序负荷文件，默认 `IEEE33_Load_data.xlsx`。
- `--solar-file`：光伏曲线文件，默认 `node_33_solar_6_profiles_17520.xlsx`。
- `--time-index`：读取负荷和光伏曲线的行号，0 表示第一行。
- `--load-scale`：负荷缩放系数，用于做轻载、重载灵敏度分析。
- `--pv-scale`：光伏缩放系数，用于做光伏渗透率分析。
- `--pv-buses`：6 路光伏接入节点。
- `--pv-cost`：光伏边际成本，默认全部为 0。
- `--grid-price`：上级电网购电价格。
- `--voltage-min`、`--voltage-max`：节点电压上下限。
- `--allow-reverse-grid`：允许向上级电网倒送有功。

如果想手动指定光伏可用功率，而不读取光伏文件，可使用：

```powershell
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --pv-pmax-override 0.2,0.2,0.3,0.3,0.4,0.4
```

## 5. 输出文件关系

程序运行后，输出目录默认为：

```text
IEEE33_active_power_dispatch_learning/outputs
```

主要输出文件：

- `scenario_inputs.csv`：本次算例的输入摘要，包括时间点、负荷总量、光伏节点、光伏总可用功率和光伏曲线列名。
- `base_bus_results.csv`：无光伏调度时的节点潮流结果。
- `base_branch_results.csv`：无光伏调度时的支路潮流结果。
- `dispatch_bus_results.csv`：光伏有功调度后的节点潮流结果。
- `dispatch_branch_results.csv`：光伏有功调度后的支路潮流结果。
- `dispatch_pv_results.csv`：各光伏节点的可用功率、调度功率、限发功率和消纳率。
- `dispatch_summary.csv`：调度前后上级电网购电、网损、电压和目标函数值对比。
- `voltage_profile.png`：调度前后节点电压曲线。
- `branch_active_power.png`：调度前后支路有功分布图。

节点结果表中重要列：

- `p_load_mw`：节点有功负荷
- `q_load_mvar`：节点无功负荷
- `p_gen_mw`：节点光伏实际并网有功
- `p_net_mw`：节点净有功负荷
- `voltage_pu`：节点电压幅值

支路结果表中重要列：

- `from_bus`、`to_bus`：按径向拓扑定向后的上游和下游节点
- `p_from_mw`：从上游流向下游的支路有功
- `q_from_mvar`：从上游流向下游的支路无功
- `loss_mw`：该支路有功损耗
- `v_from_pu`、`v_to_pu`：支路两端电压

## 6. 推荐学习实验

### 6.1 默认算例

```powershell
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py
```

观察：

- 光伏调度后 `P_grid` 是否下降。
- `dispatch_branch_results.csv` 中末端支路有功是否明显下降。
- `voltage_profile.png` 中末端节点电压是否上升。
- `dispatch_pv_results.csv` 中是否存在限发现象。

### 6.2 改变光伏渗透率

```powershell
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --pv-scale 0.5
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --pv-scale 1.5
```

学习重点：

- 光伏较小时，主要作用是减少上级购电和网损。
- 光伏较大时，可能出现反向潮流或电压抬升，需要限发。

### 6.3 改变负荷水平

```powershell
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --load-scale 0.8
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --load-scale 1.3
```

学习重点：

- 重载时支路潮流增大，末端电压降低，网损上升。
- 光伏接入后，局部负荷被抵消，馈线潮流重新分布。

### 6.4 改变时间点

```powershell
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --time-index 0
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --time-index 12
python IEEE33_active_power_dispatch_learning\active_power_dispatch_ieee33.py --time-index 18
```

学习重点：

- 夜间光伏可用功率接近 0，调度前后差异较小。
- 中午光伏较大，调度前后潮流变化明显。
- 傍晚负荷可能较高但光伏下降，电压支撑能力减弱。

## 7. 程序结构说明

主程序为：

```text
active_power_dispatch_ieee33.py
```

主要函数：

- `IEEE33Feeder.from_excel()`：读取 `Data_33bus_simple.xlsx` 的线路数据，建立 IEEE33 径向拓扑。
- `read_timeseries_load()`：读取 `IEEE33_Load_data.xlsx` 的指定时刻负荷。
- `read_pv_available()`：读取 `node_33_solar_6_profiles_17520.xlsx` 的指定时刻光伏可用功率。
- `run_distflow()`：执行径向 DistFlow 前推回代潮流。
- `dispatch_active_power()`：调用 SLSQP 优化器求解光伏有功调度。
- `write_outputs()`：保存节点表、支路表、PV 调度表、汇总表和图片。

## 8. 注意事项

- 本程序是教学程序，目标是帮助理解配电网潮流分布规律，不是完整商业级 OPF 软件。
- 当前只调度光伏有功，光伏无功固定为 0，便于单独观察有功注入影响。
- 默认不允许向上级电网倒送功率；如果允许倒送，结果会更接近高渗透率分布式光伏场景。
- 如果某些重载场景下优化器提示不可行，通常说明在给定光伏容量和电压约束下无法完全满足约束，可尝试降低 `--load-scale`、提高 `--pv-scale` 或放宽电压范围。

