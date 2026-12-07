"""Public Terms of Service and Privacy Policy documents (drafts pending legal review)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from markethelm.legal import DOCUMENT_KINDS, LEGAL_DOCUMENTS_VERSION, load_document

router = APIRouter()


@router.get("")
async def legal_index() -> dict:
    """Current document version; sign-up sends it back as ``terms_version``."""
    return {"version": LEGAL_DOCUMENTS_VERSION, "documents": list(DOCUMENT_KINDS)}


@router.get("/{kind}")
async def legal_document(kind: str) -> dict:
    try:
        document = load_document(kind)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown legal document.") from None
    return document.as_dict()
