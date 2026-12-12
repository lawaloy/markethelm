"""Legal drafts render from settings and never invent operator details."""

from __future__ import annotations

import pytest

from markethelm.legal import (
    DOCUMENT_KINDS,
    LEGAL_DOCUMENTS_VERSION,
    OPERATOR_SETTINGS,
    _parse_blocks,
    load_document,
)

_ENV_NAMES = [env for env, _ in OPERATOR_SETTINGS.values()]


@pytest.fixture(autouse=True)
def _clear_operator_settings(monkeypatch):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("kind", DOCUMENT_KINDS)
def test_documents_render_visible_placeholders_while_unset(kind):
    document = load_document(kind)
    text = " ".join(
        str(block.get("text", "")) + " ".join(block.get("items", []))  # type: ignore[arg-type]
        for block in document.blocks
    )

    assert document.title
    assert document.version == LEGAL_DOCUMENTS_VERSION
    assert document.draft is True
    assert "[Operator contact email]" in text
    assert "{{" not in text and "<!--" not in text
    assert sorted(document.unset_settings) == sorted(_ENV_NAMES)


def test_documents_use_configured_operator_settings(monkeypatch):
    monkeypatch.setenv("MARKETHELM_OPERATOR_NAME", "Example Operator LLC")
    monkeypatch.setenv("MARKETHELM_OPERATOR_CONTACT_EMAIL", "legal@example.test")
    monkeypatch.setenv("MARKETHELM_OPERATOR_JURISDICTION", "the State of Example")
    monkeypatch.setenv("MARKETHELM_LOG_RETENTION", "30 days")

    terms = load_document("terms")
    privacy = load_document("privacy")
    terms_text = str(terms.as_dict())
    privacy_text = str(privacy.as_dict())

    assert "Example Operator LLC" in terms_text
    assert "the State of Example" in terms_text
    assert "legal@example.test" in privacy_text
    assert "30 days" in privacy_text
    assert "[Operator" not in terms_text + privacy_text
    assert terms.unset_settings == []


def test_control_characters_in_settings_fall_back_to_placeholder(monkeypatch):
    monkeypatch.setenv("MARKETHELM_OPERATOR_NAME", "Evil\nInjected")
    document = load_document("terms")
    assert "MARKETHELM_OPERATOR_NAME" in document.unset_settings
    assert "Injected" not in str(document.as_dict())


@pytest.mark.parametrize("value", ["", "   ", "X" * 201])
def test_blank_or_overlong_settings_fall_back_to_placeholder(monkeypatch, value):
    monkeypatch.setenv("MARKETHELM_OPERATOR_NAME", value)
    document = load_document("terms")
    rendered = str(document.as_dict())

    assert "MARKETHELM_OPERATOR_NAME" in document.unset_settings
    assert "[Operator name]" in rendered
    if value.strip():
        assert value not in rendered


def test_terms_cover_disclaimer_and_privacy_covers_collected_data():
    terms = str(load_document("terms").as_dict()).lower()
    privacy = str(load_document("privacy").as_dict()).lower()

    assert "not investment advice" in terms
    assert "finnhub" in terms
    for topic in ("email address", "watches", "alert history", "ip address", "local storage"):
        assert topic in privacy


def test_unknown_document_kind_raises():
    with pytest.raises(KeyError):
        load_document("cookies")


def test_parser_handles_headings_paragraphs_and_wrapped_lists():
    title, blocks = _parse_blocks(
        "<!-- note -->\n# Title\n\nIntro line one\nline two.\n\n"
        "## Part\n\n- first\n  continued\n- second\n"
    )
    assert title == "Title"
    assert blocks == [
        {"type": "paragraph", "text": "Intro line one line two."},
        {"type": "heading", "text": "Part"},
        {"type": "list", "items": ["first continued", "second"]},
    ]
