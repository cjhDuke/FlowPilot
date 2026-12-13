"""Safe text extraction from DOCX and PPTX OpenXML packages."""
from io import BytesIO
import posixpath
import zlib
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET

MAX_MEMBER_SIZE = 20 * 1024 * 1024
MAX_TOTAL_SIZE = 40 * 1024 * 1024
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DRAWING_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
PRESENTATION_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class _DocumentTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("文档 XML 含有不安全的 DTD 或实体声明")


def _xml(data):
    try:
        return ET.fromstring(data, parser=ET.XMLParser(target=_DocumentTree()))
    except (ET.ParseError, LookupError) as error:
        raise ValueError("Office 文档内容损坏，无法解析") from error


def _package(content):
    try:
        archive = ZipFile(BytesIO(content))
        infos = archive.infolist()
        total = 0
        for info in infos:
            if info.flag_bits & 1:
                archive.close()
                raise ValueError("不支持加密 Office 文档")
            if info.file_size > MAX_MEMBER_SIZE:
                archive.close()
                raise ValueError("文档解压后内容过大，无法安全读取")
            total += info.file_size
            if total > MAX_TOTAL_SIZE:
                archive.close()
                raise ValueError("文档解压后内容过大，无法安全读取")
        return archive
    except BadZipFile as error:
        raise ValueError("Office 文档损坏或格式无效") from error


def _read_xml(archive, name):
    try:
        data = archive.read(name)
    except KeyError as error:
        raise ValueError("Office 文档结构不完整，无法解析") from error
    except (BadZipFile, RuntimeError, zlib.error, EOFError) as error:
        raise ValueError("Office 文档内容损坏或压缩格式不支持") from error
    return _xml(data)


def _word_text(paragraph):
    parts = []
    for node in paragraph.iter():
        if node.tag == WORD_NS + "t":
            parts.append(node.text or "")
        elif node.tag in (WORD_NS + "br", WORD_NS + "cr"):
            parts.append("\n")
        elif node.tag == WORD_NS + "tab":
            parts.append("\t")
    return "".join(parts)


def extract_docx(content):
    with _package(content) as archive:
        root = _read_xml(archive, "word/document.xml")
        body = root.find(WORD_NS + "body")
        if body is None:
            raise ValueError("Word 文档结构不完整，无法解析")
        result = []
        for child in body:
            if child.tag == WORD_NS + "p":
                text = _word_text(child)
                if text.strip():
                    result.append(text)
            elif child.tag == WORD_NS + "tbl":
                for row in child.findall(WORD_NS + "tr"):
                    cells = ["\n".join(_word_text(p) for p in cell.iter(WORD_NS + "p"))
                             for cell in row.findall(WORD_NS + "tc")]
                    if any(cell.strip() for cell in cells):
                        result.append("\t".join(cells))
        return "\n".join(result)


def extract_pptx(content):
    with _package(content) as archive:
        presentation = _read_xml(archive, "ppt/presentation.xml")
        rels = _read_xml(archive, "ppt/_rels/presentation.xml.rels")
        targets = {item.attrib.get("Id"): item.attrib.get("Target")
                   for item in rels.findall(PKG_REL_NS + "Relationship")}
        slide_ids = presentation.find(PRESENTATION_NS + "sldIdLst")
        if slide_ids is None:
            raise ValueError("演示文稿结构不完整，无法解析")
        seen = set()
        result = []
        for slide_id in slide_ids:
            target = targets.get(slide_id.attrib.get(REL_NS + "id"))
            if not target:
                raise ValueError("演示文稿结构不完整，无法解析")
            path = posixpath.normpath(posixpath.join("ppt", target)).lstrip("/")
            if not path.startswith("ppt/slides/") or path in seen:
                raise ValueError("演示文稿包含无效的幻灯片引用")
            seen.add(path)
            slide = _read_xml(archive, path)
            lines = []
            for paragraph in slide.iter(DRAWING_NS + "p"):
                text = "".join(node.text or "" for node in paragraph.iter(DRAWING_NS + "t"))
                if text.strip():
                    lines.append(text)
            if lines:
                result.append("\n".join(lines))
        return "\n\n".join(result)
