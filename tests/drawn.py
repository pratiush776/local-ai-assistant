"""Pictures drawn for the tests: real ones, since an upload has to open as a picture."""

import base64
import io

from PIL import Image

from assistant.conversations import attachments


def picture(kind="PNG", size=(64, 32), colour="red", mode="RGB", **saved) -> bytes:
    """A picture of one colour, as the file `kind` ("PNG", "JPEG", "WEBP")."""
    file = io.BytesIO()
    Image.new(mode, size, colour).save(file, kind, **saved)
    return file.getvalue()


def as_sent(data: bytes) -> str:
    """The picture `data` as the model is sent it."""
    return base64.b64encode(attachments.for_the_model(data)).decode()
