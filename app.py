import streamlit as st
import pdfplumber
import fitz  # PyMuPDF
import pandas as pd
import re
import io
import os
import glob
import urllib.request
from PIL import Image, ImageDraw, ImageFont

# ── Locate a CJK-capable TTF/TTC font ───────────────────────────────────────
@st.cache_resource(show_spinner="加载字体中…")
def get_cjk_font_path() -> str:
    # 0) Font bundled in the repo next to this file — most reliable on
    #    Streamlit Cloud (no apt / packages.txt, no network download needed).
    here = os.path.dirname(os.path.abspath(__file__))
    bundled = os.path.join(here, "NotoSansSC-Regular.otf")
    if os.path.exists(bundled):
        return bundled
    # 1) macOS local dev
    for p in ["/Library/Fonts/Arial Unicode.ttf",
               "/System/Library/Fonts/STHeiti Medium.ttc"]:
        if os.path.exists(p):
            return p
    # 2) Linux system font (only if fonts-noto-cjk happens to be installed)
    hits = glob.glob("/usr/share/fonts/**/Noto*CJK*.ttc", recursive=True)
    if hits:
        return hits[0]
    hits = glob.glob("/usr/share/fonts/**/Noto*CJK*.otf", recursive=True)
    if hits:
        return hits[0]
    # 3) Last resort: download a subset (GitHub redirects to notofonts org)
    dest = "/tmp/NotoSansSC.otf"
    if not os.path.exists(dest):
        urllib.request.urlretrieve(
            "https://github.com/googlefonts/noto-cjk/raw/main"
            "/Sans/SubsetOTF/SC/NotoSansSC-Regular.otf", dest)
    return dest


CJK_FONT_PATH = get_cjk_font_path()

YELLOW = (255, 243, 51)     # 赠品（三项全对上 → 喷黄）
ORANGE = (255, 178, 90)     # 未喷黄、需要人工核对的提醒


def _font(px: int):
    try:
        return ImageFont.truetype(CJK_FONT_PATH, max(1, px))
    except Exception:
        return ImageFont.load_default()


def _wrap(text: str, font, max_px: float) -> list[str]:
    """按像素宽度折行（中英混排，逐字符贪心，优先在空格处断）。"""
    out, cur = [], ""
    for ch in text:
        trial = cur + ch
        if font.getlength(trial) <= max_px or not cur:
            cur = trial
            continue
        cut = cur.rfind(" ")
        if cut > len(cur) * 0.5:
            out.append(cur[:cut])
            cur = cur[cut + 1:] + ch
        else:
            out.append(cur)
            cur = ch
    if cur:
        out.append(cur)
    return out


DPI_SCALE = 150 / 72          # 1 pt → px


def layout_block(items, width_pt, font_pt):
    """items = [(text, rgb)] → [(visual_line, rgb)] after wrapping."""
    font = _font(int(font_pt * DPI_SCALE))
    pad = 3 * DPI_SCALE
    max_px = width_pt * DPI_SCALE - pad * 2
    vis = []
    for text, color in items:
        for ln in _wrap(text, font, max_px):
            vis.append((ln, color))
    return vis


def render_block(vis, width_pt, line_h_pt, font_pt) -> bytes:
    line_px = max(1, int(line_h_pt * DPI_SCALE))
    pad = int(3 * DPI_SCALE)
    img_w = int(width_pt * DPI_SCALE)
    img_h = len(vis) * line_px + pad * 2
    img = Image.new("RGB", (img_w, img_h), vis[0][1] if vis else YELLOW)
    draw = ImageDraw.Draw(img)
    font = _font(int(font_pt * DPI_SCALE))
    for j, (ln, color) in enumerate(vis):
        y0 = pad + j * line_px
        # 每行按自己的颜色铺底（黄=已喷赠品，橙=请核对）
        draw.rectangle([0, y0 - (pad if j == 0 else 0), img_w,
                        y0 + line_px + (pad if j == len(vis) - 1 else 0)], fill=color)
        draw.text((pad, y0), ln, font=font, fill=(13, 13, 13))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def blank_area(pl_page):
    """(stamp_y, available_h, footer_y)：页面内容下方还剩多少空白。"""
    words = pl_page.extract_words()
    footer_y = pl_page.height - 28
    content = [w for w in words if w["bottom"] < footer_y - 4]
    last_bottom = max((w["bottom"] for w in content), default=160)
    stamp_y = last_bottom + 4
    return stamp_y, footer_y - stamp_y - 4, footer_y


def stamp_block(fitz_page, pl_page, items):
    """把 items（黄色赠品行 + 橙色核对行）贴到页面内容下方的空白处。"""
    pw = pl_page.width
    stamp_y, available_h, footer_y = blank_area(pl_page)
    MARGIN = 6
    width_pt = pw - MARGIN * 2

    for line_h in (20, 18, 16, 14, 12, 11, 10, 9, 8):
        font_pt = line_h * 0.72
        vis = layout_block(items, width_pt, font_pt)
        if len(vis) * line_h + 6 <= available_h:
            break
    box_h = len(vis) * line_h + 6
    if box_h > available_h:                 # 实在放不下：往上盖住一点内容，也别出页面
        stamp_y = max(0, footer_y - 4 - box_h)
    png = render_block(vis, width_pt, line_h, font_pt)
    fitz_page.insert_image(fitz.Rect(MARGIN, stamp_y, pw - MARGIN, stamp_y + box_h),
                           stream=png)


# ── 规范化工具 ──────────────────────────────────────────────────────────────
def norm_t4(s: str) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", str(s)).upper()
    if s.isdigit() and len(s) < 4:
        s = s.zfill(4)
    return s[-4:] if s else ""


def norm_handle(s: str) -> str:
    return re.sub(r"\s+", "", str(s)).lstrip("@").lower()


def short_id(oid: str) -> str:
    return "…" + oid[-6:] if len(oid) > 6 else oid


st.set_page_config(page_title="Packing Slip B4 Annotator", layout="centered")
st.title("📦 Packing Slip B4 Annotator")
st.markdown(
    "上传 Packing Slip PDF 和 B4 赠品 CSV。\n\n"
    "**喷黄规则：Tracking 后四位 + 顾客 Handle + Order ID 三项全部一致才喷黄。** "
    "只要有一项对不上就不喷，并在下方「需要核对」清单里写明哪一项对不上；"
    "对应的 slip 页上会贴一条橙色「未喷黄·请核对」提醒。"
)

col1, col2 = st.columns(2)
with col1:
    pdf_file = st.file_uploader("上传 Packing Slip PDF", type="pdf")
with col2:
    csv_file = st.file_uploader("上传 B4 赠品 CSV", type="csv")

if not (pdf_file and csv_file):
    st.info("请上传 PDF 和 CSV 文件后开始处理。")
    st.stop()

# ── Parse CSV ──────────────────────────────────────────────────────────────
df = pd.read_csv(csv_file, dtype=str).fillna("")
df.columns = [c.lstrip("﻿").strip() for c in df.columns]


def find_col(*keys, required=True):
    for c in df.columns:
        if any(k.lower() in c.lower() for k in keys):
            return c
    if required:
        st.error(f"B4 表里找不到列：{' / '.join(keys)}。现有列：{list(df.columns)}")
        st.stop()
    return None


COL_OID = find_col("Order ID")
COL_T4 = find_col("Tracking")
COL_H = find_col("Handle")
COL_STYLE = find_col("款式 + 库位", "款式+库位")
COL_SIZE = find_col("尺码", "size", required=False)
COL_NOTE = find_col("备注", required=False)

df = df[(df[COL_OID].str.strip() != "") | (df[COL_T4].str.strip() != "")
        | (df[COL_H].str.strip() != "")].reset_index(drop=True)

# 同一条记录被 Lark 导出两遍 → 去掉；但备注不同的（如「2 个 freebie 都要同一款」）保留
dedup_cols = [COL_T4, COL_OID, COL_H, COL_STYLE] + ([COL_NOTE] if COL_NOTE else [])
df = df.drop_duplicates(subset=dedup_cols).reset_index(drop=True)

df["_t4"] = df[COL_T4].apply(norm_t4)
df["_h"] = df[COL_H].apply(norm_handle)
df["_oids"] = df[COL_OID].apply(
    lambda x: {o.strip() for o in re.split(r"[\s,，]+", x) if o.strip()})


def gift_lines_of(r) -> list[str]:
    size = r.get(COL_SIZE, "").strip() if COL_SIZE else ""
    out = []
    for part in r.get(COL_STYLE, "").split(","):
        part = part.strip()
        if part:
            out.append(f"{part}  {size}".strip())
    return out


# ── Parse PDF pages ─────────────────────────────────────────────────────────
pdf_bytes = pdf_file.read()


def extract_page_meta(text: str):
    """Return (order_id, tracking_last4, buyer_handle) from slip page text.

    Tracking 号可能带字母（如 1LSD96I001O7IFY），也可能折行（最后 1–2 位掉到下一行），
    所以：标签后的字母数字 + 后续纯数字行拼起来，再取真正的后四位。
    """
    order_id = tracking_last4 = buyer = None
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "Order ID:" in line and order_id is None:
            m = re.search(r"Order ID:\s*(\d+)", line)
            if m:
                order_id = m.group(1)
        if "Tracking number:" in line:
            chars = re.sub(r"[^0-9A-Za-z]", "", line.split("Tracking number:", 1)[1])
            j = i + 1
            while j < len(lines) and re.fullmatch(r"\d+", lines[j].strip()):
                chars += lines[j].strip()
                j += 1
            if len(chars) >= 4:
                tracking_last4 = chars[-4:].upper()
        if "Buyer ID:" in line and buyer is None:
            buyer = line.split("Buyer ID:", 1)[1].strip()
    return order_id, tracking_last4, buyer


def find_qty_highlight_rects(page):
    """Product rows whose Qty != 1 → list of fitz.Rect."""
    words = page.extract_words()
    if not words:
        return []
    page_width = page.width
    qty_header = next((w for w in words if w["text"] == "Qty" and w["top"] < 100), None)
    if qty_header is None:
        return []
    qty_col_x = qty_header["x0"]
    qty_total = next(
        (w for w in words if w["text"] == "Qty" and w["top"] > qty_header["top"] + 5), None)
    qty_total_top = qty_total["top"] if qty_total else page.height
    table_words = [w for w in words
                   if qty_header["top"] + 2 < w["top"] < qty_total_top - 2]
    qty_words = [w for w in table_words
                 if w["x0"] >= qty_col_x - 10 and re.fullmatch(r"\d+", w["text"])]
    rects = []
    for i, qw in enumerate(qty_words):
        if qw["text"] == "1":
            continue
        row_bottom = qty_words[i + 1]["top"] if i + 1 < len(qty_words) else qty_total_top
        rects.append(fitz.Rect(0, qw["top"] - 1, page_width, row_bottom - 1))
    return rects


# ── Match & annotate ────────────────────────────────────────────────────────
with st.spinner("正在匹配并标注..."):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    highlighted_qty = 0
    qty_pages = set()

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as plumber_pdf:
        pl_pages = list(plumber_pdf.pages)

        # Pass 1: Qty != 1 红框（每页都看）
        for page_idx, pl_page in enumerate(pl_pages):
            rects = find_qty_highlight_rects(pl_page)
            if rects:
                qty_pages.add(page_idx)
            for rect in rects:
                highlighted_qty += 1
                ann = doc[page_idx].add_rect_annot(rect)
                ann.set_colors(stroke=(1, 0.2, 0.2), fill=(1, 0.85, 0.85))
                ann.set_border(width=1.5)
                ann.set_opacity(0.6)
                ann.update()

        # 按订单归组：一单多页时，后续页没有 tracking，继承第一页的
        orders = {}            # oid -> dict(pages, t4, buyer)
        for page_idx, pl_page in enumerate(pl_pages):
            oid, t4, buyer = extract_page_meta(pl_page.extract_text() or "")
            if not oid:
                continue
            o = orders.setdefault(oid, {"oid": oid, "pages": [], "t4": "", "buyer": "",
                                        "stamp_page": page_idx})
            o["pages"].append(page_idx)
            if t4 and not o["t4"]:
                o["t4"] = t4
            if buyer and not o["buyer"]:
                o["buyer"] = buyer

        # 一单多页时，标签贴在空白最多的那页（第一页常被商品占满）
        for o in orders.values():
            if len(o["pages"]) > 1:
                o["stamp_page"] = max(o["pages"], key=lambda p: blank_area(pl_pages[p])[1])

        def pages_str(o):
            return "、".join(str(p + 1) for p in o["pages"])

        page_items = {}        # page_idx -> [(text, color)]
        report = []

        for i, r in df.iterrows():
            gifts = gift_lines_of(r)
            gift_txt = "；".join(gifts) if gifts else "（B4 表款式为空）"
            note = r.get(COL_NOTE, "").strip() if COL_NOTE else ""
            full, strong, weak = [], [], []
            for o in orders.values():
                k_t = bool(r["_t4"]) and o["t4"] == r["_t4"]
                k_h = bool(r["_h"]) and norm_handle(o["buyer"]) == r["_h"]
                k_o = o["oid"] in r["_oids"]
                n = k_t + k_h + k_o
                if n == 3:
                    full.append(o)
                elif k_o or n == 2:
                    strong.append((o, k_t, k_h, k_o))
                elif n == 1:
                    weak.append((o, k_t, k_h, k_o))

            def diff_txt(o, k_t, k_h, k_o):
                bad = []
                if not k_t:
                    bad.append(f"Tracking后四位不一致（表={r[COL_T4].strip() or '空'}｜slip={o['t4'] or '读不到'}）")
                if not k_h:
                    bad.append(f"Handle不一致（表={r[COL_H].strip() or '空'}｜slip={o['buyer'] or '读不到'}）")
                if not k_o:
                    bad.append(f"Order ID不一致（表={'/'.join(sorted(r['_oids'])) or '空'}｜slip={o['oid']}）")
                return f"slip第{pages_str(o)}页：" + "，".join(bad)

            rec = {
                "状态": "", "slip页码": "", "需要核对的地方": "",
                "B4 Order ID": " / ".join(sorted(r["_oids"])),
                "B4 Tracking后四位": r[COL_T4].strip(),
                "B4 Handle": r[COL_H].strip(),
                "赠品(款式+库位 尺码)": gift_txt,
                "备注": note,
            }

            if full:
                o = full[0]
                rec["slip页码"] = pages_str(o)
                if gifts:
                    rec["状态"] = "✅ 已标注（喷黄）"
                    page_items.setdefault(o["stamp_page"], []).extend(
                        (g, YELLOW) for g in gifts)
                else:
                    rec["状态"] = "⚠️ 未标注 · 需核对"
                    rec["需要核对的地方"] = "三项都对上，但 B4 表「款式 + 库位」是空的" + (f"（备注：{note}）" if note else "")
                    page_items.setdefault(o["stamp_page"], []).append(
                        ("未喷黄·请核对：B4表有这单但款式为空" + (f"｜备注：{note}" if note else ""), ORANGE))
                if len(full) > 1:
                    rec["需要核对的地方"] += ("；" if rec["需要核对的地方"] else "") + \
                        "另有 slip 第" + "、".join(pages_str(x) for x in full[1:]) + "页也三项一致，只喷了第一张"
            elif strong:
                rec["状态"] = "⚠️ 未标注 · 需核对"
                rec["slip页码"] = "、".join(pages_str(o) for o, *_ in strong)
                rec["需要核对的地方"] = "；".join(diff_txt(*s) for s in strong)
                for o, k_t, k_h, k_o in strong:
                    bad = [n for n, ok in (("Tracking尾号", k_t), ("Handle", k_h), ("Order ID", k_o)) if not ok]
                    page_items.setdefault(o["stamp_page"], []).append((
                        f"未喷黄·请核对B4表（{'、'.join(bad)}不一致，表{short_id(sorted(r['_oids'])[0]) if r['_oids'] else ''}）：{gift_txt}",
                        ORANGE))
            elif weak:
                rec["状态"] = "ℹ️ 未标注 · 只有一项相同（判定为别的包裹）"
                rec["slip页码"] = "、".join(pages_str(o) for o, *_ in weak)
                rec["需要核对的地方"] = "；".join(diff_txt(*w) for w in weak)
            else:
                rec["状态"] = "➖ 本批 slip 里没有这单"
            report.append(rec)

        # 贴标签（黄色赠品在前，橙色提醒在后）
        for page_idx, items in page_items.items():
            items = sorted(items, key=lambda x: x[1] != YELLOW)
            stamp_block(doc[page_idx], pl_pages[page_idx], items)

    output = io.BytesIO()
    doc.save(output)
    doc.close()

rep = pd.DataFrame(report)
n_ok = (rep["状态"].str.startswith("✅")).sum() if len(rep) else 0
n_chk = (rep["状态"].str.startswith("⚠️")).sum() if len(rep) else 0
n_info = (rep["状态"].str.startswith("ℹ️")).sum() if len(rep) else 0
n_none = (rep["状态"].str.startswith("➖")).sum() if len(rep) else 0

# ── Results ─────────────────────────────────────────────────────────────────
st.success(f"✅ 完成！slip 共 {len(pl_pages)} 页 / {len(orders)} 单；B4 表 {len(rep)} 条记录。")
m1, m2, m3, m4 = st.columns(4)
m1.metric("已标注（喷黄）", int(n_ok))
m2.metric("⚠️ 需核对（未喷）", int(n_chk))
m3.metric("只一项相同", int(n_info))
m4.metric("本批没有", int(n_none))
if highlighted_qty:
    st.caption(f"另有 {highlighted_qty} 处商品数量 > 1 已画红框提醒。")

c1, c2 = st.columns(2)
c1.download_button("⬇️ 下载标注后的 PDF", data=output.getvalue(),
                   file_name="packing_slip_annotated.pdf", mime="application/pdf")
c2.download_button("⬇️ 下载核对清单 CSV", data=rep.to_csv(index=False).encode("utf-8-sig"),
                   file_name="B4_核对清单.csv", mime="text/csv")

show_cols = ["状态", "slip页码", "需要核对的地方", "B4 Handle", "B4 Tracking后四位",
             "B4 Order ID", "赠品(款式+库位 尺码)", "备注"]

st.markdown("---")
st.subheader(f"⚠️ 需要核对（程序未标注）：{n_chk} 条")
if n_chk:
    st.caption("这些赠品有一项或两项跟 slip 对不上，程序**没有喷黄**，slip 对应页贴了橙色提醒。"
               "请对照「需要核对的地方」确认后手动放赠品 / 改 Lark。")
    st.dataframe(rep[rep["状态"].str.startswith("⚠️")][show_cols],
                 hide_index=True, use_container_width=True)
else:
    st.caption("没有需要核对的。")

st.subheader(f"✅ 程序已标注（喷黄）：{n_ok} 条")
st.dataframe(rep[rep["状态"].str.startswith("✅")][show_cols],
             hide_index=True, use_container_width=True)

with st.expander(f"ℹ️ 只有一项相同、判定为别的包裹（未标注）：{n_info} 条"):
    st.caption("比如只是 tracking 后四位撞号、或同一个客人的另一个包裹。一般不用管，有疑问再看。")
    st.dataframe(rep[rep["状态"].str.startswith("ℹ️")][show_cols],
                 hide_index=True, use_container_width=True)

with st.expander(f"➖ B4 表里有、但本批 slip 里没有的：{n_none} 条（多半是之前批次的记录）"):
    st.dataframe(rep[rep["状态"].str.startswith("➖")][show_cols],
                 hide_index=True, use_container_width=True)

# ── Page Previews ────────────────────────────────────────────────────────────
if page_items:
    st.markdown("---")
    st.subheader(f"📄 已贴标签的页面预览（共 {len(page_items)} 页）")
    doc2 = fitz.open(stream=output.getvalue(), filetype="pdf")
    for page_idx in sorted(page_items):
        items = page_items[page_idx]
        has_warn = any(c == ORANGE for _, c in items)
        tags = []
        if any(c == YELLOW for _, c in items):
            tags.append("🎁 已喷黄")
        if has_warn:
            tags.append("⚠️ 需核对")
        if page_idx in qty_pages:
            tags.append("🔴 数量>1")
        oid = next((o["oid"] for o in orders.values() if page_idx in o["pages"]), "")
        with st.expander(f"第 {page_idx + 1} 页　Order {oid}　{'　'.join(tags)}",
                         expanded=has_warn):
            for text, color in items:
                (st.warning if color == ORANGE else st.markdown)(
                    text if color == ORANGE else f"🎁 {text}")
            pix = doc2[page_idx].get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
            st.image(pix.tobytes("png"), use_container_width=True)
    doc2.close()
