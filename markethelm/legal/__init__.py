"""Terms of Service and Privacy Policy served by the dashboard.

The documents are plain-language DRAFTS that need legal review before customers
rely on them. Operator details are never invented: they come from settings and
render as visible placeholders while unset.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from importlib import resources
from typing import Dict, List, Optional

# Bump whenever terms.md or privacy.md change in substance. Accounts store the
# version they accepted, so a bump is how re-acceptance can be required later.
LEGAL_DOCUMENTS_VERSION = "2026-12-05-draft"

DOCUMENT_KINDS = ("terms", "privacy")

# Template token -> (environment setting, placeholder shown while it is unset).
OPERATOR_SETTINGS: Dict[str, tuple[str, str]] = {
    "operator_name": ("MARKETHELM_OPERATOR_NAME", "[Operator name]"),
    "operator_contact_email": ("MARKETHELM_OPERATOR_CONTACT_EMAIL", "[Operator contact email]"),
    "operator_jurisdiction": ("MARKETHELM_OPERATOR_JURISDICTION", "[Governing-law jurisdiction]"),
    "log_retention": ("MARKETHELM_LOG_RETENTION", "[Log and backup retention period]"),
}

_TOKEN = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_MAX_SETTING_LENGTH = 200


@dataclass(frozen=True)
class LegalDocument:
    kind: str
    title: str
    version: str
    draft: bool
    blocks: List[Dict[str, object]]
    unset_settings: List[str]

    def as_dict(self) -> Dict[str, object]:
        return {
            "kind": self.kind,
            "title": self.title,
            "version": self.version,
            "draft": self.draft,
            "blocks": self.blocks,
            "unset_settings": self.unset_settings,
        }


def _setting_value(token: str) -> Optional[str]:
    env_name, _ = OPERATOR_SETTINGS[token]
    raw = (os.environ.get(env_name) or "").strip()
    # The value is rendered as text, never HTML; still keep it to one short line.
    if not raw or len(raw) > _MAX_SETTING_LENGTH or any(ord(ch) < 32 for ch in raw):
        return None
    return raw


def unset_operator_settings() -> List[str]:
    """Environment settings that still render as placeholders."""
    return [env for token, (env, _) in OPERATOR_SETTINGS.items() if _setting_value(token) is None]


def _fill(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token not in OPERATOR_SETTINGS:
            raise KeyError(f"Unknown legal template token: {token}")
        return _setting_value(token) or OPERATOR_SETTINGS[token][1]

    return _TOKEN.sub(replace, text)


def _parse_blocks(markdown: str) -> tuple[str, List[Dict[str, object]]]:
    """Parse the small Markdown subset the documents use into display blocks.

    Supported: ``#``/``##`` headings, paragraphs, and ``-`` bullet lists. Inline
    ``**bold**`` lead-ins are kept as text markers for the client to style.
    """
    title = ""
    blocks: List[Dict[str, object]] = []
    paragraph: List[str] = []
    items: List[str] = []

    def flush() -> None:
        if paragraph:
            blocks.append({"type": "paragraph", "text": " ".join(paragraph)})
            paragraph.clear()
        if items:
            blocks.append({"type": "list", "items": list(items)})
            items.clear()

    for raw in _COMMENT.sub("", markdown).splitlines():
        line = raw.strip()
        if not line:
            flush()
        elif line.startswith("# "):
            flush()
            title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            blocks.append({"type": "heading", "text": line[3:].strip()})
        elif line.startswith("- "):
            if paragraph:
                flush()
            items.append(line[2:].strip())
        elif items:
            items[-1] = f"{items[-1]} {line}"
        else:
            paragraph.append(line)
    flush()
    return title, blocks


def load_document(kind: str) -> LegalDocument:
    if kind not in DOCUMENT_KINDS:
        raise KeyError(kind)
    source = resources.files(__package__).joinpath(f"{kind}.md").read_text(encoding="utf-8")
    title, blocks = _parse_blocks(_fill(source))
    return LegalDocument(
        kind=kind,
        title=title,
        version=LEGAL_DOCUMENTS_VERSION,
        draft=LEGAL_DOCUMENTS_VERSION.endswith("-draft"),
        blocks=blocks,
        unset_settings=unset_operator_settings(),
    )
