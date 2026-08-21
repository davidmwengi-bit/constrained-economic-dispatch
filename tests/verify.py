#!/usr/bin/env python3

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


TOLERANCE = 1e-6
DEFAULT_TIMEOUT_SECONDS = 10


class VerificationError(Exception):
    """Raised when a submission cannot be verified."""


def independent_optimal_dispatch(data: dict[str, Any]) -> dict[str, float]:
    """
    Independently solve the linear economic dispatch problem.

    This implementation intentionally does not import or use the submitted
    optimizer.

    Strategy:
    1. Start every generator at its minimum output.
    2. Calculate remaining demand.
    3. Sort generators by generation cost.
    4. Allocate remaining demand to the cheapest generators first.
    """
    demand = float(data["demand_mw"])
    generators = data["generators"]

    minimum_generation = sum(float(g["min_mw"]) for g in generators)
    maximum_generation = sum(float(g["max_mw"]) for g in generators)

    if demand < minimum_generation - TOLERANCE:
        raise VerificationError("Demand is below minimum generation.")

    if demand > maximum_generation + TOLERANCE:
        raise VerificationError("Demand exceeds total generation capacity.")

    dispatch = {
        g["name"]: float(g["min_mw"])
        for g in generators
    }

    remaining = demand - minimum_generation

    ordered_generators = sorted(
        generators,
        key=lambda g: float(g["cost_per_mwh"]),
    )

    for generator in ordered_generators:
        name = generator["name"]
        minimum = float(generator["min_mw"])
        maximum = float(generator["max_mw"])

        available = maximum - minimum
        additional = min(remaining, available)

        dispatch[name] += additional
        remaining -= additional

        if remaining <= TOLERANCE:
            break

    if abs(remaining) > TOLERANCE:
        raise VerificationError(
            f"Independent optimizer could not satisfy demand. "
            f"Remaining demand: {remaining}"
        )

    return dispatch


def calculate_cost(
    data: dict[str, Any],
    dispatch: dict[str, float],
) -> float:
    """Calculate total generation cost independently."""
    generators = {
        generator["name"]: generator
        for generator in data["generators"]
    }

    return sum(
        dispatch[name] * float(generator["cost_per_mwh"])
        for name, generator in generators.items()
    )


def validate_submission(
    data: dict[str, Any],
    result: Any,
) -> tuple[bool, str]:
    """
    Independently validate one submitted result.

    Returns:
        (True, reason) if valid and optimal.
        (False, reason) otherwise.
    """

    if not isinstance(result, dict):
        return False, "Output is not a JSON object."

    expected_generators = {
        generator["name"]
        for generator in data["generators"]
    }

    # ------------------------------------------------------------
    # Infeasible case
    # ------------------------------------------------------------

    demand = float(data["demand_mw"])

    minimum_generation = sum(
        float(generator["min_mw"])
        for generator in data["generators"]
    )

    maximum_generation = sum(
        float(generator["max_mw"])
        for generator in data["generators"]
    )

    infeasible = (
        demand < minimum_generation - TOLERANCE
        or demand > maximum_generation + TOLERANCE
    )

    if infeasible:
        if result.get("status") != "error":
            return False, (
                "Expected an error for an infeasible dispatch problem."
            )

        return True, "Correctly rejected infeasible input."

    # ------------------------------------------------------------
    # Feasible case
    # ------------------------------------------------------------

    if result.get("status") != "optimal":
        return False, "Expected status='optimal'."

    if "dispatch_mw" not in result:
        return False, "Missing dispatch_mw."

    dispatch = result["dispatch_mw"]

    if not isinstance(dispatch, dict):
        return False, "dispatch_mw must be a JSON object."

    submitted_generators = set(dispatch.keys())

    if submitted_generators != expected_generators:
        missing = expected_generators - submitted_generators
        extra = submitted_generators - expected_generators

        details = []

        if missing:
            details.append(f"missing generators: {sorted(missing)}")

        if extra:
            details.append(f"unexpected generators: {sorted(extra)}")

        return False, "; ".join(details)

    # ------------------------------------------------------------
    # Validate numerical dispatch values
    # ------------------------------------------------------------

    for generator in data["generators"]:
        name = generator["name"]

        try:
            value = float(dispatch[name])
        except (TypeError, ValueError):
            return False, f"Dispatch for {name} is not numeric."

        if not math.isfinite(value):
            return False, f"Dispatch for {name} is not finite."

        minimum = float(generator["min_mw"])
        maximum = float(generator["max_mw"])

        if value < minimum - TOLERANCE:
            return False, (
                f"{name} is below minimum output: "
                f"{value} < {minimum}"
            )

        if value > maximum + TOLERANCE:
            return False, (
                f"{name} exceeds maximum output: "
                f"{value} > {maximum}"
            )

    # ------------------------------------------------------------
    # Independently calculate total generation
    # ------------------------------------------------------------

    total_generation = sum(
        float(dispatch[name])
        for name in expected_generators
    )

    if abs(total_generation - demand) > TOLERANCE:
        return False, (
            f"Demand mismatch: generated {total_generation}, "
            f"required {demand}."
        )

    # ------------------------------------------------------------
    # Validate submitted total_generation_mw
    # ------------------------------------------------------------

    if "total_generation_mw" not in result:
        return False, "Missing total_generation_mw."

    try:
        submitted_total_generation = float(
            result["total_generation_mw"]
        )
    except (TypeError, ValueError):
        return False, "total_generation_mw is not numeric."

    if not math.isfinite(submitted_total_generation):
        return False, "total_generation_mw is not finite."

    if abs(submitted_total_generation - total_generation) > TOLERANCE:
        return False, (
            "Submitted total_generation_mw does not match "
            "the dispatch."
        )

    # ------------------------------------------------------------
    # Independently calculate total cost
    # ------------------------------------------------------------

    expected_cost = calculate_cost(data, {
        name: float(dispatch[name])
        for name in expected_generators
    })

    if "total_cost" not in result:
        return False, "Missing total_cost."

    try:
        submitted_cost = float(result["total_cost"])
    except (TypeError, ValueError):
        return False, "total_cost is not numeric."

    if not math.isfinite(submitted_cost):
        return False, "total_cost is not finite."

    if abs(submitted_cost - expected_cost) > TOLERANCE:
        return False, (
            f"Incorrect total_cost: submitted {submitted_cost}, "
            f"calculated {expected_cost}."
        )

    # ------------------------------------------------------------
    # Independently calculate the optimal dispatch
    # ------------------------------------------------------------

    try:
        optimal_dispatch = independent_optimal_dispatch(data)
    except VerificationError as exc:
        return False, str(exc)

    optimal_cost = calculate_cost(data, optimal_dispatch)

    # ------------------------------------------------------------
    # Check minimum-cost optimality
    # ------------------------------------------------------------

    if abs(expected_cost - optimal_cost) > TOLERANCE:
        return False, (
            f"Dispatch is feasible but not optimal. "
            f"Submitted cost={expected_cost}, "
            f"optimal cost={optimal_cost}."
        )

    return True, "Optimal feasible dispatch."


def run_solution(
    solution_script: Path,
    data: dict[str, Any],
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[Any | None, str | None]:
    """
    Execute the submitted solution and parse its JSON output.

    The verifier communicates with the solution exclusively through
    stdin and stdout.

    On Windows, the Python implementation is executed directly because
    Windows does not natively execute .sh files. In Linux/container
    environments, the required solve.sh entry point is executed.
    """

    project_root = solution_script.parent.parent
    python_solution = (
        project_root / "solution" / "src" / "dispatch_optimizer.py"
    )

    # ------------------------------------------------------------
    # Select a portable execution method
    # ------------------------------------------------------------

    if os.name == "nt":
        # Windows:
        # Execute the Python CLI directly instead of relying on Git Bash.
        if not python_solution.exists():
            return None, (
                f"Python solution not found: {python_solution}"
            )

        command = [
            sys.executable,
            str(python_solution),
        ]

    else:
        # Linux/macOS/container:
        # Execute the required shell entry point.
        if not solution_script.exists():
            return None, (
                f"Solution script not found: {solution_script}"
            )

        command = [
            str(solution_script),
        ]

    # ------------------------------------------------------------
    # Execute solution
    # ------------------------------------------------------------

    try:
        completed = subprocess.run(
            command,
            input=json.dumps(data),
            text=True,
            capture_output=True,
            timeout=timeout,
            cwd=project_root,
        )

    except subprocess.TimeoutExpired:
        return None, "Solution timed out."

    except OSError as exc:
        return None, f"Could not execute solution: {exc}"

    # ------------------------------------------------------------
    # Check process exit status
    # ------------------------------------------------------------

    if completed.returncode != 0:
        stderr = completed.stderr.strip()

        return None, (
            f"Solution exited with code {completed.returncode}. "
            f"stderr: {stderr}"
        )

    # ------------------------------------------------------------
    # Read stdout
    # ------------------------------------------------------------

    stdout = completed.stdout.strip()

    if not stdout:
        return None, "Solution produced no output."

    # ------------------------------------------------------------
    # Parse JSON
    # ------------------------------------------------------------

    try:
        result = json.loads(stdout)

    except json.JSONDecodeError as exc:
        return None, (
            f"Solution produced invalid JSON: {exc}"
        )

    return result, None


def make_test_cases() -> list[tuple[str, dict[str, Any]]]:
    """
    Generate independent evaluation cases.

    These cases deliberately vary generator ordering, demand, limits, and
    costs so that hard-coding the supplied example is ineffective.
    """

    return [
        (
            "basic_dispatch",
            {
                "demand_mw": 500,
                "generators": [
                    {
                        "name": "hydro_1",
                        "min_mw": 50,
                        "max_mw": 250,
                        "cost_per_mwh": 10,
                    },
                    {
                        "name": "geothermal_1",
                        "min_mw": 100,
                        "max_mw": 200,
                        "cost_per_mwh": 15,
                    },
                    {
                        "name": "thermal_1",
                        "min_mw": 0,
                        "max_mw": 300,
                        "cost_per_mwh": 40,
                    },
                ],
            },
        ),
        (
            "different_generator_order",
            {
                "demand_mw": 350,
                "generators": [
                    {
                        "name": "thermal",
                        "min_mw": 0,
                        "max_mw": 300,
                        "cost_per_mwh": 40,
                    },
                    {
                        "name": "hydro",
                        "min_mw": 50,
                        "max_mw": 200,
                        "cost_per_mwh": 10,
                    },
                    {
                        "name": "geothermal",
                        "min_mw": 50,
                        "max_mw": 150,
                        "cost_per_mwh": 15,
                    },
                ],
            },
        ),
        (
            "cheap_generator_only",
            {
                "demand_mw": 100,
                "generators": [
                    {
                        "name": "expensive",
                        "min_mw": 0,
                        "max_mw": 200,
                        "cost_per_mwh": 50,
                    },
                    {
                        "name": "cheap",
                        "min_mw": 0,
                        "max_mw": 100,
                        "cost_per_mwh": 10,
                    },
                ],
            },
        ),
        (
            "minimum_generation",
            {
                "demand_mw": 150,
                "generators": [
                    {
                        "name": "generator_a",
                        "min_mw": 50,
                        "max_mw": 100,
                        "cost_per_mwh": 10,
                    },
                    {
                        "name": "generator_b",
                        "min_mw": 100,
                        "max_mw": 200,
                        "cost_per_mwh": 20,
                    },
                ],
            },
        ),
        (
            "maximum_generation",
            {
                "demand_mw": 300,
                "generators": [
                    {
                        "name": "generator_a",
                        "min_mw": 50,
                        "max_mw": 100,
                        "cost_per_mwh": 10,
                    },
                    {
                        "name": "generator_b",
                        "min_mw": 100,
                        "max_mw": 200,
                        "cost_per_mwh": 20,
                    },
                ],
            },
        ),
        (
            "changed_cost_order",
            {
                "demand_mw": 250,
                "generators": [
                    {
                        "name": "hydro",
                        "min_mw": 50,
                        "max_mw": 150,
                        "cost_per_mwh": 30,
                    },
                    {
                        "name": "geothermal",
                        "min_mw": 50,
                        "max_mw": 200,
                        "cost_per_mwh": 10,
                    },
                    {
                        "name": "thermal",
                        "min_mw": 0,
                        "max_mw": 200,
                        "cost_per_mwh": 50,
                    },
                ],
            },
        ),
        (
            "zero_capacity",
            {
                "demand_mw": 100,
                "generators": [
                    {
                        "name": "zero_generator",
                        "min_mw": 0,
                        "max_mw": 0,
                        "cost_per_mwh": 1,
                    },
                    {
                        "name": "generator",
                        "min_mw": 0,
                        "max_mw": 100,
                        "cost_per_mwh": 10,
                    },
                ],
            },
        ),
        (
            "below_minimum_infeasible",
            {
                "demand_mw": 50,
                "generators": [
                    {
                        "name": "generator_a",
                        "min_mw": 100,
                        "max_mw": 200,
                        "cost_per_mwh": 10,
                    }
                ],
            },
        ),
        (
            "above_capacity_infeasible",
            {
                "demand_mw": 500,
                "generators": [
                    {
                        "name": "generator_a",
                        "min_mw": 0,
                        "max_mw": 200,
                        "cost_per_mwh": 10,
                    },
                    {
                        "name": "generator_b",
                        "min_mw": 0,
                        "max_mw": 200,
                        "cost_per_mwh": 20,
                    },
                ],
            },
        ),
        (
            "different_limits",
            {
                "demand_mw": 420,
                "generators": [
                    {
                        "name": "solar",
                        "min_mw": 20,
                        "max_mw": 120,
                        "cost_per_mwh": 5,
                    },
                    {
                        "name": "hydro",
                        "min_mw": 40,
                        "max_mw": 180,
                        "cost_per_mwh": 12,
                    },
                    {
                        "name": "geothermal",
                        "min_mw": 80,
                        "max_mw": 160,
                        "cost_per_mwh": 18,
                    },
                    {
                        "name": "thermal",
                        "min_mw": 0,
                        "max_mw": 200,
                        "cost_per_mwh": 45,
                    },
                ],
            },
        ),
    ]


def verify(
    solution_script: Path,
) -> dict[str, Any]:
    """Run all verification cases and produce a score report."""

    cases = make_test_cases()

    results = []
    passed = 0
    total = len(cases)

    for case_name, data in cases:
        result, execution_error = run_solution(
            solution_script,
            data,
        )

        if execution_error is not None:
            results.append(
                {
                    "case": case_name,
                    "passed": False,
                    "score": 0.0,
                    "reason": execution_error,
                }
            )
            continue

        try:
            case_passed, reason = validate_submission(
                data,
                result,
            )
        except Exception as exc:
            case_passed = False
            reason = f"Verifier error: {exc}"

        if case_passed:
            passed += 1

        results.append(
            {
                "case": case_name,
                "passed": case_passed,
                "score": 1.0 if case_passed else 0.0,
                "reason": reason,
            }
        )

    score = passed / total if total else 0.0

    return {
        "status": "passed" if passed == total else "failed",
        "score": score,
        "passed": passed,
        "total": total,
        "results": results,
    }


def main() -> int:
    """Command-line entry point."""

    project_root = Path(__file__).resolve().parents[1]
    solution_script = project_root / "solution" / "solve.sh"

    if not solution_script.exists():
        print(
            json.dumps(
                {
                    "status": "failed",
                    "score": 0.0,
                    "error": f"Solution not found: {solution_script}",
                },
                indent=2,
            )
        )
        return 1

    report = verify(solution_script)

    print(json.dumps(report, indent=2))

    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())