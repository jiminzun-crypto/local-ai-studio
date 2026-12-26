"""离线修复 Qwen-Image 2.1 历史 PNG 中的 ComfyUI API 参考图连线。"""

import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image


def read_graph(source: Path) -> dict:
    with Image.open(source, formats=["PNG"]) as image:
        raw = image.info.get("prompt")
    if not isinstance(raw, str):
        raise ValueError("PNG 没有 ComfyUI 的 prompt 元数据。请用原始出图。")
    graph = json.loads(raw)
    if not isinstance(graph, dict) or not graph:
        raise ValueError("prompt 不是 ComfyUI API 节点图。")
    for key, node in graph.items():
        if not (isinstance(node, dict) and isinstance(node.get("class_type"), str)
                and isinstance(node.get("inputs"), dict)):
            raise ValueError(f"节点 {key} 的格式无效。")
    return graph


def check_link(graph: dict, key: str, name: str, link) -> None:
    if not (isinstance(link, list) and len(link) == 2 and isinstance(link[0], str)
            and type(link[1]) is int and link[1] >= 0):
        raise ValueError(f"节点 {key} 的 {name} 缺少有效连线。")
    source, slot = link
    if source not in graph or source == key:
        raise ValueError(f"节点 {key} 的 {name} 指向无效节点 {source}。")
    kind = graph[source]["class_type"]
    if kind in {"LoadImage", "ImageScale", "VAELoader"}:
        expected = "VAE" if name == "vae" else "IMAGE"
        if slot != 0 or (kind == "VAELoader") != (expected == "VAE"):
            raise ValueError(f"节点 {key} 的 {name} 需要 {expected}，请检查节点 {source} 的输出端口。")
    if kind == "LoadImage" and not graph[source]["inputs"].get("image"):
        raise ValueError(f"节点 {source} 未指定参考图文件。")


def repair(graph: dict) -> tuple[int, int, list[str]]:
    """改写内存中的图，保留参考图顺序、原有 VAE 选择和全部采样参数。"""
    fixed = total = 0
    warnings = []
    for key, node in graph.items():
        if node["class_type"] != "TextEncodeQwenImage21":
            continue
        inputs = node["inputs"]
        nested = inputs.pop("images", {})
        if not isinstance(nested, dict):
            raise ValueError(f"节点 {key} 的 images 格式无效。")
        for subkey, link in nested.items():
            name = f"images.{subkey}"
            if name in inputs and inputs[name] != link:
                raise ValueError(f"节点 {key} 的 {name} 同时存在两条不同连线，无法确定应保留哪条。")
            inputs[name] = link
            fixed += 1
        slots = []
        for name, link in inputs.items():
            if name.startswith("images."):
                match = re.fullmatch(r"images\.image_([1-9]|1[0-6])", name)
                if not match:
                    raise ValueError(f"节点 {key} 不支持参考图端口 {name}。")
                check_link(graph, key, name, link)
                slots.append(int(match[1]))
        if not slots:
            continue
        total += len(slots)
        if sorted(slots) != list(range(1, max(slots) + 1)):
            warnings.append(f"节点 {key} 的参考图编号不连续，请核对提示词中的图片顺序。")
        if inputs.get("vae") is None:
            warnings.append(f"节点 {key} 未接 VAE，仅使用视觉语义。若需保留构图，请手动连接 VAE。")
        else:
            check_link(graph, key, "vae", inputs["vae"])
        if len(slots) > 1:
            warnings.append(f"节点 {key} 将编码 {len(slots)} 张参考图，运行前请核对分辨率和显存预算。")
    if not total:
        raise ValueError("没有找到 TextEncodeQwenImage21 的参考图连线，无法推断图片顺序。")
    for node in graph.values():
        node.pop("is_changed", None)  # 旧缓存标记由 ComfyUI 在下一次执行时重算。
    return fixed, total, warnings


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="仅导出 API JSON，含原始提示词。不会提交任务或复制图片，运行前请确认原参考图仍在 ComfyUI/input。")
    parser.add_argument("source", type=Path, help="含 prompt 元数据的原始 PNG")
    parser.add_argument("output", type=Path, help="新建的 .json 文件路径，不能覆盖已有文件")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json":
        parser.error("输出文件须使用 .json 扩展名。")
    try:
        graph = read_graph(args.source)
        fixed, total, warnings = repair(graph)
        content = json.dumps(graph, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        with args.output.open("x", encoding="utf-8") as target:
            target.write(content)
    except FileExistsError:
        parser.error("输出路径已存在，请指定新文件名。")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        parser.error(str(exc))
    for message in warnings:
        print(f"提醒：{message}", file=sys.stderr)
    print(f"已导出 {args.output}，共 {total} 条参考图连线，修复了 {fixed} 条嵌套连线。")
    print("未提交任务。运行前请核对原参考图文件及工作流节点。")


if __name__ == "__main__":
    main()
