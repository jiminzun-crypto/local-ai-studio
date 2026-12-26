"""Serialize local H3 and Qwen submissions without changing either ComfyUI service."""
import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import json
import msvcrt
from pathlib import Path
import sys
import time


H3, QWEN = 8189, 8190
NODES = {H3: 'MiniMaxH3ImageToVideo', QWEN: 'Q21Turbo'}
LOCK_FILE = Path(__file__).resolve().with_name('gpu-submit.lock')


class QueueError(RuntimeError):
    """The request has not been sent."""


class SubmissionUnknown(RuntimeError):
    """Do not submit again until the previous request has been accounted for."""


def _request(port, path, body=None):
    # Direct loopback only. No proxy, redirects, or automatic POST retries.
    conn = HTTPConnection('127.0.0.1', port, timeout=4 if body is None else 35)
    try:
        conn.request('GET' if body is None else 'POST', '/' + path, body,
                     {'Content-Type': 'application/json'} if body is not None else {})
        response = conn.getresponse()
        if response.status != 200:
            detail = response.read(500).decode('utf-8', 'replace')
            raise HTTPException(f'HTTP {response.status} {detail}')
        return json.load(response)
    finally:
        conn.close()


def inspect_service(port):
    """Only a refused initial connection means offline. Ambiguous states block submission."""
    node = NODES[port]
    try:
        try:
            stats = _request(port, 'system_stats')
        except ConnectionRefusedError:
            return {'online': False}
        system = stats['system']
        args = system['argv']
        if args[args.index('--port') + 1] != str(port):
            raise ValueError('端口配置不符')
        if port == H3 and Path(args[args.index('--output-directory') + 1]).resolve() != Path(r'D:\Mini Max H3\output').resolve():
            raise ValueError('H3 输出目录不符')
        if not _request(port, 'object_info/' + node).get(node):
            raise ValueError('缺少专用节点 ' + node)
        gpu = next((d for d in stats['devices'] if d['type'] == 'cuda'), None)
        if gpu is None:
            raise ValueError('未检测到 CUDA 设备')
        queue = _request(port, 'queue')
        running, pending = queue['queue_running'], queue['queue_pending']
        if not isinstance(running, list) or not isinstance(pending, list):
            raise ValueError('队列格式错误')
        return dict(online=True, torch=system['pytorch_version'], comfy=system['comfyui_version'],
                    free_gib=round(gpu['vram_free'] / 2**30, 1), running=len(running), pending=len(pending))
    except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise QueueError(f'{port} 状态无法确认，未提交。{exc}') from exc


def snapshot():
    return {port: inspect_service(port) for port in NODES}


def busy_ports(states):
    return [port for port, s in states.items() if s['online'] and (s['running'] or s['pending'])]


def wait_idle(target, timeout=0):
    deadline = time.monotonic() + timeout
    while True:
        states = snapshot()
        if not states[target]['online']:
            raise QueueError(f'{target} 未启动，未提交')
        busy = busy_ports(states)
        if not busy:
            return states
        remaining = deadline - time.monotonic()
        ports = '、'.join(map(str, busy))
        if remaining <= 0:
            raise QueueError(f'{ports} 有运行或排队任务，未提交')
        print(f'{ports} 正忙，等待共享显卡空闲…', file=sys.stderr, flush=True)
        time.sleep(min(5, remaining))


@contextmanager
def submission_slot(target):
    # Windows byte-range locks work across V1, V2 and the Qwen CLI. They are
    # released by the OS even when a client exits unexpectedly.
    try:
        handle = LOCK_FILE.open('a+b')
    except OSError as exc:
        raise QueueError(f'无法访问提交锁，未提交。{exc}') from exc
    with handle as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise QueueError('另一入口正在提交，未插队') from exc
        try:
            yield wait_idle(target)
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def submit(target, payload, *, verify=None):
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
    with submission_slot(target):
        if verify is not None:
            verify()
        try:
            result = _request(target, 'prompt', data)
            if not isinstance(result, dict) or not result.get('prompt_id'):
                raise ValueError('没有收到 prompt_id')
            return result
        except (OSError, HTTPException, ValueError) as exc:
            raise SubmissionUnknown(f'{target} 提交状态待确认，请查队列和历史，勿重复提交。{exc}') from exc


def submit_qwen(path):
    import qwen_plan
    graph, report = qwen_plan.prepare(path, materialize=True)
    wait_idle(QWEN, timeout=900)
    result = submit(QWEN, {'prompt': graph}, verify=lambda: qwen_plan.verify_inputs(report))
    return dict(result, preflight=report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='检查双队列或提交本机 Qwen 图片任务')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('qwen-plan').add_argument('graph', type=Path)
    commands.add_parser('qwen').add_argument('graph', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'qwen-plan':
            import qwen_plan
            _, result = qwen_plan.prepare(args.graph)
        elif args.command == 'status':
            result = snapshot()
        else:
            result = submit_qwen(args.graph)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, str(error) + '\n')
