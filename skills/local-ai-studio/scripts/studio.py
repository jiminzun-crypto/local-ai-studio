"""Launch the project-local engine from a checkout or registered skill."""
from pathlib import Path
import os
import runpy
import sys

sys.dont_write_bytecode = True
skill = Path(__file__).resolve().parents[1]
marker = skill / ".studio-root"
override = os.environ.get("LOCAL_AI_STUDIO_ROOT")
root = Path(override or (marker.read_text(encoding="utf-8").strip()
                         if marker.is_file() else skill.parents[1])).expanduser().resolve()
entry = root / "Studio" / "main.py"
if not entry.is_file():
    raise SystemExit("找不到 Studio/main.py，请保留完整仓库，或设置 LOCAL_AI_STUDIO_ROOT 指向仓库根目录。")
if sys.argv[1:] == ["--root"]:
    print(root)
    raise SystemExit(0)
if os.name != "nt":
    raise SystemExit("当前版本需要 Windows 和 Python 3.12。")
sys.path.insert(0, str(entry.parent))
runpy.run_path(str(entry), run_name="__main__")
