# Adapted from `libra_tts.mlx_backend.MLXBackend.generate` and `libra_tts.api.LibraTTS.synthesize`
# of libra-tts at commit 2642632 (Apache-2.0, the package's LICENSE). The generate loop is copied
# for a batch of one prompt and cut into pieces; the preparation mirrors `synthesize`. Everything
# else is the engine's own objects and helpers. Re-derive this file if the pin moves.
"""Libra's speech for one text, handed out while it is still being generated.

`LibraTTS.synthesize` generates every frame of a text before any of it is decoded. Here
each utterance is generated a piece of frames at a time, and each piece is decoded with
the engine's own causal decoder and its carried state, so a piece can be played while the
next is made. With the silence rule off, the pieces joined are `synthesize`'s audio before
its `end_run_on`: the same codes, and the same samples up to the decoder's rounding, which
differs a little with how the frames are chunked (its own 12-frame chunks and one pass over
all frames differ as much). A text of several utterances matches `synthesize` with a batch
of one: here each utterance is generated alone, while `synthesize` batches them, which
gives other codes.

The work happens inside each `next()`: one piece per pull, nothing computed ahead, and
closing the generator stops the generation. Every pull must run on the one MLX thread.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator

import mlx.core as mx
import numpy as np
from libra_tts.api import end_run_on
from libra_tts.frontend import language_runs
from libra_tts.mlx_backend import _gumbel_argmax, _top_k
from libra_tts.prompt import build_prompt

# Piece sizes in frames (12.5 a second): 6, 6, 8, 10, then 12. Each piece is made while the
# one before it plays, at a time the answering model uses the same chip. Measured on 12
# spoken turns with a second piece of 8 frames after a first of 6, the second came a median
# of 0.098 s (at least 0.049 s) before the first had played out, which a browser's own delay
# eats. So the second piece is no larger than the first, and the growth after it is gentle.
FIRST_PIECES = (6, 6, 8, 10)
PIECE = 12

# `end_run_on`'s own thresholds, read from its defaults.
_RULE = inspect.signature(end_run_on).parameters
SILENCE_DB = _RULE[
    "silence_db"
].default  # a frame at or below this RMS (dBFS) is silent
SILENT_S = _RULE["silent_s"].default  # this much silence after speech ends an utterance
MIN_FRACTION = _RULE[
    "min_fraction"
].default  # ...but not before this share of its estimate
TAIL_S = _RULE["tail_s"].default  # the silence kept after the last voiced frame

GAP_S = 0.3  # between utterances, as `synthesize`'s default `gap`


def stream(
    tts,
    text: str,
    voice: str | None = None,
    lang: str = "auto",
    style: str | None = None,
    pace: str | None = None,
    seed: int = 0,
    tail_s: float | None = None,
) -> Iterator[np.ndarray]:
    """Speech for `text` as float32 pieces at `tts.sample_rate`, as `LibraTTS.synthesize`
    reads it (same utterances, prompts, seeds and sampling; the utterances joined by
    `GAP_S` of silence). A piece may be empty: its frames were silence held back by the
    silence rule (`_utterance`). With `tail_s`, at most that much of the near-silence
    after the last voiced frame of the last utterance is kept."""
    cfg, front = tts.cfg, tts.front
    voice = voice or cfg.default_voice
    runs = language_runs(text) if lang == "auto" else [(lang, text)]
    s = cfg.sampling
    instruction = cfg.style_text(style, pace)
    style_ids = tts.tok.encode_style(instruction) if instruction else None
    utts = [(lg, u) for lg, t in runs for u in front.utterances(t, lg)]
    prompts = [
        build_prompt(cfg, front.encode(u, lg), voice, lg, style_ids) for lg, u in utts
    ]
    est = [
        len(u) / cfg.language(lg)["chars_per_second"] * cfg.frame_rate for lg, u in utts
    ]
    caps = [min(cfg.max_frames, int(e * 2.5) + 75) for e in est]
    seeds = [(seed * 1000003 + 7919 * i) & 0x7FFFFFFF for i in range(len(utts))]
    pause = np.zeros(int(GAP_S * tts.sample_rate), np.float32)
    last = len(prompts) - 1
    for i, (prompt, e, cap, sd) in enumerate(zip(prompts, est, caps, seeds)):
        if i:
            yield pause
        yield from _utterance(tts, prompt, sd, cap, e, s, tail_s if i == last else None)


def _pieces() -> Iterator[int]:
    yield from FIRST_PIECES
    while True:
        yield PIECE


def _utterance(
    tts, prompt, seed: int, cap: int, estimated: float, s, tail_s: float | None = None
):
    """One utterance, a piece at a time: `MLXBackend.generate` for one prompt, its codes
    decoded every piece with the carried `CodecDecoder` state.

    The silence rule (`end_run_on`, applied as the sound streams): once speech has been
    heard, near-silent frames are held back until a voiced frame follows (then they go out
    before it) or the utterance ends. When the held run reaches `SILENT_S`, and at least
    `MIN_FRACTION` of the estimated frames are made, generation stops there and the first
    `TAIL_S` of the held silence goes out. With `tail_s`, the silence held at the end goes
    out only up to `tail_s` (and never more than `TAIL_S`)."""
    b = tts.backend
    dec = b.decoder
    T = b.talker
    L = len(prompt)
    cap = min(cap, b.cfg.max_frames)
    S = ((L + cap + 1 + 63) // 64) * 64
    dt = mx.bfloat16
    Kc = [mx.zeros((1, T.n_kv, S, T.hd), dtype=dt) for _ in T.layers]
    Vc = [mx.zeros((1, T.n_kv, S, T.hd), dtype=dt) for _ in T.layers]
    # prefill
    ti, ci = np.zeros((1, L), np.int32), np.zeros((1, L), np.int32)
    tm, cm, km = (np.zeros((1, L), bool) for _ in range(3))
    ti[0], tm[0], ci[0], cm[0], km[0] = (
        prompt.text_ids,
        prompt.text_mask,
        prompt.codec_ids,
        prompt.codec_mask,
        True,
    )
    x = b.text_embed(mx.array(ti)) * mx.array(tm)[..., None].astype(dt) + b.codec_emb(
        mx.array(ci)
    ) * mx.array(cm)[..., None].astype(dt)
    mask = mx.array(
        (np.tril(np.ones((L, L), bool))[None, None] & km[:, None, None, :])
        | np.eye(L, dtype=bool)
    )
    ks, vs = [None] * len(T.layers), [None] * len(T.layers)

    def kv_pre(i, k, v):
        ks[i], vs[i] = k, v
        return k, v

    for i in range(len(T.layers)):
        x = T.layer(i, x, 0, kv_pre, mask)
    h_last = mx.fast.rms_norm(x, T.norm, T.eps)[
        mx.arange(1), mx.array(np.array([L - 1]))
    ]
    for i in range(len(T.layers)):
        Kc[i][:, :, :L, :] = ks[i]
        Vc[i][:, :, :L, :] = vs[i]
    seen = mx.zeros((1, b.cfg.talker["vocab"]), dtype=mx.bool_)
    length, frame = L, 0
    seed_arr = mx.array(np.array([seed & 0xFFFFFFFF], np.uint32))
    predict, rp = b.predictor_fn(s.sub_temperature, s.sub_top_k), s.repetition_penalty

    def step():
        """The next frame's 16 codes, or None at the end of speech."""
        nonlocal h_last, seen
        fr = mx.array(np.array([frame], np.int32))
        lg = b.codec_head(h_last).astype(mx.float32)
        if rp != 1.0:
            lg = mx.where(seen, mx.where(lg < 0, lg * rp, lg / rp), lg)
        lg = mx.where(
            (fr < s.min_new_frames)[:, None] & b.eos_col[None, :], -mx.inf, lg
        )
        lg = _top_k(mx.where(b.suppress[None, :], -mx.inf, lg) / s.temperature, s.top_k)
        c0 = _gumbel_argmax(lg, seed_arr, fr, 0)
        is_eos = c0 == b.eos
        c0 = mx.where(is_eos, 0, c0)
        codes = predict(h_last, c0, seed_arr, fr)
        seen = mx.put_along_axis(
            seen, c0[:, None].astype(mx.int32), mx.array(True), axis=1
        )
        # talker step on the new frame
        wpos = np.array([length], np.int32)
        pos = mx.array(wpos)
        e = b.codec_emb(codes[:, 0])
        for g in range(b.cfg.num_groups - 1):
            e = e + b.pred_emb[g](codes[:, g + 1])
        x = (e + b.pad_embed)[:, None]
        S_used = int(min(S, ((int(wpos.max()) + 1 + 63) // 64) * 64))
        mask = (mx.arange(S_used)[None, :] <= pos[:, None])[:, None, None, :]
        idx = mx.broadcast_to(pos[:, None, None, None], (1, T.n_kv, 1, T.hd))

        def kv_step(i, k, v):
            Kc[i] = mx.put_along_axis(Kc[i], idx, k, axis=2)
            Vc[i] = mx.put_along_axis(Vc[i], idx, v, axis=2)
            return Kc[i][:, :, :S_used], Vc[i][:, :, :S_used]

        for i in range(len(T.layers)):
            x = T.layer(i, x, pos, kv_step, mask)
        h_last = mx.fast.rms_norm(x[:, 0], T.norm, T.eps)
        mx.eval(codes, is_eos, h_last, seen, Kc, Vc)
        if np.array(is_eos)[0]:
            return None
        return np.array(codes).astype(np.int16)[0]

    sr, frame_rate = tts.sample_rate, tts.cfg.frame_rate
    n = round(sr / frame_rate)  # samples a frame
    quiet = 10 ** (SILENCE_DB / 10)
    need = max(1, round(SILENT_S * frame_rate))
    tail = round(TAIL_S * sr)
    if tail_s is not None:
        tail = min(tail, round(tail_s * sr))
    state, decoded = dec.initial_state(), 0
    voiced, run, held = False, 0, []
    for size in _pieces():
        codes, ended = [], False
        while len(codes) < size:
            c = step()
            if c is None:
                ended = True
                break
            codes.append(c)
            frame += 1
            if frame >= cap:
                ended = True
                break
            length += 1
        out = []
        if codes:
            seg = np.clip(np.stack(codes).astype(np.int32), 0, None)
            y, state = dec._step(
                dec.params, state, mx.array(seg[None]), *dec.aux(decoded, len(seg))
            )
            mx.eval(y, state)
            audio = np.asarray(y[0])
            k = len(seg)
            loud = np.square(audio.reshape(k, n).astype(np.float64)).mean(1) > quiet
            for j, v in enumerate(loud):
                one = audio[j * n : (j + 1) * n]
                if v:
                    out += [*held, one]
                    held, voiced, run = [], True, 0
                elif voiced:
                    held.append(one)
                    run += 1
                    if run >= need and decoded + j + 1 >= MIN_FRACTION * estimated:
                        out.append(np.concatenate(held)[:tail])
                        held, ended = [], True
                        break
                else:
                    out.append(one)
            decoded += k
        if ended and held:
            silence = np.concatenate(held)  # after the last voiced frame
            out.append(silence if tail_s is None else silence[:tail])
        yield np.concatenate(out) if out else np.zeros(0, np.float32)
        if ended:
            return
