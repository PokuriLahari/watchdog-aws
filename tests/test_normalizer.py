"""Tests for watchdog.normalizer.normalize_html."""

import pytest

from watchdog.normalizer import normalize_html


def test_script_and_style_content_removed():
    html = (
        "<html><head><script>var x = 1;</script>"
        "<style>body { color: red; }</style></head>"
        "<body><p>Visible</p></body></html>"
    )
    result = normalize_html(html)
    assert result == "Visible"


def test_nav_and_footer_removed():
    html = (
        "<body><nav>Menu Home</nav><p>Main</p>"
        "<footer>Copyright</footer></body>"
    )
    result = normalize_html(html)
    assert result == "Main"


def test_comments_ignored():
    with_comment = "<p>Before</p><!-- a comment --><p>After</p>"
    without_comment = "<p>Before</p><p>After</p>"
    assert normalize_html(with_comment) == normalize_html(without_comment)
    assert normalize_html(with_comment) == "Before\nAfter"


def test_whitespace_and_nbsp_collapsed():
    html = "<p>  Hello\t\tworld\u00a0\u00a0again  </p>"
    assert normalize_html(html) == "Hello world again"


def test_blank_lines_dropped():
    html = "<p>One</p>\n\n   \n<p>Two</p>"
    result = normalize_html(html)
    assert result == "One\nTwo"
    assert "\n\n" not in result


def test_line_order_and_inline_tags_start_new_lines():
    html = "<p>Hello <b>bold</b> and <a href='#'>linked</a> end</p>"
    result = normalize_html(html)
    assert result == "Hello\nbold\nand\nlinked\nend"


def test_markup_whitespace_and_indentation_equivalence():
    compact = "<html><body><p>Alpha</p><p>Beta</p></body></html>"
    indented = (
        "<html>\n"
        "  <body>\n"
        "    <p>Alpha</p>\n"
        "        <p>Beta</p>\n"
        "  </body>\n"
        "</html>\n"
    )
    assert normalize_html(compact) == normalize_html(indented)
    assert normalize_html(indented) == "Alpha\nBeta"


def test_mid_sentence_source_line_break_equivalence():
    unwrapped = "<p>Hello world, this is a long paragraph.</p>"
    wrapped = "<p>Hello world, this\n    is a long paragraph.</p>"
    expected = "Hello world, this is a long paragraph."
    assert normalize_html(unwrapped) == expected
    assert normalize_html(wrapped) == expected


def test_real_text_change_differs():
    first = normalize_html("<p>Original text</p>")
    second = normalize_html("<p>Original text changed</p>")
    assert first != second


def test_empty_input_returns_empty_string():
    assert normalize_html("") == ""


def test_no_visible_text_returns_empty_string():
    html = "<html><head><meta charset='utf-8'><script>hidden()</script></head></html>"
    assert normalize_html(html) == ""


def test_malformed_html_does_not_raise():
    html = "<div><p>Unclosed paragraph<b>bold<div>more"
    result = normalize_html(html)
    assert isinstance(result, str)


def test_non_string_input_raises_type_error():
    with pytest.raises(TypeError):
        normalize_html(None)
    with pytest.raises(TypeError):
        normalize_html(b"<p>bytes</p>")
    with pytest.raises(TypeError):
        normalize_html(123)


def test_non_ascii_text_preserved():
    html = "<p>Price: €5 — café</p>"
    assert normalize_html(html) == "Price: €5 — café"


def test_decomposed_input_returns_nfc_form():
    assert normalize_html("<p>cafe\u0301</p>") == "café"
    assert normalize_html("<p>cafe\u0301</p>") == normalize_html("<p>café</p>")
