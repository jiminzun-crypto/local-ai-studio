"""Register a copy of the skill without changing any inference environment."""
import argparse
from pathlib import Path
import shutil

root = Path(__file__).resolve().parent
src = root / "skills" / "local-ai-studio"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--skills-dir", type=Path, default=Path.home() / ".codex" / "skills")
args = parser.parse_args()
dst = args.skills_dir.expanduser().resolve() / src.name
if dst.exists() or dst.is_symlink():
    raise SystemExit(f"已有同名技能，未修改任何文件。请先检查并备份 {dst}")
if dst.is_relative_to(src):
    raise SystemExit("安装目标不能位于源技能目录内。")
if not (root / "Studio" / "main.py").is_file():
    raise SystemExit("请先下载完整仓库，保留 Studio 目录。")
shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".studio-root"))
(dst / ".studio-root").write_text(str(root), encoding="utf-8")
print(f"已安装技能到 {dst}\n请保留技术仓库 {root}。未下载模型或启动服务。")
