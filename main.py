"""
MarketHelm — main entry point (convenience wrapper for the CLI).

This is a convenience wrapper for the CLI interface.
- CLI presentation: markethelm/cli/commands.py
- Core workflow logic: markethelm/workflows/tracker.py

You can also run directly:
  python -m markethelm.cli.commands     # CLI interface
  python -m markethelm.workflows.tracker  # Direct workflow (programmatic)
"""

from markethelm.cli import commands


def run() -> int:
    """Run the CLI convenience entry point."""

    return commands.main()


if __name__ == "__main__":
    raise SystemExit(run())
