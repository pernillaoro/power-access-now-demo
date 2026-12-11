"""Unit tests for the Text_Cleaner (Requirement 7)."""
import pytest

from src.clean import between_markers, clean_html, strip_filenames


def test_drops_boilerplate_elements():
    # Req 7.1
    html = """
    <html><head><style>.x{color:red}</style><script>var a = "800 A";</script></head>
    <body>
      <header>Header 2000 A</header><nav>Meny</nav>
      <main><p>Elkapacitet om 800 A.</p><p>Lager 1 600 kvm</p></main>
      <aside>Sidebar 500 kW</aside><noscript>Aktivera JS</noscript>
      <footer>Footer &copy; 2024</footer>
    </body></html>
    """
    assert clean_html(html) == "Elkapacitet om 800 A. Lager 1 600 kvm"


def test_drops_adapter_blocks_by_tag_class_id_and_compound():
    # Req 7.2
    html = (
        '<div id="desc">Egen <b>nätstation</b> 1 <span>600</span> A</div>'
        '<section class="similar-objects card">Liknande 2000 A</section>'
        '<div id="related"><ul><li>Annan lokal 900 kW</li></ul></div>'
        '<div class="other listing">Fler 400 A</div>'
        '<div class="other">Kvar</div>'
        '<form>Kontakta oss</form>'
    )
    out = clean_html(html, [".similar-objects", "#related", "div.other.listing", "form"])
    assert out == "Egen nätstation 1 600 A Kvar"


def test_nested_and_unclosed_tags_inside_dropped_block():
    html = (
        '<div class="similar"><div><p>Inne 800 A<br>rad<img src="x.jpg"></div>'
        '<p>fortfarande inne</div><p>Ute 250 ampere'
    )
    assert clean_html(html, [".similar"]) == "Ute 250 ampere"


def test_block_boundaries_separate_words_and_entities_decode():
    assert clean_html("<p>800&nbsp;A</p><p>Lager</p>") == "800 A Lager"
    assert clean_html("<td>a</td><td>b</td>line<br/>break") == "a b line break"


def test_invalid_selector_rejected():
    with pytest.raises(ValueError):
        clean_html("<p>x</p>", ["div > p"])


def test_strip_filenames():
    # Req 7.3
    text = "Planritning_1600A.pdf Bild IMG_800A.JPG, foto.webp och logo.png kvar 400 A"
    assert strip_filenames(text) == "Bild , och kvar 400 A"


def test_strip_filenames_keeps_other_extensions():
    assert strip_filenames("fil.docx 800 A") == "fil.docx 800 A"


def test_between_markers():
    # Req 7.4
    text = "Meny Beskrivning Elkapacitet 800 A Kontakt Beskrivning igen Kontakt"
    assert between_markers(text, "Beskrivning", "Kontakt") == "Elkapacitet 800 A"


def test_between_markers_missing_markers():
    text = "A Start mitt Slut B"
    assert between_markers(text, "Saknas", "Slut") == "A Start mitt"
    assert between_markers(text, "Start", "Saknas") == "mitt Slut B"
    assert between_markers(text, None, None) == text
    # End marker before the start marker is ignored; the next one after start is used.
    assert between_markers("Slut x Start y Slut z", "Start", "Slut") == "y"
