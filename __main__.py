"""Run the complete skill folder from any working directory."""
from pathlib import Path
import runpy

runpy.run_path(str(Path(__file__).resolve().parent / "scripts" / "handoff.py"), run_name="__main__")
