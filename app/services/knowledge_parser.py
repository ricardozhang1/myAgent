"""PDF/DOCX 正文提取；不执行宏、抓取链接或保存上传原件。"""

from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARACTERS = 100000
MAX_EXPANDED_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 200


class FileParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def extract_text(data: bytes, filename: str) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise FileParseError("payload_too_large", "上传文件超过 10 MiB。")
    if not data:
        raise FileParseError("empty_file", "上传文件为空。")
    extension = filename.rpartition(".")[2].lower() if "." in filename else ""
    if extension not in {"pdf", "docx"}:
        raise FileParseError("unsupported_file_type", "仅支持 PDF 和 DOCX 文件。")
    parts: list[str] = []
    length = 0

    def append(text: str) -> None:
        nonlocal length
        text = text.strip()
        if text:
            length += len(text) + (2 if parts else 0)
            if length > MAX_TEXT_CHARACTERS:
                raise FileParseError("document_too_large", "解析正文超过 100000 字符。")
            parts.append(text)

    try:
        if extension == "pdf":
            if not data.startswith(b"%PDF-"):
                raise FileParseError("invalid_file", "文件内容不是有效 PDF。")
            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise FileParseError("encrypted_file", "不支持加密 PDF，请先解密。")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise FileParseError("document_too_large", "PDF 超过 200 页。")
            expanded = 0
            for number, page in enumerate(reader.pages, 1):
                stream = page.get_contents()
                if stream is not None:
                    expanded += len(stream.get_data())
                    if expanded > MAX_EXPANDED_BYTES:
                        raise FileParseError("document_too_large", "PDF 内容流超过 20 MiB。")
                text = page.extract_text()
                if text and text.strip():
                    append(f"（PDF 第 {number} 页）\n{text}")
        else:
            with ZipFile(BytesIO(data)) as archive:
                if sum(entry.file_size for entry in archive.infolist()) > MAX_EXPANDED_BYTES:
                    raise FileParseError("document_too_large", "DOCX 解压后超过 20 MiB。")
            document = Document(BytesIO(data))
            for block in document.iter_inner_content():
                if isinstance(block, Paragraph):
                    append(block.text)
                else:
                    for row in block.rows:
                        append("\t".join(cell.text for cell in row.cells))
    except FileParseError:
        raise
    except Exception as error:
        # 第三方解析器对损坏输入的异常在此转换，不向 HTTP 泄露内部对象或原文。
        raise FileParseError("invalid_file", "文件损坏或无法解析。") from error
    if not parts:
        raise FileParseError("empty_document", "无法提取正文；扫描件请先进行 OCR。")
    return "\n\n".join(parts)
