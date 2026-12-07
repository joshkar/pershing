"""Pershing adapter — bridges the Pershing operator panel to the Loom engine.

This package provides a small Python plugin that subscribes to Loom's §11
extension hooks and transforms a Loom snapshot into a Pershing-compatible
target directory (meta.json, captures/, per-slug serving paths). It replaces
the legacy static cloner (lib/cloner.php) for targets created in adaptive mode.

All functionality here runs under operator control; the Pershing framework's
usage policy applies to any target captured.
"""

from __future__ import annotations

from pershing_adapter.__about__ import __version__

__all__ = ["__version__"]
