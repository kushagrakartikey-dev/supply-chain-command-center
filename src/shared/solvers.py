"""Solver selection for PuLP models (same conventions as logistics-and-network-design/src/shared/solvers.py).

PuLP 2.x bundles CBC; PuLP >= 4 may ship without it. Preference order:
HiGHS (``highspy``) -> CBC -> HiGHS command line -> CP-SAT (pure-integer models only) / GLOP (pure LPs).

OR-Tools wheels embed their own HiGHS symbols: once OR-Tools routing is imported, ``highspy`` is
unavailable to PuLP. Models here are therefore written so that a fallback is always valid: the
p-median is pure-integer with integer objective coefficients (CP-SAT safe), and the multi-echelon and
sourcing allocation models are pure LPs (GLOP safe).
"""

from __future__ import annotations

import pulp


def _available() -> set[str]:
    return set(pulp.listSolvers(onlyAvailable=True))


def get_mip_solver(time_limit_s: int = 120, msg: bool = False, pure_integer: bool = False) -> pulp.LpSolver:
    available = _available()
    if "HiGHS" in available:
        return pulp.HiGHS(msg=msg, timeLimit=time_limit_s)
    if "PULP_CBC_CMD" in available:
        return pulp.PULP_CBC_CMD(msg=msg, timeLimit=time_limit_s)
    if "HiGHS_CMD" in available:
        return pulp.HiGHS_CMD(msg=msg, timeLimit=time_limit_s)
    if "CPSAT" in available and pure_integer:
        return pulp.CPSAT(msg=msg, timeLimit=time_limit_s)
    raise RuntimeError(f"No suitable MIP solver for PuLP (pure_integer={pure_integer}). Found: {sorted(available)}")


def get_lp_solver(time_limit_s: int = 60, msg: bool = False) -> pulp.LpSolver:
    available = _available()
    for name in ("HiGHS", "PULP_CBC_CMD", "HiGHS_CMD"):
        if name in available:
            return get_mip_solver(time_limit_s, msg)
    if "GLOP" in available:
        return pulp.GLOP(msg=msg)
    raise RuntimeError(f"No LP solver for PuLP. Found: {sorted(available)}")


def new_var(prob: pulp.LpProblem, name: str, low: float | None = None, up: float | None = None, cat: str = "Continuous"):
    """Create a decision variable on PuLP 2.x (``LpVariable``) or 4.x (``prob.add_variable``)."""
    if hasattr(prob, "add_variable"):
        return prob.add_variable(name, lowBound=low, upBound=up, cat=cat)
    return pulp.LpVariable(name, lowBound=low, upBound=up, cat=cat)


def solve(prob: pulp.LpProblem, solver: pulp.LpSolver) -> str:
    """Solve and return a normalised status string (``Optimal``, ``Infeasible``, ...)."""
    result = prob.solve(solver)
    status = getattr(result, "status", None)
    if status is not None and hasattr(status, "name"):
        return str(status.name)
    return str(pulp.LpStatus[prob.status])


def value(v) -> float:
    x = v.value() if hasattr(v, "value") else pulp.value(v)
    return float(x or 0.0)
