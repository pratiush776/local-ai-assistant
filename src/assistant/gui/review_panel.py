"""Document-review controls (KC step 3): the human gate for a held conflict.

A near-duplicate upload is held out of the retrievable store (status pending_review).
This panel shows each held doc beside the existing one(s) it resembles — titles, dates,
and the overlap profile as evidence — and offers the three terminal choices, which act
on the whole group a held doc matched: Keep both (they're distinct), Replace (it's the
current version; supersede the ones it matched), or Cancel (discard).
"""

from html import escape

import gradio as gr

from ..ingest import conflicts, documents, resolution


def _name(doc_id: str) -> str:
    doc = documents.get(doc_id)
    return doc.display_name if doc else doc_id[:8]


def _date(doc) -> str:
    return doc.content_date if doc and doc.content_date else "—"


def _choices() -> list[tuple[str, str]]:
    """One entry per held document, keyed on its pending doc_id (the group)."""
    out: list[tuple[str, str]] = []
    for pid in conflicts.open_pending_ids():
        group = conflicts.open_for_pending(pid)
        matches = ", ".join(_name(c.matched_doc_id) for c in group[:2])
        if len(group) > 2:
            matches += f" (+{len(group) - 2} more)"
        out.append((f"{_name(pid)}  ↔  {matches}", pid))
    return out


def _recency(pend, matched) -> str:
    """A one-glance newer/older cue — the strongest 'this is an update' evidence. ISO
    dates compare as plain strings; only shown when both documents carry a date."""
    pd = pend.content_date if pend else ""
    md = matched.content_date if matched else ""
    if not pd or not md or pd == md:
        return ""
    return " — new is <b>more recent</b>" if pd > md else " — new is <b>older</b>"


def _match_row(pend, c) -> str:
    matched = documents.get(c.matched_doc_id)
    title_sim = f"{c.title_sim:.2f}" if c.title_sim is not None else "—"
    return (
        f"<p><b>Resembles:</b> {escape(_name(c.matched_doc_id))}"
        f" · dated <b>{escape(_date(matched))}</b>{_recency(pend, matched)}<br>"
        f"<i>{escape(matched.title if matched else '')}</i><br>"
        f"identical: <b>{c.exact}</b> · near-duplicate: <b>{c.near}</b> · "
        f"new: <b>{c.novel}</b> · doc similarity: <b>{c.centroid_sim:.2f}</b> · "
        f"title match: <b>{title_sim}</b></p>"
    )


def _detail(pending_doc_id: str | None) -> gr.update:
    if not pending_doc_id:
        return gr.update(value="", visible=False)
    group = conflicts.open_for_pending(pending_doc_id)
    if not group:
        return gr.update(value="", visible=False)
    pend = documents.get(pending_doc_id)
    matches = "".join(_match_row(pend, c) for c in group)
    plural = "document" if len(group) == 1 else f"{len(group)} documents"
    html = (
        "<div style='font-size:0.9em'>"
        f"<p><b>New upload:</b> {escape(_name(pending_doc_id))}"
        f" · dated <b>{escape(_date(pend))}</b><br>"
        f"<i>{escape(pend.title if pend else '')}</i></p>"
        f"<p>Resembles {plural} already in your knowledge:</p>"
        f"{matches}"
        "<p style='color:#a60'>Held out of search until you decide. "
        "<b>Replace</b> supersedes every document listed above.</p>"
        "</div>"
    )
    return gr.update(value=html, visible=True)


def _status(message: str) -> gr.update:
    return gr.update(value=f"<p>{escape(message)}</p>", visible=bool(message))


def load_review(selected_id: str | None = None, message: str = ""):
    choices = _choices()
    keep = selected_id if any(v == selected_id for _, v in choices) else None
    return (
        gr.update(choices=choices, value=keep),
        _detail(keep),
        gr.update(visible=keep is not None),
        _status(message),
    )


def keep_both(selected_id: str | None):
    if not selected_id:
        return load_review(None, "Select a held document first.")
    ok = resolution.keep_both(selected_id)
    return load_review(
        None, "Kept both — the new document was added." if ok else "Already resolved."
    )


def replace(selected_id: str | None):
    if not selected_id:
        return load_review(None, "Select a held document first.")
    ok = resolution.replace(selected_id)
    return load_review(
        None,
        "Replaced — the existing document(s) were updated."
        if ok
        else "Already resolved.",
    )


def cancel(selected_id: str | None):
    if not selected_id:
        return load_review(None, "Select a held document first.")
    ok = resolution.cancel(selected_id)
    return load_review(
        None, "Cancelled — the upload was discarded." if ok else "Already resolved."
    )
