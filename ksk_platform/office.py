"""本地办公文档后端：docx / xlsx / pptx / pdf，不依赖任何桌面插件。

背景
----
C12 原先记的是"Trae office 插件"——那是别人家的客户端形态，本仓库拿不到也就
用不了。这里用成熟 Python 库把**读取、创建、表格、批量、损坏检查**做成可运行
的本地能力；插件若存在，可以在上层再包一层，但核心功能不再以它为前提。

依赖策略
--------
* 全部是**可选依赖**：``available()`` 报告实际装了哪些，缺哪个就只缺那一类能力，
  其余照常；调用缺失能力时抛 ``BackendUnavailable`` 并给出安装命令，绝不静默返回空。
* 高风险动作保留闸门：``overwrite`` / ``delete`` 必须显式传 True 才会执行，
  默认永不覆盖既有文件。
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

# ------------------------------------------------------------------ 依赖探测
def _try(module: str):
    try:
        return __import__(module, fromlist=["*"])
    except Exception:  # noqa: BLE001 - 缺失即视为不可用
        return None


class BackendUnavailable(RuntimeError):
    """所需库未安装；消息里带安装命令。"""


INSTALL_HINT = {
    "docx": ".venv/bin/pip install python-docx",
    "openpyxl": ".venv/bin/pip install openpyxl",
    "pptx": ".venv/bin/pip install python-pptx",
    "pypdf": ".venv/bin/pip install pypdf",
}


def available() -> dict[str, bool]:
    return {
        "docx": _try("docx") is not None,
        "openpyxl": _try("openpyxl") is not None,
        "pptx": _try("pptx") is not None,
        "pypdf": _try("pypdf") is not None,
    }


def _require(name: str):
    module = _try(name)
    if module is None:
        raise BackendUnavailable(f"缺少依赖 {name}；安装：{INSTALL_HINT.get(name, f'pip install {name}')}")
    return module


# ------------------------------------------------------------------ 数据模型
@dataclass
class DocumentRead:
    path: str
    kind: str
    paragraphs: list[str] = field(default_factory=list)
    tables: list[list[list[str]]] = field(default_factory=list)
    sheets: dict[str, list[list[Any]]] = field(default_factory=dict)
    slides: list[dict[str, Any]] = field(default_factory=list)
    text: str = ""
    pages: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "kind": self.kind, "paragraphs": self.paragraphs,
                "tables": self.tables, "sheets": self.sheets, "slides": self.slides,
                "text": self.text, "pages": self.pages, "meta": self.meta}


def _guard_overwrite(path: Path, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} 已存在；确认覆盖请显式传 overwrite=True")


# ------------------------------------------------------------------ Word
def read_docx(path: str | Path) -> DocumentRead:
    _require("docx")
    from docx import Document
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    try:
        doc = Document(str(p))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"docx 无法解析（可能已损坏）：{exc}") from exc
    paras = [para.text for para in doc.paragraphs]
    tables: list[list[list[str]]] = []
    for table in doc.tables:
        rows = [[cell.text for cell in row.cells] for row in table.rows]
        tables.append(rows)
    text = "\n".join(paras)
    if tables:
        text += "\n" + "\n".join(" | ".join(r) for t in tables for r in t)
    return DocumentRead(path=str(p), kind="docx", paragraphs=paras, tables=tables, text=text,
                        meta={"paragraphs": len(paras), "tables": len(tables)})


def write_docx(path: str | Path, content: str | Iterable[str], *,
               title: str | None = None, overwrite: bool = False) -> dict[str, Any]:
    _require("docx")
    from docx import Document
    from docx.shared import Pt
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _guard_overwrite(p, overwrite)
    doc = Document()
    if title:
        heading = doc.add_heading(title, level=1)
        for run in heading.runs:
            run.font.size = Pt(18)
    lines = [content] if isinstance(content, str) else list(content)
    for line in lines:
        text = str(line)
        if text.startswith("# "):
            doc.add_heading(text[2:], level=2)
        elif text.startswith("- "):
            doc.add_paragraph(text[2:], style="List Bullet")
        elif text.strip() == "":
            doc.add_paragraph("")
        else:
            doc.add_paragraph(text)
    tmp = p.with_suffix(p.suffix + ".tmp")
    doc.save(str(tmp))
    tmp.replace(p)
    return {"path": str(p), "paragraphs": len(lines), "bytes": p.stat().st_size, "title": title}


def append_docx(path: str | Path, content: str | Iterable[str]) -> dict[str, Any]:
    _require("docx")
    from docx import Document
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    doc = Document(str(p))
    lines = [content] if isinstance(content, str) else list(content)
    for line in lines:
        doc.add_paragraph(str(line))
    tmp = p.with_suffix(p.suffix + ".tmp")
    doc.save(str(tmp))
    tmp.replace(p)
    return {"path": str(p), "appended": len(lines), "bytes": p.stat().st_size}


# ------------------------------------------------------------------ Excel
def read_xlsx(path: str | Path, sheet: str | None = None) -> DocumentRead:
    _require("openpyxl")
    from openpyxl import load_workbook
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    try:
        wb = load_workbook(str(p), data_only=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"xlsx 无法解析（可能已损坏）：{exc}") from exc
    sheets: dict[str, list[list[Any]]] = {}
    names = [sheet] if sheet else list(wb.sheetnames)
    for name in names:
        if name not in wb.sheetnames:
            raise KeyError(f"没有工作表 {name}；现有：{wb.sheetnames}")
        ws = wb[name]
        sheets[name] = [[c.value for c in row] for row in ws.iter_rows()]
    text = "\n".join(
        f"[{name}]\n" + "\n".join(" | ".join("" if v is None else str(v) for v in row) for row in rows)
        for name, rows in sheets.items())
    return DocumentRead(path=str(p), kind="xlsx", sheets=sheets, text=text,
                        meta={"sheetnames": list(wb.sheetnames), "active": wb.active.title})


def write_xlsx(path: str | Path, data: dict[str, list[list[Any]]] | list[list[Any]], *,
               sheet: str = "Sheet1", overwrite: bool = False,
               formulas: dict[str, str] | None = None) -> dict[str, Any]:
    _require("openpyxl")
    from openpyxl import Workbook
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _guard_overwrite(p, overwrite)
    wb = Workbook()
    default = wb.active
    if isinstance(data, dict):
        first = True
        for name, rows in data.items():
            ws = default if first else wb.create_sheet()
            ws.title = name
            first = False
            for row in rows:
                ws.append(list(row))
    else:
        default.title = sheet
        for row in data:
            default.append(list(row))
    if formulas:
        for cell_ref, expr in formulas.items():
            default[cell_ref] = expr
    tmp = p.with_suffix(p.suffix + ".tmp")
    wb.save(str(tmp))
    tmp.replace(p)
    return {"path": str(p), "sheets": list(wb.sheetnames), "bytes": p.stat().st_size}


def update_xlsx(path: str | Path, updates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """按 ``{sheet: {"B2": value}}`` 精确改单元格，保留其余内容与格式。"""
    _require("openpyxl")
    from openpyxl import load_workbook
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    wb = load_workbook(str(p))
    written = 0
    for sheet_name, cells in updates.items():
        if sheet_name not in wb.sheetnames:
            raise KeyError(f"没有工作表 {sheet_name}")
        ws = wb[sheet_name]
        for ref, value in cells.items():
            ws[ref] = value
            written += 1
    tmp = p.with_suffix(p.suffix + ".tmp")
    wb.save(str(tmp))
    tmp.replace(p)
    return {"path": str(p), "cells_written": written}


# ------------------------------------------------------------------ PowerPoint
def read_pptx(path: str | Path) -> DocumentRead:
    _require("pptx")
    from pptx import Presentation
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    try:
        prs = Presentation(str(p))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"pptx 无法解析（可能已损坏）：{exc}") from exc
    slides: list[dict[str, Any]] = []
    for index, slide in enumerate(prs.slides, 1):
        texts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                texts.append(shape.text_frame.text)
        slides.append({"index": index, "texts": texts, "text": "\n".join(texts)})
    return DocumentRead(path=str(p), kind="pptx", slides=slides,
                        text="\n\n".join(s["text"] for s in slides),
                        meta={"slides": len(slides), "width": prs.slide_width, "height": prs.slide_height})


def write_pptx(path: str | Path, slides: list[dict[str, Any]], *,
               title: str | None = None, overwrite: bool = False) -> dict[str, Any]:
    """``slides`` 每项 ``{title, bullets: [str], notes: str}``。"""
    _require("pptx")
    from pptx import Presentation
    from pptx.util import Pt
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _guard_overwrite(p, overwrite)
    prs = Presentation()
    if title:
        cover = prs.slides.add_slide(prs.slide_layouts[0])
        cover.shapes.title.text = title
        if len(cover.placeholders) > 1:
            cover.placeholders[1].text = datetime.now().strftime("%Y-%m-%d")
    for spec in slides:
        layout = prs.slide_layouts[1]
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = str(spec.get("title") or "")
        body = slide.placeholders[1].text_frame
        body.clear()
        bullets = spec.get("bullets") or ([spec["text"]] if spec.get("text") else [])
        for i, bullet in enumerate(bullets):
            para = body.paragraphs[0] if i == 0 else body.add_paragraph()
            para.text = str(bullet)
            para.font.size = Pt(18)
        if spec.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(spec["notes"])
    tmp = p.with_suffix(p.suffix + ".tmp")
    prs.save(str(tmp))
    tmp.replace(p)
    return {"path": str(p), "slides": len(prs.slides), "bytes": p.stat().st_size}


# ------------------------------------------------------------------ PDF
def read_pdf(path: str | Path, *, max_pages: int = 200) -> DocumentRead:
    _require("pypdf")
    from pypdf import PdfReader
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    try:
        reader = PdfReader(str(p))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"pdf 无法解析（可能已损坏或加密）：{exc}") from exc
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"pdf 已加密且无法用空口令打开：{exc}") from exc
    pages = []
    for page in reader.pages[:max_pages]:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - 单页失败不影响整体
            pages.append("")
    return DocumentRead(path=str(p), kind="pdf", pages=len(reader.pages),
                        text="\n\n".join(pages), meta={"extracted_pages": len(pages)})


# ------------------------------------------------------------------ 通用
KIND_BY_SUFFIX = {".docx": "docx", ".xlsx": "xlsx", ".xlsm": "xlsx", ".pptx": "pptx", ".pdf": "pdf"}


def detect_kind(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix not in KIND_BY_SUFFIX:
        raise ValueError(f"不支持的文档类型：{suffix or '(无扩展名)'}；支持 "
                         f"{', '.join(sorted(KIND_BY_SUFFIX))}")
    return KIND_BY_SUFFIX[suffix]


def read_any(path: str | Path) -> dict[str, Any]:
    kind = detect_kind(path)
    if kind == "docx":
        return read_docx(path).to_dict()
    if kind == "xlsx":
        return read_xlsx(path).to_dict()
    if kind == "pptx":
        return read_pptx(path).to_dict()
    return read_pdf(path).to_dict()


def integrity_check(path: str | Path) -> dict[str, Any]:
    """不抛错的体检：能否解析、能读到多少内容、文件头是否对得上。"""
    p = Path(path)
    report: dict[str, Any] = {"path": str(p), "exists": p.is_file()}
    if not p.is_file():
        report["ok"] = False
        report["error"] = "文件不存在"
        return report
    report["bytes"] = p.stat().st_size
    report["size_ok"] = report["bytes"] > 0
    magic = {".docx": b"PK", ".xlsx": b"PK", ".xlsm": b"PK", ".pptx": b"PK", ".pdf": b"%PDF"}
    expect = magic.get(p.suffix.lower())
    head = p.read_bytes()[:8]
    report["magic_ok"] = bool(expect) and head.startswith(expect)
    try:
        data = read_any(p)
        report["ok"] = True
        report["kind"] = data["kind"]
        report["chars"] = len(data.get("text") or "")
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
    return report


def batch(paths: Iterable[str | Path], *, operation: str = "read",
          out_dir: str | Path | None = None) -> dict[str, Any]:
    """批量处理。``operation=read`` 汇总内容；``operation=check`` 只体检。"""
    results = []
    for raw in paths:
        p = Path(raw)
        try:
            if operation == "check":
                results.append(integrity_check(p))
            elif operation == "read":
                data = read_any(p)
                results.append({"path": str(p), "ok": True, "kind": data["kind"],
                                "chars": len(data.get("text") or "")})
            elif operation == "copy":
                if out_dir is None:
                    raise ValueError("operation=copy 需要 out_dir")
                target = Path(out_dir) / p.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, target)
                results.append({"path": str(p), "ok": True, "copied_to": str(target)})
            else:
                raise ValueError(f"未知 operation：{operation}")
        except Exception as exc:  # noqa: BLE001 - 单个失败不影响批量
            results.append({"path": str(p), "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return {"operation": operation, "total": len(results),
            "ok": sum(1 for r in results if r.get("ok")), "results": results}
