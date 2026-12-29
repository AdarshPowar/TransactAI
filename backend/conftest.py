import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Mirror the API import path without shadowing the root training CLI.
if str(ROOT / "backend") not in sys.path:
    sys.path.append(str(ROOT / "backend"))
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
