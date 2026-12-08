"""A step schedule for the picture engine (mflux), named on its command line as
``--scheduler plain_shift.PlainShift`` with this folder on the engine's PYTHONPATH.

It is the model's own schedule (evenly spaced noise levels, moved by the picture's size)
without the stretch of the last level toward zero. The publisher's few-step add-ons for
the Qwen-Image 2.1 fine-tune were trained on exactly this ("the pipeline default, with
shift_terminal=None"); the engine's built-in schedule for the model always stretches.
"""

import mlx.core as mx
from mflux.models.common.schedulers.linear_scheduler import LinearScheduler


class PlainShift(LinearScheduler):
    def _get_sigmas(self) -> mx.array:
        steps = self.config.num_inference_steps
        raw = mx.linspace(1.0, 1.0 / steps, steps).astype(mx.float32)
        return LinearScheduler.shift_sigmas(raw, self.config, use_terminal=False)
