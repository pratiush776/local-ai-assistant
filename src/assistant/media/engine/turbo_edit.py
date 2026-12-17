"""Qwen Image 2.1 editing with the Omni 8-step adapter, run by MFLUX's Python.

The edit CLI does not accept plain_shift.PlainShift. Its linear scheduler
produces the same sigmas with the last-step rescaling disabled. Only change
a copy of the cached model config. Keep the Q4 model and the adapter separate.
"""

from copy import copy
from pathlib import Path


def _load():
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.common.lora.layer.linear_lora_layer import LoRALinear
    from mflux.models.qwen21.cli.qwen21_edit_generate import (
        CallbackManager,
        QwenImage21Edit,
        QwenImage21LatentCreator,
        build_parser,
    )

    args = build_parser().parse_args()
    config = copy(ModelConfig.qwen_image_21())
    config.sigma_shift_terminal = None
    model = QwenImage21Edit(
        model_path=args.model_path,
        model_config=config,
        lora_paths=args.lora_paths,
        lora_scales=args.lora_scales,
        bake_lora=False,
    )
    # MFLUX can warn about unmatched keys and still return a partial adapter.
    layers = sum(isinstance(m, LoRALinear) for m in model.transformer.modules())
    if layers != 224:
        raise ValueError("The complete 8-step adapter could not be loaded.")
    CallbackManager.register_callbacks(args, model, QwenImage21LatentCreator)
    return model, args


def main() -> None:
    try:
        model, args = _load()
    except (
        ImportError,
        AttributeError,
        TypeError,
        ValueError,
        FileNotFoundError,
        SystemExit,
    ):
        # A dedicated status lets the worker start a clean, native process.
        # Neither memory exhaustion nor a failed render triggers a second run.
        raise SystemExit(78) from None
    result = model.generate_image(
        seed=args.seed[0],
        prompt=Path(args.prompt_file).read_text(encoding="utf-8").strip(),
        width=args.width,
        height=args.height,
        num_inference_steps=args.steps,
        guidance=1.0,
        image_paths=args.image_paths,
        output_resolution=args.output_resolution,
        mask_image=args.mask_image,
        use_kv_cache=True,
        scheduler="linear",
    )
    result.save(Path(args.output))


if __name__ == "__main__":
    main()
