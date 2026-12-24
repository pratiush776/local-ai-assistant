"""Which kind of thing a message says, told by examples: how much nearer it is to those of
the kind than to other things people say in the same place, in the vectors of the small
embedding model. The examples of a kind, its lead and the prefix (`rag.embed`) were
measured together."""

import logging
import threading
from dataclasses import dataclass
from functools import cached_property

import numpy as np

from assistant import volatile
from assistant.knowledge import rag

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

# The most a message waits for the answer. It takes a few milliseconds, but for a small
# model that is still starting, or hangs.
WAIT_SECONDS = 1.0


@dataclass(frozen=True)
class Kind:
    what: str  # as the log names what is asked
    examples: tuple[str, ...]
    others: tuple[str, ...]
    lead: float  # a message is of the kind when it is nearer to it by more than this

    def has(self, said: str) -> bool:
        """Whether the message is of the kind. False also when that can not be told
        within `WAIT_SECONDS`, which is logged: the message goes on without it."""
        told = []

        def tell() -> None:
            try:
                told.append(self._lead(said) > self.lead)
            except Exception:
                log.exception("%s could not be told", self.what)

        asked = threading.Thread(target=tell, name="by-example", daemon=True)
        asked.start()
        asked.join(WAIT_SECONDS)
        if asked.is_alive():
            log.warning("%s was not told in time", self.what)
        return told == [True]

    def _lead(self, said: str) -> float:
        """How much nearer the message is to the examples than to the others: of each
        the mean of the two nearest."""
        [vector] = _vectors((said,))
        near, far = (np.sort(side @ vector)[-2:].mean() for side in self._sides)
        return float(near - far)

    @cached_property
    def _sides(self) -> tuple[np.ndarray, np.ndarray]:
        """The vectors of the examples and of the others, made once. A failure is not
        kept."""
        found = _vectors(self.examples + self.others)
        return found[: len(self.examples)], found[len(self.examples) :]


def _vectors(texts: tuple[str, ...]) -> np.ndarray:
    """One row a text, of unit length."""
    found = rag.embed(list(texts), "classification")
    return found / np.linalg.norm(found, axis=1, keepdims=True)
