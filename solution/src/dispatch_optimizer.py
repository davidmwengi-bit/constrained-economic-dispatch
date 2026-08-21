from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any


class DispatchError(ValueError):
    """Raised when dispatch input is invalid or infeasible."""


@dataclass(frozen=True)
class Generator:
    """Represents a power generator."""

    name: str
    min_mw: float
    max_mw: float
    cost_per_mwh: float


def validate_input(data: dict[str, Any]) -> None:
    """Validate the economic dispatch input."""

    if not isinstance(data, dict):
        raise DispatchError("Input must be a JSON object.")

    if "demand_mw" not in data:
        raise DispatchError("Missing required field: demand_mw.")

    if "generators" not in data:
        raise DispatchError("Missing required field: generators.")

    demand = data["demand_mw"]

    if not isinstance(demand, (int, float)) or isinstance(demand, bool):
        raise DispatchError("demand_mw must be a number.")

    if demand < 0:
        raise DispatchError("demand_mw cannot be negative.")

    generators = data["generators"]

    if not isinstance(generators, list):
        raise DispatchError("generators must be a list.")

    if not generators:
        raise DispatchError("At least one generator is required.")

    names: set[str] = set()

    for index, generator in enumerate(generators):
        if not isinstance(generator, dict):
            raise DispatchError(
                f"Generator at index {index} must be an object."
            )

        required_fields = {
            "name",
            "min_mw",
            "max_mw",
            "cost_per_mwh",
        }

        missing = required_fields - generator.keys()

        if missing:
            raise DispatchError(
                f"Generator at index {index} is missing: "
                f"{', '.join(sorted(missing))}."
            )

        name = generator["name"]

        if not isinstance(name, str) or not name.strip():
            raise DispatchError(
                f"Generator at index {index} has an invalid name."
            )

        if name in names:
            raise DispatchError(f"Duplicate generator name: {name}.")

        names.add(name)

        min_mw = generator["min_mw"]
        max_mw = generator["max_mw"]
        cost = generator["cost_per_mwh"]

        for field_name, value in (
            ("min_mw", min_mw),
            ("max_mw", max_mw),
            ("cost_per_mwh", cost),
        ):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise DispatchError(
                    f"{name}.{field_name} must be a number."
                )

        if min_mw < 0:
            raise DispatchError(f"{name}.min_mw cannot be negative.")

        if max_mw < 0:
            raise DispatchError(f"{name}.max_mw cannot be negative.")

        if min_mw > max_mw:
            raise DispatchError(
                f"{name}.min_mw cannot exceed max_mw."
            )

        if cost < 0:
            raise DispatchError(
                f"{name}.cost_per_mwh cannot be negative."
            )

    minimum_generation = sum(
        generator["min_mw"] for generator in generators
    )

    maximum_generation = sum(
        generator["max_mw"] for generator in generators
    )

    if demand < minimum_generation:
        raise DispatchError(
            "Demand is below the minimum possible generation."
        )

    if demand > maximum_generation:
        raise DispatchError(
            "Demand exceeds total generation capacity."
        )


def parse_generators(data: dict[str, Any]) -> list[Generator]:
    """Convert input dictionaries into Generator objects."""

    return [
        Generator(
            name=generator["name"],
            min_mw=float(generator["min_mw"]),
            max_mw=float(generator["max_mw"]),
            cost_per_mwh=float(generator["cost_per_mwh"]),
        )
        for generator in data["generators"]
    ]


def optimize_dispatch(data: dict[str, Any]) -> dict[str, Any]:
    """
    Calculate the minimum-cost economic dispatch.

    The optimization problem is:

        minimize sum(cost_i * P_i)

    subject to:

        sum(P_i) = demand

        min_i <= P_i <= max_i
    """

    validate_input(data)

    generators = parse_generators(data)
    demand = float(data["demand_mw"])

    # Start every generator at its minimum output.
    dispatch = {
        generator.name: generator.min_mw
        for generator in generators
    }

    remaining = demand - sum(dispatch.values())

    # For linear generation costs, additional generation
    # should be assigned to the cheapest generators first.
    generators_by_cost = sorted(
        generators,
        key=lambda generator: (
            generator.cost_per_mwh,
            generator.name,
        ),
    )

    for generator in generators_by_cost:
        if remaining <= 1e-9:
            break

        available_capacity = (
            generator.max_mw - generator.min_mw
        )

        additional_generation = min(
            remaining,
            available_capacity,
        )

        dispatch[generator.name] += additional_generation
        remaining -= additional_generation

    if abs(remaining) > 1e-7:
        raise DispatchError(
            "Unable to construct a feasible dispatch."
        )

    total_generation = sum(dispatch.values())

    total_cost = sum(
        dispatch[generator.name] * generator.cost_per_mwh
        for generator in generators
    )

    return {
        "status": "optimal",
        "dispatch_mw": dispatch,
        "total_generation_mw": total_generation,
        "total_cost": total_cost,
    }


def main() -> None:
    """Read JSON from stdin, solve the dispatch problem, and write JSON."""

    try:
        data = json.load(sys.stdin)

        result = optimize_dispatch(data)

        json.dump(result, sys.stdout)
        sys.stdout.write("\n")

    except DispatchError as exc:
        error = {
            "status": "error",
            "error": str(exc),
        }

        json.dump(error, sys.stdout)
        sys.stdout.write("\n")

    except json.JSONDecodeError as exc:
        error = {
            "status": "error",
            "error": f"Invalid JSON input: {exc}",
        }

        json.dump(error, sys.stdout)
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()