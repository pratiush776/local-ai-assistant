"""Exercise the real adapter launcher, worker and fallback with tiny local doubles."""

import hashlib
import io
import sys
from dataclasses import replace

import pytest
import test_edit_jobs as edits
from PIL import Image

from assistant.media import editing, jobs

native = edits.native

# Stand in for the engine's Python. Supply just the MFLUX API the launcher
# needs, checking that the cached model config and the base weights stay put.
ENGINE = r"""
import argparse, os, runpy, sys
from pathlib import Path
from types import SimpleNamespace as NS
from PIL import Image

assert sys.argv[1] == "-IBu"
sys.argv = sys.argv[2:]
assert os.environ["HF_HUB_OFFLINE"] == "1"
assert "Make the jacket navy blue." not in sys.argv

def build_parser():
    p = argparse.ArgumentParser()
    p.add_argument("--model", dest="model_path")
    p.add_argument("--base-model", choices=["qwen-image-2.1"], required=True)
    p.add_argument("--steps", type=int, choices=[8], required=True)
    p.add_argument("--seed", nargs=1, type=int)
    p.add_argument("--low-ram", action="store_true", required=True)
    p.add_argument("--no-bake-lora", action="store_true", required=True)
    p.add_argument("--lora", nargs=2, required=True)
    p.add_argument("--prompt-file", type=Path)
    p.add_argument("--image-paths", nargs="+")
    p.add_argument("--mask-image", type=Path)
    for name in ("width","height","output-resolution"):
        p.add_argument("--"+name,type=int)
    p.add_argument("--output")
    args = p.parse_args()
    args.lora_paths = [args.lora[0]]
    args.lora_scales = [float(args.lora[1])]
    return NS(parse_args=lambda:args)

base = NS(sigma_shift_terminal=0.02)
class Layer: pass
class Edit:
    def __init__(self, model_path, model_config, lora_paths, lora_scales, bake_lora):
        assert Path(model_path).name == "qwen-image-2.1-edit-q4"
        assert model_config.sigma_shift_terminal is None
        assert base.sigma_shift_terminal == 0.02
        assert Path(lora_paths[0]).read_bytes() == b"adapter"
        assert not bake_lora and lora_scales == [1.0]
        n = 223 if os.environ.get("PARTIAL_LORA") else 224
        self.transformer = NS(modules=lambda:[Layer() for _ in range(n)])

    def generate_image(self, *, seed, prompt, width, height, num_inference_steps,
                       guidance, image_paths, output_resolution, mask_image,
                       use_kv_cache, scheduler):
        assert prompt == "Make the jacket navy blue."
        assert num_inference_steps == 8 and guidance == 1.0 and use_kv_cache
        assert scheduler == "linear" and type(seed) is int
        assert self.callbacks and len(image_paths) == 2 and output_resolution == 512
        assert Image.open(mask_image).size == (width, height)
        if os.environ.get("RENDER_FAIL"):
            raise ValueError("a render failure must not start a 40 step retry")
        return Image.new("RGB", (width,height), "blue")

sys.modules["mflux.models.common.config.model_config"] = NS(
    ModelConfig=NS(qwen_image_21=lambda:base))
sys.modules["mflux.models.common.lora.layer.linear_lora_layer"] = NS(
    LoRALinear=Layer)
sys.modules["mflux.models.qwen21.cli.qwen21_edit_generate"] = NS(
    CallbackManager=NS(register_callbacks=lambda a,m,c:setattr(m,"callbacks",True)),
    QwenImage21Edit=Edit, QwenImage21LatentCreator=object, build_parser=build_parser)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@pytest.fixture
def omni(native, monkeypatch):
    python = native.command.with_name("python")
    python.write_text(f"#!{sys.executable}\n" + ENGINE)
    python.chmod(0o700)
    native.model.mkdir()
    folder = editing.settings(native).model / "transformer"
    files = (
        native.model / native.qualities["normal"].addon,
        folder / "0.safetensors",
        folder / "1.safetensors",
    )
    manifest = []
    for path, payload in zip(files, (b"adapter", b"transformer0", b"transformer1")):
        path.write_bytes(payload)
        manifest.append((len(payload), hashlib.sha256(payload).hexdigest()))
    monkeypatch.setattr(editing, "_OMNI", manifest)
    return native


def test_omni_requires_the_right_schedule_weights_and_adapter(omni):
    config = editing.settings(omni, verify=True)
    assert config.steps == 8 and config.turbo_lora is not None
    explicit = editing.native(config)
    assert editing.settings(replace(omni, edit=explicit)) == explicit
    assert editing.settings(replace(omni, schedule="linear")) == explicit
    assert editing.settings(replace(omni, base_model="another")) == explicit
    shard = config.model / "transformer/1.safetensors"
    shard.write_bytes(b"transformer2")
    assert editing.settings(omni, verify=True) == explicit
    shard.write_bytes(b"transformer1")
    config.turbo_lora.unlink()
    assert editing.settings(omni) == explicit


@pytest.mark.parametrize("case", ["normal", "missing", "corrupt", "partial", "failed"])
def test_adapter_and_native_fallback_use_one_job(tmp_path, omni, monkeypatch, case):
    db = tmp_path / "app.db"
    worker = jobs.Worker(omni, db_path=db)
    ids = [
        edits._save(db, edits._image(rotate=True)),
        edits._save(db, edits._image("blue")),
    ]
    job, _ = worker.add_edit(edits.THREAD, "turn", edits.CHANGE, ids, region=edits.AREA)
    assert job.steps == 8
    adapter = editing.settings(omni, verify=True).turbo_lora
    if case == "missing":
        adapter.unlink()
    elif case == "corrupt":
        adapter.write_bytes(b"damaged")
    elif case == "partial":
        monkeypatch.setenv("PARTIAL_LORA", "1")
    elif case == "failed":
        monkeypatch.setenv("RENDER_FAIL", "1")
    with edits._running(worker):
        result = edits._ended(worker, job)
    assert result.seed == job.seed and result.source_ids == tuple(ids)
    assert jobs.of_thread(edits.THREAD, db_path=db) == [result]
    if case == "failed":
        assert result.state == "failed" and result.steps == 8
        assert result.error == jobs.EDIT_FAILED
        return
    assert result.state == "done", result.error
    assert result.steps == (8 if case == "normal" else 40)
    image = Image.open(io.BytesIO(edits._read(db, result.attachment_id)))
    assert image.getpixel((0, 0))[:3] == (255, 0, 0)
    assert image.getpixel((40, 20))[:3] == (
        (0, 0, 255) if case == "normal" else (0, 255, 0)
    )
