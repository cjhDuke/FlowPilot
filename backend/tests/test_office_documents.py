from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from engine import read_document


def package(files):
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return output.getvalue()


def test_utf8_markdown_case_insensitive():
    assert read_document("NOTES.MARKDOWN", "# 你好".encode()) == "# 你好"


def test_docx_paragraphs_and_tables():
    document = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
    <w:p><w:r><w:t>段落甲</w:t></w:r></w:p>
    <w:tbl><w:tr><w:tc><w:p><w:r><w:t>表格一</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>表格二</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    <w:p><w:r><w:t>段落乙</w:t></w:r></w:p></w:body></w:document>'''.encode()
    result = read_document("report.DOCX", package({"word/document.xml": document}))
    assert result == "段落甲\n表格一\t表格二\n段落乙"


def test_pptx_slides_in_presentation_order_with_table_text():
    pres = b'''<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId r:id="rId2"/><p:sldId r:id="rId1"/></p:sldIdLst></p:presentation>'''
    rels = b'''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="slides/slide1.xml"/><Relationship Id="rId2" Target="slides/slide2.xml"/></Relationships>'''
    ns = '''<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><a:p><a:r><a:t>BODY</a:t></a:r></a:p><a:tbl><a:tr><a:tc><a:txBody><a:p><a:r><a:t>CELL</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl></p:spTree></p:cSld></p:sld>'''.encode()
    second = ns.replace(b"BODY", b"PAGE2")
    data = package({"ppt/presentation.xml": pres, "ppt/_rels/presentation.xml.rels": rels,
                    "ppt/slides/slide1.xml": ns, "ppt/slides/slide2.xml": second})
    result = read_document("slides.PPTX", data)
    assert result.index("PAGE2") < result.index("CELL") < result.index("BODY")


@pytest.mark.parametrize("name,data,message", [
    ("broken.docx", b"not zip", "损坏"),
    ("empty.docx", package({"word/document.xml": b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>'}), "未读取到文本"),
    ("legacy.doc", b"binary", "另存为"),
    ("bad.xml.docx", package({"word/document.xml": b'<!DOCTYPE x [<!ENTITY y "z">]><x/>'}), "DTD"),
    ("utf16.docx", package({"word/document.xml": '<!DOCTYPE x><x/>'.encode("utf-16")}), "DTD"),
    ("utf8.md", b"\xff", "UTF-8"),
])
def test_friendly_document_errors(name, data, message):
    with pytest.raises(ValueError, match=message):
        read_document(name, data)


def test_rejects_oversized_uncompressed_member():
    data = package({"word/document.xml": b" " * (20 * 1024 * 1024 + 1)})
    with pytest.raises(ValueError, match="解压后内容过大"):
        read_document("large.docx", data)
