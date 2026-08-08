"""Tool registry. Walks this folder, imports everything, builds the schema list.

Adding a capability means dropping one new file in here and nothing else.
Each module exports:

    SCHEMA : dict   the Anthropic tool definition
    run    : callable(**kwargs) -> str, OR absent for server-side tools

A module with no `run` (search_web) is a server-side tool: Anthropic executes
it and returns the result inline, so there is nothing local to dispatch. It
still appears in SCHEMAS so Claude knows it exists.

run() returns a short string that goes straight back to Claude as the tool
result. Raise an exception to signal failure; the agent catches it and marks
the tool_result as an error so Claude can recover and explain itself.
"""

import importlib
import pkgutil
import traceback
from pathlib import Path

SCHEMAS: list[dict] = []
DISPATCH: dict[str, callable] = {}


def _discover() -> None:
    package_dir = Path(__file__).parent

    for module_info in pkgutil.iter_modules([str(package_dir)]):
        name = module_info.name
        if name.startswith("_"):
            continue

        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except Exception:
            # One broken tool must not take down the whole assistant.
            print(f"[tools] failed to import {name}:\n{traceback.format_exc()}")
            continue

        # A module may veto its own registration. A disabled tool is not
        # merely refused at call time -- Claude never sees it in the tool
        # list, so it cannot try and cannot apologise for failing.
        gate = getattr(module, "enabled", None)
        if callable(gate) and not gate():
            continue

        schema = getattr(module, "SCHEMA", None)
        if not isinstance(schema, dict) or "name" not in schema:
            print(f"[tools] {name} has no valid SCHEMA, skipping")
            continue

        SCHEMAS.append(schema)

        run = getattr(module, "run", None)
        if callable(run):
            DISPATCH[schema["name"]] = run


_discover()


def execute(name: str, arguments: dict) -> str:
    """Run one tool by name. Raises KeyError if it is not a local tool."""
    return DISPATCH[name](**arguments)


def names() -> list[str]:
    return [s["name"] for s in SCHEMAS]
