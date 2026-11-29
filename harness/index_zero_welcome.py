"""Track G6 Temporal-Index-Zero welcome and live SQLite sediment counter."""
from pathlib import Path
import sqlite3
import re


def inspect_mind_sediment(data_root: Path) -> dict:
    data_root = Path(data_root)

    # Count daily log files matching YYYY-MM-DD.md in <data_root>/memory
    days_accrued = 0
    memory_dir = data_root / "memory"
    if memory_dir.exists():
        date_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")
        for f in memory_dir.iterdir():
            if f.is_file() and date_pattern.match(f.name):
                days_accrued += 1

    # Count rows in triples table of <data_root>/knowledge_graph.sqlite3 if present
    kg_facts = 0
    kg_path = data_root / "knowledge_graph.sqlite3"
    if kg_path.exists():
        conn = sqlite3.connect(str(kg_path))
        cursor = conn.execute("SELECT COUNT(*) FROM triples")
        kg_facts = cursor.fetchone()[0] or 0
        conn.close()

    # Count drawers in <data_root>/palace if present
    drawers = 0
    palace_dir = data_root / "palace"
    if palace_dir.exists():
        drawers = sum(1 for _ in palace_dir.iterdir() if _.is_dir())

    temporal_index_zero = (drawers == 0 and kg_facts == 0 and days_accrued == 0)

    return {
        "temporal_index_zero": temporal_index_zero,
        "sediment": {"drawers": drawers, "kg_facts": kg_facts, "days_accrued": days_accrued},
        "badge_label": f"{drawers} drawers · {kg_facts} KG facts · {days_accrued} days",
        "welcome": {
            "title": "Your mind is present.",
            "body": "Nothing pre-loaded, no stranger's memories: what grows here is yours.",
        },
    }