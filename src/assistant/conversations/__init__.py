"""Conversation persistence (Step 1 of the write-side architecture).

The durable home for chat threads and their messages — what we lacked entirely
(the chat view held its history only in process memory, lost on restart). This is
the *source* the background distiller will later harvest from, and the lifecycle
that bounds context growth.

A thread has two lives:
  - **active**: raw messages accumulate as the user chats.
  - **compacted**: after the short idle TTL, a retirement sweep writes a durable
    whole-thread resume summary (so returning loads light context, not every turn)
    and the thread is retired. Re-opening it reactivates the thread.

What Step 1 deliberately does NOT do (owned by Step 3 — the distiller):
  - extracting the thread's meaning into memory (`extracted_at` is the forward-prep
    marker it will set), and
  - the destructive long-TTL deletion of raw messages — which must never run before
    a thread's meaning has been harvested, so it lands with Step 3, gated on
    `extracted_at`.
"""

from . import harvest, retirement, store

__all__ = ["harvest", "retirement", "store"]
