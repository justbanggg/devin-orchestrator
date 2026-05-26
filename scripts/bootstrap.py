#!/usr/bin/env python3
"""scripts/bootstrap.py — wrapper that invokes app.bootstrap.

Run from outside the container:
    docker compose run --rm orchestrator python -m app.bootstrap

Or directly from the host (with deps installed):
    python -m app.bootstrap
"""

from app.bootstrap import main

if __name__ == "__main__":
    main()
