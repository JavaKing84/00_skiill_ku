#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C12 — 本地 Office 后端（docx / xlsx / pptx / pdf），不依赖任何客户端插件。

用真实文件往返验证：写出去、读回来、内容对得上、格式结构在、损坏能被检出。
依赖缺失时对那一类能力 SKIP 而不是 FAIL（可选依赖约定），但至少 docx/xlsx
必须可用，否则整体视为不满足。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform import office  # noqa: E402

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


def make_pdf(text: str = "Hello PDF") -> bytes:
    """手写一份合法 PDF（含 xref 偏移表）。pypdf 不认没有 startxref 的文件。"""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length " + str(len(stream)).encode() + b">>stream\n" + stream + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<</Size {len(objects) + 1}/Root 1 0 R>>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return out


def test_availability() -> None:
    avail = office.available()
    check("C12 依赖探测返回四类", set(avail) == {"docx", "openpyxl", "pptx", "pypdf"}, str(avail))
    check("C12 docx 可用", avail["docx"], str(avail))
    check("C12 xlsx 可用", avail["openpyxl"], str(avail))


def test_docx(tmp: Path) -> None:
    if not office.available()["docx"]:
        print("SKIP docx"); return
    p = tmp / "a.docx"
    out = office.write_docx(p, ["# 第一节", "正文段落", "- 要点一", "- 要点二"], title="测试文档")
    check("C12 docx 创建", p.is_file() and out["bytes"] > 1000, str(out))
    doc = office.read_docx(p)
    check("C12 docx 读回段落数", len(doc.paragraphs) >= 5, str(len(doc.paragraphs)))
    check("C12 docx 正文含内容", "正文段落" in doc.text, doc.text[:80])
    check("C12 docx 标题存在", "测试文档" in doc.text, doc.text[:80])

    # 追加不破坏原有内容
    office.append_docx(p, ["追加的一行"])
    doc2 = office.read_docx(p)
    check("C12 docx 追加后旧内容仍在", "正文段落" in doc2.text, doc2.text[-120:])
    check("C12 docx 追加内容可读", "追加的一行" in doc2.text, doc2.text[-120:])

    # 覆盖保护
    try:
        office.write_docx(p, "覆盖")
    except FileExistsError:
        check("C12 docx 默认拒绝覆盖", True)
    else:
        check("C12 docx 默认拒绝覆盖", False, "overwrote without permission")
    office.write_docx(p, "显式覆盖", overwrite=True)
    check("C12 docx 显式覆盖生效", "显式覆盖" in office.read_docx(p).text, office.read_docx(p).text)


def test_xlsx(tmp: Path) -> None:
    if not office.available()["openpyxl"]:
        print("SKIP xlsx"); return
    p = tmp / "b.xlsx"
    office.write_xlsx(p, {"数据": [["名称", "数量"], ["苹果", 3], ["香蕉", 5]],
                          "汇总": [["总计", "=SUM(数据!B2:B3)"]]})
    book = office.read_xlsx(p)
    check("C12 xlsx 两个工作表", set(book.sheets) == {"数据", "汇总"}, str(list(book.sheets)))
    check("C12 xlsx 读到数值", book.sheets["数据"][1][1] == 3, str(book.sheets["数据"][:2]))
    check("C12 xlsx 公式被保留", str(book.sheets["汇总"][0][1]).startswith("="), str(book.sheets["汇总"]))

    office.update_xlsx(p, {"数据": {"B2": 30}})
    check("C12 xlsx 单元格更新", office.read_xlsx(p).sheets["数据"][1][1] == 30,
          str(office.read_xlsx(p).sheets["数据"][:2]))

    try:
        office.write_xlsx(p, [["x"]])
    except FileExistsError:
        check("C12 xlsx 默认拒绝覆盖", True)
    else:
        check("C12 xlsx 默认拒绝覆盖", False, "overwrote")
    try:
        office.read_xlsx(p, sheet="不存在")
    except KeyError:
        check("C12 xlsx 读取不存在的工作表抛 KeyError", True)
    else:
        check("C12 xlsx 读取不存在的工作表抛 KeyError", False, "silently returned")


def test_pptx(tmp: Path) -> None:
    if not office.available()["pptx"]:
        print("SKIP pptx"); return
    p = tmp / "c.pptx"
    out = office.write_pptx(p, [
        {"title": "第一页", "bullets": ["要点 A", "要点 B"]},
        {"title": "第二页", "bullets": ["结论"], "notes": "备注"},
    ], title="封面")
    check("C12 pptx 创建", p.is_file() and out["slides"] == 3, str(out))
    deck = office.read_pptx(p)
    check("C12 pptx 读回页数", len(deck.slides) == 3, str(len(deck.slides)))
    check("C12 pptx 页面文本", "第一页" in deck.slides[1]["text"], str(deck.slides[1]))
    check("C12 pptx 要点可读", "要点 A" in deck.text, deck.text[:120])


def test_pdf(tmp: Path) -> None:
    if not office.available()["pypdf"]:
        print("SKIP pdf"); return
    p = tmp / "d.pdf"
    p.write_bytes(make_pdf())
    doc = office.read_pdf(p)
    check("C12 pdf 页数", doc.pages == 1, str(doc.pages))
    check("C12 pdf 提取文本", "Hello PDF" in doc.text, repr(doc.text[:60]))


def test_integrity_and_batch(tmp: Path) -> None:
    good = tmp / "good.docx"
    office.write_docx(good, "内容")
    report = office.integrity_check(good)
    check("C12 体检通过正常文件", report["ok"] and report["magic_ok"], str(report))

    bad = tmp / "bad.docx"
    bad.write_bytes(b"this is not a zip")
    bad_report = office.integrity_check(bad)
    check("C12 检出损坏文件", bad_report["ok"] is False and "error" in bad_report, str(bad_report))

    missing = office.integrity_check(tmp / "nope.docx")
    check("C12 缺失文件报不存在", missing["ok"] is False and missing["exists"] is False, str(missing))

    try:
        office.detect_kind(tmp / "x.txt")
    except ValueError:
        check("C12 不支持的扩展名明确报错", True)
    else:
        check("C12 不支持的扩展名明确报错", False, "accepted .txt")

    result = office.batch([good, bad, tmp / "nope.docx"], operation="check")
    check("C12 批量体检统计", result["total"] == 3 and result["ok"] == 1, str(result["ok"]))
    check("C12 批量中单项失败不中断", len(result["results"]) == 3, str(len(result["results"])))


def test_dependency_gate() -> None:
    """缺依赖时必须抛 BackendUnavailable 且带安装命令。"""
    import ksk_platform.office as mod
    original = mod._try

    def fake(name: str):
        return None if name == "docx" else original(name)

    mod._try = fake
    try:
        try:
            mod.read_docx("/tmp/whatever.docx")
        except mod.BackendUnavailable as exc:
            check("C12 缺依赖抛 BackendUnavailable", "pip install" in str(exc), str(exc))
        else:
            check("C12 缺依赖抛 BackendUnavailable", False, "silently passed")
    finally:
        mod._try = original


def main() -> int:
    test_availability()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        test_docx(tmp)
        test_xlsx(tmp)
        test_pptx(tmp)
        test_pdf(tmp)
        test_integrity_and_batch(tmp)
        test_dependency_gate()
    print(f"\nPASS test_ksk_office: {len(CHECKS)} checks (docx/xlsx/pptx/pdf/integrity/batch/gate)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
