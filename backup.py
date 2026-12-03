import sqlite3
import sys
from datetime import datetime
from pathlib import Path


def make_backup(source="crm.db", backup_dir="backups") -> Path:
    """Saves a consistent, dated copy of the SQLite database. Safe while the server is running."""
    src_path = Path(source)
    if not src_path.is_file():
        raise FileNotFoundError(f"Database not found: {src_path}")
    out_dir = Path(backup_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = out_dir / f"crm_backup_{stamp}.db"
    n = 1
    while target.exists():                       # two backups in the same second never overwrite
        target = out_dir / f"crm_backup_{stamp}_{n}.db"
        n += 1

    src = sqlite3.connect(src_path.resolve().as_uri() + "?mode=ro", uri=True)   # read-only
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        result = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if result != "ok":
        target.unlink(missing_ok=True)
        raise RuntimeError(f"Backup failed the integrity check: {result}")
    return target


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else "crm.db"
    folder = sys.argv[2] if len(sys.argv) > 2 else "backups"
    try:
        path = make_backup(source, folder)
    except Exception as e:
        print(f"Backup failed: {e}")
        sys.exit(1)
    print(f"Backup created: {path} ({path.stat().st_size} bytes)")
