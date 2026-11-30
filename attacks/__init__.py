"""
Attacks package with auto-discovery mechanism.
Any Python file in this folder defining a function decorated with @attack("name")
is automatically discovered and registered.
"""

from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path
from typing import Callable

# Registry mapping attack names to their generator functions
ATTACK_REGISTRY: dict[str, dict] = {}


def attack(name: str, description: str = ""):
    """Decorator to register an attack scenario generator."""
    def decorator(fn: Callable):
        ATTACK_REGISTRY[name] = {
            "name": name,
            "description": description or fn.__doc__ or f"{name} attack scenario",
            "func": fn,
        }
        return fn
    return decorator


def load_attacks() -> dict[str, dict]:
    """Auto-discover all attack modules in the attacks package directory."""
    pkg_dir = Path(__file__).parent
    for _, module_name, is_pkg in pkgutil.iter_modules([str(pkg_dir)]):
        if not is_pkg and module_name not in ("generators", "__init__"):
            importlib.import_module(f"attacks.{module_name}")
    return ATTACK_REGISTRY
