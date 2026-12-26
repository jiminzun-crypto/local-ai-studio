"""Local Qwen Image 2.1 Turbo workflows for ComfyUI. No global patches."""
import logging
import math
from types import MethodType

import torch
import nodes
import node_helpers
import comfy.model_management as mm
import comfy.utils

from . import fused

LOG = logging.getLogger("q21.local")
CATEGORY = "Qwen 2.1 · 本机"
UNET = "Qwen-Image-2.1-Turbo-AD-Q4_K.gguf"
TEXT = "Qwen-Image-2.1-Turbo-Uncensored-AD-Q4_K.gguf"


def _local_get_weight(layer, tensor, dtype):
    # Only intercept the unpatched packed weights on these particular instances.
    stock = type(layer).get_weight
    if (tensor is None or getattr(tensor, "patches", None)
            or getattr(getattr(tensor, "tensor_type", None), "name", "") not in ("Q4_K", "Q5_K")):
        return stock(layer, tensor, dtype)
    # Default GGUF Q4_K and Q5_K decode into FP16 before the output cast.
    target = torch.float16 if dtype == torch.float32 and layer.dequant_dtype is None else dtype
    result = fused.dequantize_tensor(tensor, target, layer.dequant_dtype,
                                     lambda t, d, _: stock(layer, t, d))
    return result if target == dtype else result.to(dtype)


def _enable(module):
    count = 0
    for layer in module.modules():
        qt = getattr(getattr(getattr(layer, "weight", None), "tensor_type", None), "name", None)
        if (qt in ("Q4_K", "Q5_K") and hasattr(type(layer), "get_weight")
                and hasattr(layer, "dequant_dtype") and "get_weight" not in vars(layer)):
            layer.get_weight = MethodType(_local_get_weight, layer)
            count += 1
    LOG.info("Q21 %s: %d packed layers selected", type(module).__name__, count)


class LocalModels:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"acceleration": (["CUDA", "stock"],),
                             "denoiser": ([UNET],), "encoder": ([TEXT],)}}
    RETURN_TYPES = ("MODEL", "CLIP")
    FUNCTION = "load"
    CATEGORY = CATEGORY

    def load(self, acceleration, denoiser, encoder):
        registry = nodes.NODE_CLASS_MAPPINGS
        clip, = registry["CLIPLoaderGGUF"]().load_clip(encoder, "qwen_image")
        model, = registry["UnetLoaderGGUF"]().load_unet(denoiser)
        if acceleration == "CUDA":
            _enable(clip.cond_stage_model)
            _enable(model.model)
        return model, clip


def _empty(width, height):
    return {"samples": torch.zeros((1, 64, height // 16, width // 16), device=mm.intermediate_device())}


SIZES = {
    "方形 · 1024 × 1024": (1024, 1024),
    "竖屏 9:16 · 576 × 1024": (576, 1024),
    "竖屏 9:16 · 864 × 1536": (864, 1536),
    "横屏 16:9 · 1024 × 576": (1024, 576),
    "横屏 16:9 · 1536 × 864": (1536, 864),
    "分镜 3:4 · 576 × 768": (576, 768),
    "分镜 3:4 · 960 × 1280": (960, 1280),
    "海报 · 1088 × 1440": (1088, 1440),
    "方形 · 640 × 640": (640, 640),
}
CUSTOM = "自定义 · 使用下方宽高"


class Canvas:
    @classmethod
    def INPUT_TYPES(cls):
        dims = ("INT", {"default": 1024, "min": 256, "max": 2048, "step": 32})
        return {"required": {"preset": (list(SIZES) + [CUSTOM],), "width": dims, "height": dims}}
    RETURN_TYPES = ("LATENT",)
    FUNCTION = "make"
    CATEGORY = CATEGORY

    def make(self, preset, width, height):
        w, h = SIZES.get(preset, (width, height))
        if w % 32 or h % 32 or w*h > 2048*1024:
            raise ValueError("自定义画幅请用 32 的倍数，总像素不超过 2,097,152。")
        return (_empty(w, h),)


def _fit(image, side, cap=False):
    h, w = image.shape[1:3]
    if max(w, h) > min(w, h)*5:
        raise ValueError("请先裁切过长的参考图，长宽比请在 1:5 到 5:1 之间。")
    scale = side / math.sqrt(w*h)
    if cap:
        scale = min(1.0, scale)
    tw, th = (max(32, round(v * scale / 32)*32) for v in (w, h))
    pixels = image[:1, :, :, :3]
    if (w, h) != (tw, th):
        pixels = comfy.utils.common_upscale(pixels.movedim(-1, 1), tw, th, "lanczos", "disabled").movedim(1, -1)
    return pixels.contiguous()


class References:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"vae": ("VAE",), "image_1": ("IMAGE",),
                             "main_side": ("INT", {"default": 768, "min": 384, "max": 1216, "step": 32,
                                                   "tooltip": "主图按此边长的平方分配像素，保留比例，宽高取整到 32。"}),
                             "aux_side": ("INT", {"default": 512, "min": 256, "max": 768, "step": 32,
                                                  "tooltip": "每张辅助图的面积上限。多图建议 384–512。"})},
                "optional": {f"image_{i}": ("IMAGE",) for i in range(2, 5)}}
    RETURN_TYPES = ("Q21_REFS", "LATENT", "IMAGE")
    RETURN_NAMES = ("refs", "latent", "source")
    FUNCTION = "prepare"
    CATEGORY = CATEGORY

    def prepare(self, vae, image_1, main_side, aux_side, **others):
        images = [_fit(image_1, main_side)]
        for i in range(2, 5):
            image = others.get(f"image_{i}")
            if image is not None:
                images.append(_fit(image, aux_side, cap=True))
        h, w = images[0].shape[1:3]
        LOG.info("Q21 reference sizes (W,H) %s", [(im.shape[2], im.shape[1]) for im in images])
        latents = [vae.encode(im) for im in images]
        return (images, latents), _empty(w, h), images[0]


class Prompt:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"clip": ("CLIP",),
                             "prompt": ("STRING", {"multiline": True, "dynamicPrompts": True}),
                             "offload_encoder": ("BOOLEAN", {"default": True,
                                 "tooltip": "编码后移出显存，保留文本结果。12 GB 显存建议开启。"})},
                "optional": {"refs": ("Q21_REFS",)}}
    RETURN_TYPES = ("CONDITIONING",)
    FUNCTION = "encode"
    CATEGORY = CATEGORY

    def encode(self, clip, prompt, offload_encoder, refs=None):
        images, latents = refs if refs is not None else ([], [])
        tokens = clip.tokenize(prompt, images=images, keep_vision=not latents, prevent_empty_text=True)
        positive = clip.encode_from_tokens_scheduled(tokens)
        if latents:
            if any(len(c[1].get("image_slots", [])) != len(latents) for c in positive):
                raise ValueError("参考图数量和模型识别的图像位置不一致。请检查连线和模型。")
            positive = node_helpers.conditioning_set_values(positive, {"reference_latents": latents}, append=True)
        if offload_encoder:
            mm.unload_model_and_clones(clip.patcher)
        LOG.info("Q21 encoded %d refs. GGUF status: %s", len(images), fused.stats())
        return (positive,)


class Turbo:
    """Call the installed Comfy samplers with the local Turbo schedule."""
    SIGMAS = "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",), "positive": ("CONDITIONING",),
                             "latent": ("LATENT",), "noise": ("NOISE",),
                             "kv_cache": (["default", "int8"], {"tooltip": "默认无损。多张大图显存吃紧时可选 int8，结果可能变化。"})}}
    RETURN_TYPES = ("LATENT",)
    FUNCTION = "sample"
    CATEGORY = CATEGORY
    DESCRIPTION = "使用本机 ComfyUI 原生节点，Euler，CFG 1，固定 Turbo 8 步。"

    def sample(self, model, positive, latent, noise, kv_cache):
        registry = nodes.NODE_CLASS_MAPPINGS
        m = registry["QwenImage21Cache"].execute(model, "auto", kv_cache)[0]
        guider = registry["BasicGuider"].execute(m, positive)[0]
        sampler = registry["KSamplerSelect"].execute("euler")[0]
        sigmas = registry["ManualSigmas"].execute(self.SIGMAS)[0]
        out = registry["SamplerCustomAdvanced"].execute(noise, guider, sampler, sigmas, latent)[0]
        LOG.info("Q21 Turbo finished. GGUF status: %s", fused.stats())
        return (out,)


class Preserve:
    """Optional final compositing. The diffusion pass still sees the entire image."""
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"edited": ("IMAGE",), "source": ("IMAGE",), "mask": ("MASK",),
                             "masked_only": ("BOOLEAN", {"default": False,
                                 "tooltip": "先在图 1 上打开蒙版编辑器。开启后只将蒙版内的生成结果合回原图。"}),
                             "feather": ("INT", {"default": 12, "min": 0, "max": 64})}}
    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "finish"
    CATEGORY = CATEGORY

    def finish(self, edited, source, mask, masked_only, feather):
        if not masked_only:
            return (edited,)
        if not torch.any(mask[0] > 0):
            raise ValueError("没有蒙版。请右键图 1 在蒙版编辑器中涂出需要修改的区域，或关闭仅替换蒙版内。")
        h, w = source.shape[1:3]
        if mask.shape[-2:] != (h,w):
            raise ValueError("请使用图 1 自带的蒙版，保持尺寸一致。")
        patch = comfy.utils.common_upscale(edited[:1].movedim(-1,1),w,h,"lanczos","disabled")
        patch = patch.movedim(1,-1).to(source)
        weight = mask[:1, None].to(source).clamp(0,1)
        if feather:
            # Only soften inwards. A zero-weight pixel never picks up generated detail.
            pool = torch.nn.functional.avg_pool2d
            k = 2*feather+1
            support = (weight > 0).to(weight)
            blurred = pool(support,(1,k),stride=1,padding=(0,feather),count_include_pad=False)
            blurred = pool(blurred,(k,1),stride=1,padding=(feather,0),count_include_pad=False)
            weight = weight * blurred.square()
        return (torch.lerp(source[:1],patch,weight.movedim(1,-1)),)


NODE_CLASS_MAPPINGS = {
    "Q21LocalModels": LocalModels, "Q21Canvas": Canvas,
    "Q21References": References, "Q21Prompt": Prompt, "Q21Turbo": Turbo,
    "Q21Preserve": Preserve,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "Q21LocalModels": "Qwen 2.1 · 本机模型", "Q21Canvas": "Qwen 2.1 · 画幅",
    "Q21References": "Qwen 2.1 · 参考图", "Q21Prompt": "Qwen 2.1 · 提示词",
    "Q21Turbo": "Qwen 2.1 · Turbo 8 步",
    "Q21Preserve": "Qwen 2.1 · 局部替换",
}
