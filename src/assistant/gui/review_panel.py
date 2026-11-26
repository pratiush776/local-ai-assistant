"""Document-review controls (KC step 3): the human gate for a held conflict.

A near-duplicate upload is held out of the retrievable store (status pending_review).
This panel shows each held doc beside the existing one it resembles — titles + the
overlap profile as evidence — and offers the three terminal choices: Keep both (they're
distinct), Replace (it's an update), or Cancel (discard).
"""

from html import escape

import gradio as gr

from ..ingest import conflicts, documents, resolution


def _name(doc_id: str) -> str:
    doc = documents.get(doc_id)
    return doc.display_name if doc else doc_id[:8]


def _choices() -> list[tuple[str, int]]:
    return [
        (f"{_name(c.pending_doc_id)}  ↔  {_name(c.matched_doc_id)}", c.id)
        for c in conflicts.list_open()
    ]


def _date(doc) -> str:
    return doc.content_date if doc and doc.content_date else "—"


def _recency(pend, matched) -> str:
    """A one-glance newer/older cue — the strongest 'this is an update' evidence. ISO
    dates compare as plain strings; only shown when both documents carry a date."""
    pd = pend.content_date if pend else ""
    md = matched.content_date if matched else ""
    if not pd or not md or pd == md:
        return ""
    if pd > md:
        return " — the new upload is <b>more recent</b>"
    return " — the new upload is <b>older</b>"


def _detail(conflict_id: int | None) -> gr.update:
    if not conflict_id:
        return gr.update(value="", visible=False)
    c = conflicts.get(conflict_id)
    if c is None:
        return gr.update(value="", visible=False)
    pend, matched = documents.get(c.pending_doc_id), documents.get(c.matched_doc_id)
    title_sim = f"{c.title_sim:.2f}" if c.title_sim is not None else "—"
    html = (
        "<div style='font-size:0.9em'>"
        f"<p><b>New upload:</b> {escape(_name(c.pending_doc_id))}<br>"
        f"<i>{escape(pend.title if pend else '')}</i></p>"
        f"<p><b>Resembles:</b> {escape(_name(c.matched_doc_id))}<br>"
        f"<i>{escape(matched.title if matched else '')}</i></p>"
        f"<p>Overlap — identical: <b>{c.exact}</b> · near-duplicate: <b>{c.near}</b> · "
        f"new: <b>{c.novel}</b> · doc similarity: <b>{c.centroid_sim:.2f}</b> · "
        f"title match: <b>{title_sim}</b></p>"
        f"<p>Dated — new: <b>{escape(_date(pend))}</b> · "
        f"existing: <b>{escape(_date(matched))}</b>{_recency(pend, matched)}</p>"
        "<p style='color:#a60'>Held out of search until you decide.</p>"
        "</div>"
    )
    return gr.update(value=html, visible=True)


def _status(message: str) -> gr.update:
    return gr.update(value=f"<p>{escape(message)}</p>", visible=bool(message))


def load_review(selected_id: int | None = None, message: str = ""):
    choices = _choices()
    keep = selected_id if any(v == selected_id for _, v in choices) else None
    return (
        gr.update(choices=choices, value=keep),
        _detail(keep),
        gr.update(visible=keep is not None),
        _status(message),
    )


def keep_both(selected_id: int | None):
    if not selected_id:
        return load_review(None, "Select a document pair first.")
    ok = resolution.keep_both(selected_id)
    return load_review(
        None, "Kept both — the new document was added." if ok else "Already resolved."
    )


def replace(selected_id: int | None):
    if not selected_id:
        return load_review(None, "Select a document pair first.")
    ok = resolution.replace(selected_id)
    return load_review(
        None,
        "Replaced — the existing document was updated." if ok else "Already resolved.",
    )


def cancel(selected_id: int | None):
    if not selected_id:
        return load_review(None, "Select a document pair first.")
    ok = resolution.cancel(selected_id)
    return load_review(
        None, "Cancelled — the upload was discarded." if ok else "Already resolved."
    )
