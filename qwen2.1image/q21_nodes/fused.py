"""Optional Qwen 2.1 GGUF fast path. No global changes and no SDK required.

The reference is ComfyUI-GGUF/dequant.py (City96, Apache-2.0). Each
intermediate operation there produces a fresh fp16 tensor. Keep those
rounding boundaries even when the caller ultimately wants bfloat16.
"""

import ctypes
import logging
import math
from functools import lru_cache
from pathlib import Path

import torch

_LOGGER = logging.getLogger(__name__)
_NAME = "q21_dequant_k"
_BLOCK_BYTES = {"Q4_K": 144, "Q5_K": 176}
_calls = {"Q4_K": 0, "Q5_K": 0}
_failure = None
_backend = None


def stats():
    return {"backend": _backend, "calls": dict(_calls), "failure": _failure}


# Header-free CUDA, usable with the NVRTC DLL in the portable PyTorch build.
# One warp decodes all 8 groups of 32 weights in a Q4_K or Q5_K block.
_SOURCE = r"""
typedef unsigned short hbits;
__device__ __forceinline__ hbits half_uint(unsigned x) {
    hbits h;
    asm("cvt.rn.f16.u32 %0, %1;" : "=h"(h) : "r"(x));
    return h;
}
__device__ __forceinline__ hbits mul(hbits x, hbits y) {
    hbits h;
    asm("mul.rn.f16 %0, %1, %2;" : "=h"(h) : "h"(x), "h"(y));
    return h;
}
__device__ __forceinline__ hbits sub(hbits x, hbits y) {
    hbits h;
    asm("sub.rn.f16 %0, %1, %2;" : "=h"(h) : "h"(x), "h"(y));
    return h;
}
__device__ __forceinline__ hbits bf16(hbits x) {
    float f;
    hbits h;
    asm("cvt.f32.f16 %0, %1;" : "=f"(f) : "h"(x));
    asm("cvt.rn.bf16.f32 %0, %1;" : "=h"(h) : "f"(f));
    return h;
}
extern "C" __global__ void q21_dequant_k(
    const unsigned char* __restrict__ src, hbits* __restrict__ out,
    int count, int stride, int as_bfloat
) {
    const int b = (blockIdx.x * blockDim.x + threadIdx.x) >> 5;
    if (b >= count) return;
    const int lane = threadIdx.x & 31;
    const unsigned char *p = src + b * stride;
    const hbits d = p[0] | (p[1] << 8), dm = p[2] | (p[3] << 8);
    const unsigned hi = stride == 176 ? p[16 + lane] : 0;
    const unsigned char *lo = p + stride - 128 + lane;
    #pragma unroll
    for (int g = 0; g < 8; ++g) {
        const int k = g & 3;
        const unsigned a = p[4 + k], m = p[8 + k], s = p[12 + k];
        const unsigned scale = g < 4 ? a & 63 : ((a >> 2) & 48) | (s & 15);
        const unsigned bias  = g < 4 ? m & 63 : ((m >> 2) & 48) | (s >> 4);
        const unsigned bits = (lo[(g >> 1) * 32] >> ((g & 1) * 4)) & 15;
        const unsigned q = bits | (((hi >> g) & 1) << 4);
        const hbits x = mul(mul(d, half_uint(scale)), half_uint(q));
        const hbits result = sub(x, mul(dm, half_uint(bias)));
        out[b * 256 + g * 32 + lane] = as_bfloat ? bf16(result) : result;
    }
}
"""


def _portable_compile(capability):
    """PyTorch's helper looks for CUDA_HOME even for header-free CUDA."""
    from torch.cuda._utils import _cuda_load_module

    major = torch.version.cuda.split(".")[0]
    directory = Path(torch.__file__).parent / "lib"
    # The embedded Python may not have torch/lib on the DLL search path.
    builtins_dll = ctypes.CDLL(str(directory / f"nvrtc-builtins64_{major}0.dll"))
    rtc = ctypes.CDLL(str(directory / f"nvrtc64_{major}0_0.dll"))
    rtc.nvrtcGetErrorString.restype = ctypes.c_char_p

    def check(code):
        if code:
            raise RuntimeError(rtc.nvrtcGetErrorString(code).decode())

    program = ctypes.c_void_p()
    check(rtc.nvrtcCreateProgram(ctypes.byref(program), _SOURCE.encode(),
                                 b"q21.cu", 0, None, None))
    try:
        options = (ctypes.c_char_p * 1)(f"--gpu-architecture=sm_{capability}".encode())
        status = rtc.nvrtcCompileProgram(program, 1, options)
        size = ctypes.c_size_t()
        if status:
            check(rtc.nvrtcGetProgramLogSize(program, ctypes.byref(size)))
            log = ctypes.create_string_buffer(size.value)
            check(rtc.nvrtcGetProgramLog(program, log))
            raise RuntimeError(log.value.decode(errors="replace"))
        check(rtc.nvrtcGetCUBINSize(program, ctypes.byref(size)))
        cubin = ctypes.create_string_buffer(size.value)
        check(rtc.nvrtcGetCUBIN(program, cubin))
        return _cuda_load_module(cubin.raw, [_NAME])[_NAME]
    finally:
        rtc.nvrtcDestroyProgram(ctypes.byref(program))


@lru_cache(maxsize=1)
def _kernel(device):
    global _backend
    major, minor = torch.cuda.get_device_capability(device)
    if major < 8:
        raise RuntimeError("requires native BF16")
    try:
        kernel = torch.cuda._compile_kernel(_SOURCE, _NAME)
        _backend = "torch.cuda._compile_kernel"
    except Exception as exc:
        _LOGGER.debug("Q21 trying bundled NVRTC after %r", exc)
        kernel = _portable_compile(f"{major}{minor}")
        _backend = "torch NVRTC"
    _LOGGER.info("Q21 fused GGUF enabled via %s on %s", _backend, device)
    return kernel


def dequantize_tensor(tensor, dtype, dequant_dtype, original):
    """Use only for the stock, contiguous default Q4_K/Q5_K inference path."""
    global _failure
    qtype = getattr(getattr(tensor, "tensor_type", None), "name", None)
    stride = _BLOCK_BYTES.get(qtype)
    if (_failure is None and stride and dequant_dtype is None
            and dtype in (torch.float16, torch.bfloat16)
            and tensor.is_cuda and tensor.dtype == torch.uint8
            and tensor.is_contiguous() and not torch.compiler.is_compiling()):
        try:
            shape = tensor.tensor_shape
            count, tail = divmod(tensor.numel(), stride)
            if (0 < count < 2**23 and tail == 0 and math.prod(shape) == count * 256
                    and torch.cuda.current_device() == tensor.device.index
                    and not torch.cuda.is_current_stream_capturing()):
                kernel = _kernel(tensor.device)
                output = torch.empty(shape, dtype=dtype, device=tensor.device)
                kernel(grid=((count + 7) // 8, 1, 1), block=(256, 1, 1),
                       args=[tensor, output, count, stride, int(dtype == torch.bfloat16)])
                _calls[qtype] += 1
                return output
        except Exception as exc:
            _failure = repr(exc)
            _LOGGER.warning("Q21 fused GGUF disabled, using stock dequantization: %s", _failure)
    return original(tensor, dtype, dequant_dtype)
