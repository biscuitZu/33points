from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from scipy.optimize import minimize


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_NETWORK_FILE = ROOT_DIR / "Data_33bus_simple.xlsx"
DEFAULT_LOAD_FILE = ROOT_DIR / "IEEE33_Load_data.xlsx"
DEFAULT_SOLAR_FILE = ROOT_DIR / "node_33_solar_6_profiles_17520.xlsx"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "outputs"


def standard_ieee33_loads() -> Tuple[np.ndarray, np.ndarray]:
    """Return the 33-bus teaching load case in MW and Mvar."""
    p = np.array(
        [
            0.0,
            0.0564,
            0.0458,
            0.0586,
            0.0521,
            0.0538,
            0.1272,
            0.0845,
            0.0549,
            0.0388,
            0.0222,
            0.0380,
            0.0501,
            0.0756,
            0.0463,
            0.0354,
            0.0180,
            0.0511,
            0.0440,
            0.0646,
            0.0477,
            0.0412,
            0.0929,
            0.3404,
            0.2249,
            0.0346,
            0.0406,
            0.0286,
            0.0715,
            0.0655,
            0.0897,
            0.1245,
            0.0548,
        ],
        dtype=float,
    )
    q = np.array(
        [
            0.0,
            0.0338,
            0.0203,
            0.0390,
            0.0261,
            0.0179,
            0.0636,
            0.0423,
            0.0183,
            0.0129,
            0.0148,
            0.0221,
            0.0293,
            0.0504,
            0.0077,
            0.0118,
            0.0060,
            0.0227,
            0.0196,
            0.0287,
            0.0212,
            0.0183,
            0.0516,
            0.1621,
            0.1071,
            0.0144,
            0.0169,
            0.0095,
            0.0417,
            0.1965,
            0.0418,
            0.0593,
            0.0365,
        ],
        dtype=float,
    )
    return p, q


@dataclass
class ScenarioData:
    time_index: int
    day: int
    hour: int
    load_source: str
    p_load_mw: np.ndarray
    q_load_mvar: np.ndarray
    pv_buses: List[int]
    pv_available_mw: np.ndarray
    pv_profile_columns: List[str]

    @property
    def p_load_total_mw(self) -> float:
        return float(np.sum(self.p_load_mw))

    @property
    def q_load_total_mvar(self) -> float:
        return float(np.sum(self.q_load_mvar))

    @property
    def pv_available_total_mw(self) -> float:
        return float(np.sum(self.pv_available_mw))


def read_timeseries_load(
    load_file: Path,
    time_index: int,
    load_scale: float = 1.0,
    n_bus: int = 33,
) -> Tuple[np.ndarray, np.ndarray]:
    df = pd.read_excel(load_file, header=0, usecols=list(range(2 * n_bus)))
    if time_index < 0 or time_index >= len(df):
        raise ValueError("time_index must be in [0, %d] for %s." % (len(df) - 1, load_file))
    values = df.iloc[time_index, : 2 * n_bus].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    if np.isnan(values).any():
        raise ValueError("Load row %d contains non-numeric values." % time_index)
    return values[:n_bus] * load_scale, values[n_bus : 2 * n_bus] * load_scale


def read_pv_available(
    solar_file: Path,
    time_index: int,
    pv_scale: float = 1.0,
    n_pv: int = 6,
) -> Tuple[np.ndarray, List[str]]:
    df = pd.read_excel(solar_file)
    if time_index < 0 or time_index >= len(df):
        raise ValueError("time_index must be in [0, %d] for %s." % (len(df) - 1, solar_file))

    profile_cols = [col for col in df.columns if str(col).startswith("solar_")]
    if len(profile_cols) < n_pv:
        numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
        profile_cols = [col for col in numeric_cols if str(col).lower() not in {"day", "hour"}]
    if len(profile_cols) < n_pv:
        raise ValueError("%s must contain at least %d PV profile columns." % (solar_file, n_pv))

    profile_cols = profile_cols[:n_pv]
    values = df.loc[time_index, profile_cols].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    if np.isnan(values).any():
        raise ValueError("PV row %d contains non-numeric values." % time_index)
    return np.clip(values * pv_scale, 0.0, None), [str(col) for col in profile_cols]


@dataclass
class SystemBase:
    base_power_mva: float = 10.0
    base_voltage_kv: float = 12.66

    @property
    def base_z_ohm(self) -> float:
        return (self.base_voltage_kv ** 2) / self.base_power_mva


@dataclass
class IEEE33Feeder:
    n_bus: int
    line_no: np.ndarray
    from_bus: np.ndarray
    to_bus: np.ndarray
    r_ohm: np.ndarray
    x_ohm: np.ndarray
    base: SystemBase
    closed_line_indices: np.ndarray

    @classmethod
    def from_excel(
        cls,
        network_file: Path,
        base: SystemBase,
        n_bus: int = 33,
        use_default_radial: bool = True,
    ) -> "IEEE33Feeder":
        line = pd.read_excel(network_file, sheet_name="Linedata")
        from_bus = line["From bus"].astype(int).to_numpy()
        to_bus = line["To bus"].astype(int).to_numpy()
        all_buses = np.concatenate([from_bus, to_bus])
        if all_buses.min() >= 1 and all_buses.max() <= n_bus:
            from_bus = from_bus - 1
            to_bus = to_bus - 1

        if from_bus.min() < 0 or to_bus.min() < 0 or from_bus.max() >= n_bus or to_bus.max() >= n_bus:
            raise ValueError("Line endpoints must map into bus indices 0..32.")

        if use_default_radial:
            closed_line_indices = np.arange(n_bus - 1, dtype=int)
        else:
            closed_line_indices = np.arange(len(line), dtype=int)

        return cls(
            n_bus=n_bus,
            line_no=line["NO"].astype(int).to_numpy(),
            from_bus=from_bus,
            to_bus=to_bus,
            r_ohm=line["R"].astype(float).to_numpy(),
            x_ohm=line["X"].astype(float).to_numpy(),
            base=base,
            closed_line_indices=closed_line_indices,
        )

    @property
    def r_pu(self) -> np.ndarray:
        return self.r_ohm / self.base.base_z_ohm

    @property
    def x_pu(self) -> np.ndarray:
        return self.x_ohm / self.base.base_z_ohm

    def orient_from_slack(self, slack_bus: int = 0) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        adjacency: List[List[Tuple[int, int]]] = [[] for _ in range(self.n_bus)]
        for edge_idx in self.closed_line_indices:
            i = int(self.from_bus[edge_idx])
            j = int(self.to_bus[edge_idx])
            adjacency[i].append((j, int(edge_idx)))
            adjacency[j].append((i, int(edge_idx)))

        parent = np.full(self.n_bus, -1, dtype=int)
        parent_edge = np.full(self.n_bus, -1, dtype=int)
        depth = np.zeros(self.n_bus, dtype=int)
        order: List[int] = []
        queue = deque([slack_bus])
        parent[slack_bus] = slack_bus

        while queue:
            node = queue.popleft()
            order.append(node)
            for nxt, edge_idx in adjacency[node]:
                if parent[nxt] >= 0:
                    continue
                parent[nxt] = node
                parent_edge[nxt] = edge_idx
                depth[nxt] = depth[node] + 1
                queue.append(nxt)

        if len(order) != self.n_bus:
            raise ValueError("The selected IEEE33 topology is not connected.")
        if len(self.closed_line_indices) != self.n_bus - 1:
            raise ValueError("The selected IEEE33 topology is connected but not radial.")
        return parent, parent_edge, np.asarray(order, dtype=int), depth


@dataclass
class PowerFlowResult:
    converged: bool
    iterations: int
    p_grid_mw: float
    q_grid_mvar: float
    loss_mw: float
    min_voltage_pu: float
    max_voltage_pu: float
    bus: pd.DataFrame
    branch: pd.DataFrame


def run_distflow(
    feeder: IEEE33Feeder,
    p_load_mw: Sequence[float],
    q_load_mvar: Sequence[float],
    p_gen_mw: Optional[Sequence[float]] = None,
    q_gen_mvar: Optional[Sequence[float]] = None,
    voltage_slack_pu: float = 1.0,
    max_iter: int = 100,
    tol: float = 1e-9,
) -> PowerFlowResult:
    n_bus = feeder.n_bus
    p_load = np.asarray(p_load_mw, dtype=float)
    q_load = np.asarray(q_load_mvar, dtype=float)
    p_gen = np.zeros(n_bus, dtype=float) if p_gen_mw is None else np.asarray(p_gen_mw, dtype=float)
    q_gen = np.zeros(n_bus, dtype=float) if q_gen_mvar is None else np.asarray(q_gen_mvar, dtype=float)

    if not (len(p_load) == len(q_load) == len(p_gen) == len(q_gen) == n_bus):
        raise ValueError("Load and generation arrays must all contain 33 values.")

    parent, parent_edge, order, depth = feeder.orient_from_slack(slack_bus=0)
    p_net_pu = (p_load - p_gen) / feeder.base.base_power_mva
    q_net_pu = (q_load - q_gen) / feeder.base.base_power_mva

    v_sq = np.full(n_bus, voltage_slack_pu ** 2, dtype=float)
    branch_p = np.zeros(len(feeder.line_no), dtype=float)
    branch_q = np.zeros(len(feeder.line_no), dtype=float)
    branch_l = np.zeros(len(feeder.line_no), dtype=float)
    converged = False

    for iteration in range(1, max_iter + 1):
        old_v_sq = v_sq.copy()
        subtree_p = p_net_pu.copy()
        subtree_q = q_net_pu.copy()
        branch_p.fill(0.0)
        branch_q.fill(0.0)
        branch_l.fill(0.0)

        for node in reversed(order[1:]):
            edge_idx = int(parent_edge[node])
            par = int(parent[node])
            r = float(feeder.r_pu[edge_idx])
            x = float(feeder.x_pu[edge_idx])
            p_down = float(subtree_p[node])
            q_down = float(subtree_q[node])
            v_parent = max(float(v_sq[par]), 1e-6)
            ell = (p_down * p_down + q_down * q_down) / v_parent
            branch_l[edge_idx] = ell
            branch_p[edge_idx] = p_down + r * ell
            branch_q[edge_idx] = q_down + x * ell
            subtree_p[par] += branch_p[edge_idx]
            subtree_q[par] += branch_q[edge_idx]

        v_sq[0] = voltage_slack_pu ** 2
        for node in order[1:]:
            edge_idx = int(parent_edge[node])
            par = int(parent[node])
            r = float(feeder.r_pu[edge_idx])
            x = float(feeder.x_pu[edge_idx])
            p = branch_p[edge_idx]
            q = branch_q[edge_idx]
            ell = branch_l[edge_idx]
            v_sq[node] = v_sq[par] - 2.0 * (r * p + x * q) + (r * r + x * x) * ell

        if float(np.max(np.abs(v_sq - old_v_sq))) <= tol:
            converged = True
            break

    voltage = np.sqrt(np.maximum(v_sq, 0.0))
    p_grid_mw = float(subtree_p[0] * feeder.base.base_power_mva)
    q_grid_mvar = float(subtree_q[0] * feeder.base.base_power_mva)
    loss_mw = float(np.sum(feeder.r_pu * branch_l) * feeder.base.base_power_mva)

    bus_rows = []
    for bus in range(n_bus):
        bus_rows.append(
            {
                "bus": bus + 1,
                "depth": int(depth[bus]),
                "p_load_mw": float(p_load[bus]),
                "q_load_mvar": float(q_load[bus]),
                "p_gen_mw": float(p_gen[bus]),
                "q_gen_mvar": float(q_gen[bus]),
                "p_net_mw": float(p_load[bus] - p_gen[bus]),
                "q_net_mvar": float(q_load[bus] - q_gen[bus]),
                "voltage_pu": float(voltage[bus]),
            }
        )

    branch_rows = []
    for node in order[1:]:
        edge_idx = int(parent_edge[node])
        par = int(parent[node])
        branch_rows.append(
            {
                "line_no": int(feeder.line_no[edge_idx]),
                "from_bus": par + 1,
                "to_bus": int(node) + 1,
                "r_ohm": float(feeder.r_ohm[edge_idx]),
                "x_ohm": float(feeder.x_ohm[edge_idx]),
                "p_from_mw": float(branch_p[edge_idx] * feeder.base.base_power_mva),
                "q_from_mvar": float(branch_q[edge_idx] * feeder.base.base_power_mva),
                "current_pu": float(np.sqrt(max(branch_l[edge_idx], 0.0))),
                "loss_mw": float(feeder.r_pu[edge_idx] * branch_l[edge_idx] * feeder.base.base_power_mva),
                "v_from_pu": float(voltage[par]),
                "v_to_pu": float(voltage[node]),
            }
        )

    return PowerFlowResult(
        converged=converged,
        iterations=iteration,
        p_grid_mw=p_grid_mw,
        q_grid_mvar=q_grid_mvar,
        loss_mw=loss_mw,
        min_voltage_pu=float(voltage.min()),
        max_voltage_pu=float(voltage.max()),
        bus=pd.DataFrame(bus_rows),
        branch=pd.DataFrame(branch_rows).sort_values("line_no").reset_index(drop=True),
    )


@dataclass
class DispatchResult:
    success: bool
    message: str
    p_gen_mw: np.ndarray
    generator_table: pd.DataFrame
    base_power_flow: PowerFlowResult
    dispatch_power_flow: PowerFlowResult
    objective_before: float
    objective_after: float


def dispatch_active_power(
    feeder: IEEE33Feeder,
    p_load_mw: Sequence[float],
    q_load_mvar: Sequence[float],
    dg_buses: Sequence[int],
    dg_pmax_mw: Sequence[float],
    dg_cost_usd_per_mwh: Sequence[float],
    grid_price_usd_per_mwh: float = 125.0,
    voltage_min_pu: float = 0.95,
    voltage_max_pu: float = 1.05,
    no_reverse_grid: bool = True,
    penalty_weight: float = 1e5,
) -> DispatchResult:
    n_bus = feeder.n_bus
    dg_idx = np.asarray([int(bus) - 1 for bus in dg_buses], dtype=int)
    pmax = np.asarray(dg_pmax_mw, dtype=float)
    gen_cost = np.asarray(dg_cost_usd_per_mwh, dtype=float)
    if len(dg_idx) != len(pmax) or len(pmax) != len(gen_cost):
        raise ValueError("dg_buses, dg_pmax_mw, and dg_cost_usd_per_mwh must have the same length.")
    if dg_idx.min() < 0 or dg_idx.max() >= n_bus:
        raise ValueError("DG bus numbers must be in 1..33.")

    p_load = np.asarray(p_load_mw, dtype=float)
    q_load = np.asarray(q_load_mvar, dtype=float)
    zero_gen = np.zeros(n_bus, dtype=float)
    base_pf = run_distflow(feeder, p_load, q_load, zero_gen)

    def expand_generation(pg: Sequence[float]) -> np.ndarray:
        gen = np.zeros(n_bus, dtype=float)
        for local_idx, bus_idx in enumerate(dg_idx):
            gen[bus_idx] += float(pg[local_idx])
        return gen

    def evaluate(pg: Sequence[float]) -> PowerFlowResult:
        return run_distflow(feeder, p_load, q_load, expand_generation(pg))

    def operating_cost(pg: Sequence[float]) -> float:
        pf = evaluate(pg)
        pg_arr = np.asarray(pg, dtype=float)
        grid_import = pf.p_grid_mw
        grid_cost = grid_price_usd_per_mwh * grid_import
        gen_operating_cost = float(np.dot(gen_cost, pg_arr))
        low = np.maximum(voltage_min_pu - pf.bus["voltage_pu"].to_numpy(), 0.0)
        high = np.maximum(pf.bus["voltage_pu"].to_numpy() - voltage_max_pu, 0.0)
        voltage_penalty = penalty_weight * float(np.sum(low * low + high * high))
        reverse_penalty = 0.0
        if no_reverse_grid:
            reverse_penalty = penalty_weight * float(max(-grid_import, 0.0) ** 2)
        return grid_cost + gen_operating_cost + voltage_penalty + reverse_penalty

    def voltage_lower_constraint(pg: Sequence[float]) -> np.ndarray:
        return evaluate(pg).bus["voltage_pu"].to_numpy() - voltage_min_pu

    def voltage_upper_constraint(pg: Sequence[float]) -> np.ndarray:
        return voltage_max_pu - evaluate(pg).bus["voltage_pu"].to_numpy()

    constraints: List[Dict[str, object]] = [
        {"type": "ineq", "fun": voltage_lower_constraint},
        {"type": "ineq", "fun": voltage_upper_constraint},
    ]
    if no_reverse_grid:
        constraints.append({"type": "ineq", "fun": lambda pg: np.asarray([evaluate(pg).p_grid_mw])})

    total_pv_available = float(np.sum(pmax))
    if total_pv_available > 1e-9:
        target_generation = min(total_pv_available, max(0.98 * float(np.sum(p_load)), 0.0))
        initial = pmax * (target_generation / total_pv_available)
    else:
        initial = np.zeros_like(pmax)
    result = minimize(
        operating_cost,
        initial,
        method="SLSQP",
        bounds=[(0.0, float(limit)) for limit in pmax],
        constraints=constraints,
        options={"maxiter": 200, "ftol": 1e-9, "disp": False},
    )

    pg_best = np.clip(result.x if result.x is not None else initial, 0.0, pmax)
    dispatch_pf = evaluate(pg_best)
    objective_before = operating_cost(np.zeros_like(pmax))
    objective_after = operating_cost(pg_best)
    voltage_values = dispatch_pf.bus["voltage_pu"].to_numpy()
    voltage_ok = bool(np.all(voltage_values >= voltage_min_pu - 1e-5) and np.all(voltage_values <= voltage_max_pu + 1e-5))
    grid_ok = bool((not no_reverse_grid) or dispatch_pf.p_grid_mw >= -1e-5)
    bounds_ok = bool(np.all(pg_best >= -1e-7) and np.all(pg_best <= pmax + 1e-7))
    accepted = bool(result.success or (voltage_ok and grid_ok and bounds_ok))
    message = str(result.message)
    if accepted and not result.success:
        message += "; final point satisfies dispatch constraints and is accepted for teaching analysis."

    generator_rows = []
    for local_idx, bus_idx in enumerate(dg_idx):
        generator_rows.append(
            {
                "pv_id": local_idx + 1,
                "bus": int(bus_idx) + 1,
                "p_available_mw": float(pmax[local_idx]),
                "p_dispatch_mw": float(pg_best[local_idx]),
                "p_curtailment_mw": float(max(pmax[local_idx] - pg_best[local_idx], 0.0)),
                "utilization_percent": float(pg_best[local_idx] / max(pmax[local_idx], 1e-9) * 100.0),
                "cost_usd_per_mwh": float(gen_cost[local_idx]),
            }
        )

    return DispatchResult(
        success=accepted,
        message=message,
        p_gen_mw=expand_generation(pg_best),
        generator_table=pd.DataFrame(generator_rows),
        base_power_flow=base_pf,
        dispatch_power_flow=dispatch_pf,
        objective_before=float(objective_before),
        objective_after=float(objective_after),
    )


def read_load_case(
    network_file: Path,
    load_file: Path,
    load_source: str,
    time_index: int = 12,
    load_scale: float = 1.0,
) -> Tuple[np.ndarray, np.ndarray]:
    if load_source == "timeseries":
        p, q = read_timeseries_load(load_file, time_index=time_index, load_scale=load_scale)
    elif load_source == "standard":
        p, q = standard_ieee33_loads()
        p = p * load_scale
        q = q * load_scale
    elif load_source == "busdata":
        bus = pd.read_excel(network_file, sheet_name="Busdata")
        p = np.zeros(33, dtype=float)
        q = np.zeros(33, dtype=float)
        for _, row in bus.iterrows():
            idx = int(row["Bus No."]) - 1
            p[idx] = float(row["P_load"])
            q[idx] = float(row["Q_load"])
        p = p * load_scale
        q = q * load_scale
    elif load_source in {"network_scenario", "scenario"}:
        p_data = pd.read_excel(network_file, sheet_name="P_Data")
        q_data = pd.read_excel(network_file, sheet_name="Q_Data")
        if time_index < 0 or time_index >= len(p_data):
            raise ValueError("time_index must be in [0, %d] for P_Data/Q_Data." % (len(p_data) - 1))
        p = p_data.iloc[time_index, 1:34].astype(float).to_numpy() * load_scale
        q = q_data.iloc[time_index, 1:34].astype(float).to_numpy() * load_scale
    else:
        raise ValueError("load_source must be timeseries, standard, busdata, or network_scenario.")
    return p, q


def parse_int_list(text: str) -> List[int]:
    return [int(item.strip()) for item in text.split(",") if item.strip()]


def parse_float_list(text: str) -> List[float]:
    return [float(item.strip()) for item in text.split(",") if item.strip()]


def save_plots(base_pf: PowerFlowResult, dispatch_pf: PowerFlowResult, output_dir: Path) -> None:
    import matplotlib.pyplot as plt

    bus = base_pf.bus["bus"].to_numpy()
    plt.figure(figsize=(9, 4.8))
    plt.plot(bus, base_pf.bus["voltage_pu"], marker="o", label="before dispatch")
    plt.plot(bus, dispatch_pf.bus["voltage_pu"], marker="s", label="after dispatch")
    plt.xlabel("Bus")
    plt.ylabel("Voltage (p.u.)")
    plt.title("IEEE33 voltage profile")
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_dir / "voltage_profile.png", dpi=160)
    plt.close()

    line = base_pf.branch["line_no"].to_numpy()
    plt.figure(figsize=(9, 4.8))
    plt.bar(line - 0.18, base_pf.branch["p_from_mw"], width=0.36, label="before dispatch")
    plt.bar(line + 0.18, dispatch_pf.branch["p_from_mw"], width=0.36, label="after dispatch")
    plt.xlabel("Line number")
    plt.ylabel("Active power from upstream bus (MW)")
    plt.title("IEEE33 branch active power distribution")
    plt.grid(True, axis="y", alpha=0.3)
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_dir / "branch_active_power.png", dpi=160)
    plt.close()


def write_outputs(
    result: DispatchResult,
    output_dir: Path,
    scenario: ScenarioData,
    make_plots: bool = True,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    result.base_power_flow.bus.to_csv(output_dir / "base_bus_results.csv", index=False)
    result.base_power_flow.branch.to_csv(output_dir / "base_branch_results.csv", index=False)
    result.dispatch_power_flow.bus.to_csv(output_dir / "dispatch_bus_results.csv", index=False)
    result.dispatch_power_flow.branch.to_csv(output_dir / "dispatch_branch_results.csv", index=False)
    result.generator_table.to_csv(output_dir / "dispatch_generators.csv", index=False)
    result.generator_table.to_csv(output_dir / "dispatch_pv_results.csv", index=False)

    scenario_table = pd.DataFrame(
        [
            {
                "time_index": scenario.time_index,
                "day": scenario.day,
                "hour": scenario.hour,
                "load_source": scenario.load_source,
                "p_load_total_mw": scenario.p_load_total_mw,
                "q_load_total_mvar": scenario.q_load_total_mvar,
                "pv_buses": ",".join(str(bus) for bus in scenario.pv_buses),
                "pv_available_total_mw": scenario.pv_available_total_mw,
                "pv_profile_columns": ",".join(scenario.pv_profile_columns),
            }
        ]
    )
    scenario_table.to_csv(output_dir / "scenario_inputs.csv", index=False)

    summary = pd.DataFrame(
        [
            {
                "case": "before_dispatch",
                "p_grid_mw": result.base_power_flow.p_grid_mw,
                "q_grid_mvar": result.base_power_flow.q_grid_mvar,
                "loss_mw": result.base_power_flow.loss_mw,
                "min_voltage_pu": result.base_power_flow.min_voltage_pu,
                "max_voltage_pu": result.base_power_flow.max_voltage_pu,
                "objective_usd_per_h": result.objective_before,
            },
            {
                "case": "after_dispatch",
                "p_grid_mw": result.dispatch_power_flow.p_grid_mw,
                "q_grid_mvar": result.dispatch_power_flow.q_grid_mvar,
                "loss_mw": result.dispatch_power_flow.loss_mw,
                "min_voltage_pu": result.dispatch_power_flow.min_voltage_pu,
                "max_voltage_pu": result.dispatch_power_flow.max_voltage_pu,
                "pv_available_total_mw": scenario.pv_available_total_mw,
                "pv_dispatch_total_mw": float(result.generator_table["p_dispatch_mw"].sum()),
                "pv_curtailment_total_mw": float(result.generator_table["p_curtailment_mw"].sum()),
                "objective_usd_per_h": result.objective_after,
            },
        ]
    )
    summary.to_csv(output_dir / "dispatch_summary.csv", index=False)
    if make_plots:
        save_plots(result.base_power_flow, result.dispatch_power_flow, output_dir)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="IEEE33 active power dispatch teaching program.")
    parser.add_argument("--network-file", default=str(DEFAULT_NETWORK_FILE))
    parser.add_argument("--load-file", default=str(DEFAULT_LOAD_FILE))
    parser.add_argument("--solar-file", default=str(DEFAULT_SOLAR_FILE))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument(
        "--load-source",
        choices=["timeseries", "standard", "busdata", "network_scenario", "scenario"],
        default="timeseries",
        help="timeseries reads IEEE33_Load_data.xlsx; network_scenario reads P_Data/Q_Data in Data_33bus_simple.xlsx.",
    )
    parser.add_argument("--time-index", type=int, default=12, help="0-based row used for both load and PV time series.")
    parser.add_argument("--load-scale", type=float, default=1.0)
    parser.add_argument("--pv-scale", type=float, default=1.0)
    parser.add_argument("--base-power-mva", type=float, default=10.0)
    parser.add_argument("--base-voltage-kv", type=float, default=12.66)
    parser.add_argument("--pv-buses", "--dg-buses", dest="pv_buses", default="7,14,18,25,30,33")
    parser.add_argument(
        "--pv-pmax-override",
        default="",
        help="Optional comma-separated PV available powers in MW. Empty means read the solar file.",
    )
    parser.add_argument("--pv-cost", "--dg-cost", dest="pv_cost", default="0,0,0,0,0,0")
    parser.add_argument("--grid-price", type=float, default=125.0)
    parser.add_argument("--voltage-min", type=float, default=0.95)
    parser.add_argument("--voltage-max", type=float, default=1.05)
    parser.add_argument("--allow-reverse-grid", action="store_true")
    parser.add_argument("--no-plots", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    base = SystemBase(base_power_mva=args.base_power_mva, base_voltage_kv=args.base_voltage_kv)
    network_file = Path(args.network_file)
    load_file = Path(args.load_file)
    solar_file = Path(args.solar_file)
    feeder = IEEE33Feeder.from_excel(network_file, base=base, use_default_radial=True)
    p_load, q_load = read_load_case(
        network_file=network_file,
        load_file=load_file,
        load_source=args.load_source,
        time_index=args.time_index,
        load_scale=args.load_scale,
    )

    pv_buses = parse_int_list(args.pv_buses)
    if args.pv_pmax_override.strip():
        pv_available = np.asarray(parse_float_list(args.pv_pmax_override), dtype=float)
        pv_profile_columns = ["manual_override_%d" % (idx + 1) for idx in range(len(pv_available))]
    else:
        pv_available, pv_profile_columns = read_pv_available(
            solar_file=solar_file,
            time_index=args.time_index,
            pv_scale=args.pv_scale,
            n_pv=len(pv_buses),
        )
    pv_cost = parse_float_list(args.pv_cost)
    if len(pv_cost) == 1 and len(pv_buses) > 1:
        pv_cost = pv_cost * len(pv_buses)

    scenario = ScenarioData(
        time_index=args.time_index,
        day=int(args.time_index // 24 + 1),
        hour=int(args.time_index % 24),
        load_source=args.load_source,
        p_load_mw=p_load,
        q_load_mvar=q_load,
        pv_buses=pv_buses,
        pv_available_mw=np.asarray(pv_available, dtype=float),
        pv_profile_columns=pv_profile_columns,
    )

    result = dispatch_active_power(
        feeder=feeder,
        p_load_mw=p_load,
        q_load_mvar=q_load,
        dg_buses=pv_buses,
        dg_pmax_mw=pv_available,
        dg_cost_usd_per_mwh=pv_cost,
        grid_price_usd_per_mwh=args.grid_price,
        voltage_min_pu=args.voltage_min,
        voltage_max_pu=args.voltage_max,
        no_reverse_grid=not args.allow_reverse_grid,
    )
    output_dir = Path(args.output_dir)
    write_outputs(result, output_dir, scenario=scenario, make_plots=not args.no_plots)

    print("SLSQP success:", result.success)
    print("Solver message:", result.message)
    print("Output directory:", output_dir.resolve())
    print("Input files:")
    print("  network:", network_file.resolve())
    print("  load   :", load_file.resolve())
    print("  solar  :", solar_file.resolve())
    print("Time index: %d (day %d, hour %d)" % (scenario.time_index, scenario.day, scenario.hour))
    print("Load total: P = %.6f MW, Q = %.6f Mvar" % (scenario.p_load_total_mw, scenario.q_load_total_mvar))
    print("PV available total: %.6f MW" % scenario.pv_available_total_mw)
    print("")
    print("Before dispatch: grid P = %.6f MW, loss = %.6f MW, Vmin = %.5f p.u." % (
        result.base_power_flow.p_grid_mw,
        result.base_power_flow.loss_mw,
        result.base_power_flow.min_voltage_pu,
    ))
    print("After dispatch : grid P = %.6f MW, loss = %.6f MW, Vmin = %.5f p.u." % (
        result.dispatch_power_flow.p_grid_mw,
        result.dispatch_power_flow.loss_mw,
        result.dispatch_power_flow.min_voltage_pu,
    ))
    print("")
    print("PV active-power dispatch:")
    print(result.generator_table.to_string(index=False))


if __name__ == "__main__":
    main()
