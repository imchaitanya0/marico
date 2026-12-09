"""Run CS01-CS19, surprise, adversarial and noisy scenarios plus failure drills (offline, no API keys).
Run: .venv/bin/python scripts/run_scenarios.py [output_dir]   Exit code 1 if anything fails."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.eval.report import main

sys.exit(main(sys.argv[1:]))
