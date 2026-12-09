from pathlib import Path
from zipfile import ZipFile

from novelcast.parser import EpubParser


def test_parse_chapter_number():
    parser = EpubParser(patterns=[r"chapter\s+(\d+)"])

    assert parser._parse_chapter_number("Chapter 12") == 12
    assert parser._parse_chapter_number("chapter 5") == 5
    assert parser._parse_chapter_number("Announcement") is None


def test_set_patterns():
    parser = EpubParser()

    parser.set_patterns([r"chapter\s+(\d+)"])

    assert parser._parse_chapter_number("Chapter 99") == 99


def test_missing_epub_raises():
    parser = EpubParser(patterns=[r"chapter\s+(\d+)"])

    missing_file = Path("/tmp/does-not-exist.epub")

    try:
        parser.extract(missing_file)
        raise AssertionError("Expected FileNotFoundError")
    except FileNotFoundError:
        pass


def test_parse_chapter_html():
    parser = EpubParser()

    html = b"""
    <html>
        <body>
            <h1>Chapter 1</h1>
            <p>Hello World</p>
        </body>
    </html>
    """

    title, content = parser._parse_chapter(html)

    assert title == "Chapter 1"
    assert "Hello World" in content


def test_parse_chapter_unwraps_backticks_from_table_attributes():
    parser = EpubParser()
    html = b'''
    <html><body>
        <h1>Chapter 1</h1>
        <table style="`width: 100%; background-color: rgb(0, 0, 0)`">
            <tr><td colspan="`4`" style="`color: white`">Stats</td></tr>
        </table>
    </body></html>
    '''

    title, content = parser._parse_chapter(html)

    assert title == "Chapter 1"
    assert 'style="width: 100%; background-color: rgb(0, 0, 0)"' in content
    assert 'colspan="4"' in content
    assert 'style="color: white"' in content


def test_parse_real_epub(sample_epub):
    parser = EpubParser(patterns=[r"ch\.?\s*(\d+)"])

    story = parser.parse(
        {
            "file_path": str(sample_epub),
            "title": "Test Book",
        }
    )

    assert story["title"] == "Test Book"
    assert len(story["chapters"]) > 0


def test_extract_uses_spine_order_for_mixed_chapter_labels(tmp_path):
    """Decimal author labels must not overwrite the preceding whole chapter."""
    epub_path = tmp_path / "mixed-labels.epub"
    titles = ["1. A New Skin", "2. Lemon", "2.1 Otherworldly", "2.10 Reaper", "3. Pete's"]

    with ZipFile(epub_path, "w") as epub:
        epub.writestr(
            "META-INF/container.xml",
            '''<?xml version="1.0"?>
            <container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>''',
        )
        manifest = "".join(
            f'<item id="chapter-{index}" href="chapter-{index}.xhtml" />'
            for index in range(1, len(titles) + 1)
        )
        spine = "".join(f'<itemref idref="chapter-{index}" />' for index in range(1, len(titles) + 1))
        epub.writestr("OEBPS/content.opf", f"<package><manifest>{manifest}</manifest><spine>{spine}</spine></package>")
        for index, title in enumerate(titles, 1):
            epub.writestr(
                f"OEBPS/chapter-{index}.xhtml",
                f"<html><body><h1>{title}</h1><p>Chapter content {index}</p></body></html>",
            )

    parser = EpubParser(patterns=[r"^(\d+(?:\.\d+)*)(?:\.\s*|\s+)"])
    chapters = parser.extract(epub_path)

    assert [chapter["number"] for chapter in chapters] == [1, 2, 3, 4, 5]
    assert [chapter["label_number"] for chapter in chapters] == ["1", "2", "2.1", "2.10", "3"]
    assert [chapter["title"] for chapter in chapters] == titles


def test_extract_accepts_book_and_repeated_chapter_labels(tmp_path):
    epub_path = tmp_path / "book-chapters.epub"
    titles = ["Book 1: Chapter 1", "Book 1: Chapter 2", "Book 2: Chapter 1"]

    with ZipFile(epub_path, "w") as epub:
        epub.writestr(
            "META-INF/container.xml",
            '''<?xml version="1.0"?>
            <container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>''',
        )
        manifest = "".join(f'<item id="c{i}" href="c{i}.xhtml" />' for i in range(1, 4))
        spine = "".join(f'<itemref idref="c{i}" />' for i in range(1, 4))
        epub.writestr("OEBPS/content.opf", f"<package><manifest>{manifest}</manifest><spine>{spine}</spine></package>")
        for index, title in enumerate(titles, 1):
            epub.writestr(f"OEBPS/c{index}.xhtml", f"<html><body><h1>{title}</h1></body></html>")

    chapters = EpubParser(patterns=[r"\bbook\s+\d+\s*[:.,-]?\s*chapter\s+(\d+)\b"]).extract(epub_path)

    assert [chapter["number"] for chapter in chapters] == [1, 2, 3]
    assert [chapter["label_number"] for chapter in chapters] == ["1", "2", "1"]
    assert [chapter["title"] for chapter in chapters] == titles
