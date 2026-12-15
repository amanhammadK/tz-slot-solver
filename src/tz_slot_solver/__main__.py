"""Allow running the package via ``python -m tz_slot_solver``."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
