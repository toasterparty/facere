"""Stands in for the game: loads the packed levels and prints each one's size and coins."""

import json
import sys
from pathlib import Path

levels = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for name, rows in levels.items():
    coins = sum(row.count("coin") for row in rows)
    print(f"{name}: {len(rows[0])} x {len(rows)}, {coins} coins")
