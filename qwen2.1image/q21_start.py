"""Open a Q21 template on the dedicated local ComfyUI instance."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
import webbrowser

BASE = "http://127.0.0.1:8190"
PORTABLE = Path(__file__).resolve().parent / "ComfyUI_windows_portable"
if not PORTABLE.is_dir():
    PORTABLE = Path(r"D:\qwen2.1image\ComfyUI_windows_portable")
CHOICES = {"1": "Q21_Create", "2": "Q21_Edit", "3": "Q21_Reference"}


def get(path, host=BASE):
    with urlopen(host+path, timeout=4) as r:
        return json.load(r)


def listening():
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", 8190)) == 0


def ready():
    if not get("/object_info/Q21Turbo").get("Q21Turbo"):
        raise RuntimeError("8190 已被其他服务或旧实例占用。请先确认当前服务。")
    available = get("/api/workflow_templates").get("Q21_Local", [])
    if not all(key in available for key in CHOICES.values()):
        raise RuntimeError("未找到完整的 Q21 模板，请检查 Q21_Local/example_workflows。")
    return get("/system_stats")


def start():
    if listening():
        return ready()
    print("正在加载本机 Qwen Image 2.1 …", flush=True)
    logs = PORTABLE/"logs"
    logs.mkdir(exist_ok=True)
    logfile = logs/("Q21_"+time.strftime("%Y%m%d_%H%M%S")+".log")
    with logfile.open("ab") as log:
        proc = subprocess.Popen(
            [str(PORTABLE/"python_embeded/python.exe"), "-s", "ComfyUI/main.py",
             "--windows-standalone-build", "--listen", "127.0.0.1", "--port", "8190",
             "--disable-auto-launch", "--cache-classic", "--disable-comfy-compiler"],
            cwd=PORTABLE, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(150):
        if proc.poll() is not None:
            break
        if listening():
            try:
                return ready()
            except (TimeoutError,URLError):
                pass
        time.sleep(1)
    raise RuntimeError(f"启动未完成。请查看日志 {logfile}")


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("option",nargs="?",choices=["1","2","3","4","5"])
    arg.add_argument("--check",action="store_true")
    arg.add_argument("--graph",action="store_true")
    args=arg.parse_args()
    choice=args.option
    if not choice and not args.check:
        print("\n   Qwen Image 2.1    ·    5070 Ti  /  12 GB\n")
        print("   1    文生图        横屏、竖屏、海报和自定义画幅")
        print("   2    单图编辑      保留主图构图")
        print("   3    多图合成      主图和物件参考，可扩展到四图")
        print("   4    打开成图文件夹")
        print("   5    释放 Qwen 模型缓存，给 H3 腾出显存\n")
        choice=input("请输入序号，按回车默认文生图   ").strip() or "1"
    if choice == "4":
        folder=PORTABLE/"ComfyUI/output/Q21"
        folder.mkdir(exist_ok=True)
        os.startfile(str(folder))
        return
    if choice == "5":
        if not listening():
            return
        ready()
        if get("/prompt")["exec_info"]["queue_remaining"]:
            raise RuntimeError("Qwen 正在执行任务，完成后再释放。")
        req=Request(BASE+"/free",data=b'{"unload_models":true,"free_memory":true}',
                    headers={"Content-Type":"application/json"})
        with urlopen(req,timeout=5) as r:
            print("已请求释放 Qwen 模型缓存。")
        return
    if not args.check and choice not in CHOICES:
        raise ValueError("请输入 1 至 5 之间的序号。")
    info=start()
    if args.check:
        print(info["system"]["argv"])
        print(info["devices"][0]["name"])
        return
    try:
        if get("/prompt","http://127.0.0.1:8189")["exec_info"]["queue_remaining"]:
            print("H3 正在使用同一块显卡，建议等它完成后再运行。")
    except (OSError,ValueError,KeyError,TypeError):
        pass
    url=BASE+"/?template="+CHOICES[choice]+"&source=Q21_Local"
    if not args.graph:
        url+="&mode=linear"
    print(url)
    if not webbrowser.open_new_tab(url):
        raise RuntimeError("请在浏览器中打开上方本机地址。")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
