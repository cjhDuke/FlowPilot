"""Link the main checkout's .venv and node_modules into its existing worktrees."""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import worktree_env


def main() -> int:
    repo = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
    linked = worktree_env.link_worktrees(repo)
    if not linked:
        print("所有工作树都已具备共享测试环境。")
        return 0
    for path, names in linked.items():
        print(f"{path}: 已共享 {', '.join(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
