#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
BioShock: Legacy Collection - Oprava herných fontov (.swf + .swf.gsc) pre SK + CZ diakritiku
Autor nástroja: Flego

Princíp:
- GameSWF v BioShock Remastered / Legacy Edition vyžaduje zhodu medzi SWF tagmi DefineFont2
  (Tag 48) a prislúchajúcou binárnou textúrovou cache `*.swf.gsc` (`gsc\x04`).
- Existujúce 512x512 atlasové stránky `0..ntex-1` sa ponechávajú nedotknuté. Všetky chýbajúce
  alebo opravené glyfy sa zabalia na nové 512x512 8-bitové stránky pripojené na koniec `.gsc`.
- Plná podpora 40 znakov slovenskej a českej abecedy:
  `áäčďéěíĺľňóôŕřšťúůýžÁÄČĎÉĚÍĹĽŇÓÔŔŘŠŤÚŮÝŽ` (+ typografické znaky `„“”–—…`, ak sú v donor fonte).
- Pre dekoratívny font `Anastasia` a `LHF Bell Boy` sa chýbajúce znaky skladajú natívne
  priamo z vlastných písmen a znamienok daného fontu (bez miešania cudzích písiem).
- Pri zmene indexov glyfov v `CodeTable` sa automaticky premapujú aj statické texty
  `DefineText` / `DefineText2` (tagy 11 / 33) a tabuľka glyfov v `*.swf.gsc`.
"""

from __future__ import annotations

from dataclasses import dataclass
import pathlib
import struct
from typing import Dict, List, Optional, Sequence, Tuple

SK_CZ_CHARS = "áäčďéěíĺľňóôŕřšťúůýžÁÄČĎÉĚÍĹĽŇÓÔŔŘŠŤÚŮÝŽ"
EXTRA_PUNCT = "„“”–—…"
TARGET_CHARS = SK_CZ_CHARS + EXTRA_PUNCT
SK_CZ_CODE_SET = {ord(c) for c in SK_CZ_CHARS}

GSC_MAGIC = b"gsc\x04"
ATLAS_W = 512
ATLAS_H = 512
GUTTER_PX = 1
GLYPH_PAD_PX = 3
DEFAULT_NOMINAL_SIZE = 64


# ---------------------------------------------------------------------------
# Bitové a SWF pomocné funkcie (FWS + RECT + MATRIX)
# ---------------------------------------------------------------------------

def read_bit_rect(buf: bytes, byte_off: int) -> Tuple[Tuple[int, int, int, int], int]:
    bp = byte_off * 8

    def gb(n: int) -> int:
        nonlocal bp
        v = 0
        for _ in range(n):
            v = (v << 1) | ((buf[bp >> 3] >> (7 - (bp & 7))) & 1)
            bp += 1
        return v

    nb = gb(5)
    vals: List[int] = []
    for _ in range(4):
        v = gb(nb)
        if nb and (v & (1 << (nb - 1))):
            v -= 1 << nb
        vals.append(v)
    return (vals[0], vals[1], vals[2], vals[3]), (bp + 7) // 8


def skip_matrix(buf: bytes, byte_off: int) -> int:
    bp = byte_off * 8

    def gb(n: int) -> int:
        nonlocal bp
        v = 0
        for _ in range(n):
            v = (v << 1) | ((buf[bp >> 3] >> (7 - (bp & 7))) & 1)
            bp += 1
        return v

    if gb(1):  # HasScale
        nb = gb(5)
        gb(nb)
        gb(nb)
    if gb(1):  # HasRotate
        nb = gb(5)
        gb(nb)
        gb(nb)
    nb = gb(5)
    gb(nb)
    gb(nb)  # Translate
    return (bp + 7) // 8


@dataclass
class SwfTag:
    tag_type: int
    payload: bytes
    force_long: bool = False


@dataclass
class SwfFont2:
    font_id: int
    flags: int
    lang_code: int
    name_bytes: bytes
    name: str
    shapes: List[bytes]
    codes: List[int]
    ascent: int = 0
    descent: int = 0
    leading: int = 0
    advances: List[int] = None  # type: ignore[assignment]
    bounds_raw: List[bytes] = None  # type: ignore[assignment]
    kerning_raw: bytes = b""

    def __post_init__(self) -> None:
        if self.advances is None:
            self.advances = []
        if self.bounds_raw is None:
            self.bounds_raw = []

    @property
    def has_layout(self) -> bool:
        return bool(self.flags & 0x80)

    @property
    def is_bold(self) -> bool:
        return bool(self.flags & 0x01)

    @property
    def is_italic(self) -> bool:
        return bool(self.flags & 0x02)


def parse_swf(path: pathlib.Path) -> Tuple[bytes, int, bytes, List[SwfTag]]:
    data = path.read_bytes()
    sig = data[:3]
    if sig != b"FWS":
        raise ValueError(f"Nepodporovaná SWF signatúra v {path.name}: {sig!r}")
    version = data[3]
    body = data[8:]
    _, off = read_bit_rect(body, 0)
    off += 4  # FrameRate (2) + FrameCount (2)
    movie_hdr = body[:off]
    tags: List[SwfTag] = []
    while off + 2 <= len(body):
        (tc,) = struct.unpack_from("<H", body, off)
        off += 2
        tt = tc >> 6
        tl = tc & 0x3F
        is_long = tl == 0x3F
        if is_long:
            (tl,) = struct.unpack_from("<I", body, off)
            off += 4
        payload = body[off : off + tl]
        off += tl
        tags.append(SwfTag(tt, payload, force_long=is_long))
        if tt == 0:
            break
    return sig, version, movie_hdr, tags


def write_swf(sig: bytes, version: int, movie_hdr: bytes, tags: Sequence[SwfTag]) -> bytes:
    body = bytearray(movie_hdr)
    for t in tags:
        tl = len(t.payload)
        if tl < 0x3F and not t.force_long:
            body.extend(struct.pack("<H", (t.tag_type << 6) | tl))
        else:
            body.extend(struct.pack("<HI", (t.tag_type << 6) | 0x3F, tl))
        body.extend(t.payload)
    total_len = 8 + len(body)
    return sig + bytes([version]) + struct.pack("<I", total_len) + bytes(body)


def parse_definefont2(payload: bytes) -> SwfFont2:
    (fid,) = struct.unpack_from("<H", payload, 0)
    flags = payload[2]
    lang = payload[3]
    nlen = payload[4]
    name_bytes = payload[5 : 5 + nlen]
    name = name_bytes.decode("latin1", errors="replace").rstrip("\x00")
    p = 5 + nlen
    (ng,) = struct.unpack_from("<H", payload, p)
    p += 2

    has_layout = bool(flags & 0x80)
    wide_off = bool(flags & 0x08)
    wide_code = bool(flags & 0x04)

    if ng == 0:
        kerning_raw = payload[p:]
        return SwfFont2(
            font_id=fid,
            flags=flags,
            lang_code=lang,
            name_bytes=name_bytes,
            name=name,
            shapes=[],
            codes=[],
            advances=[],
            bounds_raw=[],
            kerning_raw=kerning_raw,
        )

    step = 4 if wide_off else 2
    fmt = "<I" if wide_off else "<H"
    offsets = [struct.unpack_from(fmt, payload, p + i * step)[0] for i in range(ng + 1)]
    shapes = [payload[p + offsets[i] : p + offsets[i + 1]] for i in range(ng)]
    ct_off = p + offsets[ng]
    if wide_code:
        codes = [struct.unpack_from("<H", payload, ct_off + i * 2)[0] for i in range(ng)]
        pos = ct_off + ng * 2
    else:
        codes = [payload[ct_off + i] for i in range(ng)]
        pos = ct_off + ng

    if not has_layout:
        return SwfFont2(
            font_id=fid,
            flags=flags,
            lang_code=lang,
            name_bytes=name_bytes,
            name=name,
            shapes=shapes,
            codes=codes,
        )

    ascent, descent, leading = struct.unpack_from("<hhh", payload, pos)
    pos += 6
    advances = list(struct.unpack_from(f"<{ng}h", payload, pos))
    pos += ng * 2
    bounds_raw: List[bytes] = []
    for _ in range(ng):
        _, next_pos = read_bit_rect(payload, pos)
        bounds_raw.append(payload[pos:next_pos])
        pos = next_pos
    kerning_raw = payload[pos:]
    return SwfFont2(
        font_id=fid,
        flags=flags,
        lang_code=lang,
        name_bytes=name_bytes,
        name=name,
        shapes=shapes,
        codes=codes,
        ascent=ascent,
        descent=descent,
        leading=leading,
        advances=advances,
        bounds_raw=bounds_raw,
        kerning_raw=kerning_raw,
    )


def write_definefont2(font: SwfFont2) -> bytes:
    out = bytearray()
    flags = font.flags | 0x04  # WideCodes vždy zapnuté pre Unicode >= 256
    ng = len(font.codes)
    if ng == 0:
        out.extend(struct.pack("<HBBB", font.font_id, flags, font.lang_code, len(font.name_bytes)))
        out.extend(font.name_bytes)
        out.extend(struct.pack("<H", 0))
        out.extend(font.kerning_raw)
        return bytes(out)

    # Najprv skús 16-bitové offsety; ak pretečú 64 KB, prepni na WideOffsets (32-bit)
    total_shapes_size = sum(len(s) for s in font.shapes)
    use_wide_off = bool(flags & 0x08) or ((ng + 1) * 2 + total_shapes_size >= 0xFFFF)
    if use_wide_off:
        flags |= 0x08
    else:
        flags &= ~0x08

    out.extend(struct.pack("<HBBB", font.font_id, flags, font.lang_code, len(font.name_bytes)))
    out.extend(font.name_bytes)
    out.extend(struct.pack("<H", ng))

    step = 4 if use_wide_off else 2
    fmt = "<I" if use_wide_off else "<H"
    cur_rel = (ng + 1) * step
    for sh in font.shapes:
        out.extend(struct.pack(fmt, cur_rel))
        cur_rel += len(sh)
    out.extend(struct.pack(fmt, cur_rel))  # CodeTableOffset

    for sh in font.shapes:
        out.extend(sh)
    for c in font.codes:
        out.extend(struct.pack("<H", c))

    if font.has_layout:
        out.extend(struct.pack("<hhh", font.ascent, font.descent, font.leading))
        out.extend(struct.pack(f"<{ng}h", *font.advances))
        for br in font.bounds_raw:
            out.extend(br)
        # Ak pôvodný kerning mal 1-bajtové kódy, ale v praxi všetkých 97 fontov už má WideCodes=True
        out.extend(font.kerning_raw if font.kerning_raw else b"\x00\x00")
    return bytes(out)


def remap_definetext_tag(
    tag_type: int,
    payload: bytes,
    font_index_maps: Dict[int, Dict[int, int]],
) -> Tuple[bytes, bool]:
    """Premapuje indexy glyfov v statických tagoch DefineText (11) a DefineText2 (33)."""
    if not font_index_maps:
        return payload, False
    p = 2  # CharacterID
    _, p = read_bit_rect(payload, p)
    p = skip_matrix(payload, p)
    header = payload[:p]
    gbits = payload[p]
    abits = payload[p + 1]
    p += 2

    records: List[Tuple] = []
    cur_fid: Optional[int] = None
    any_remapped = False
    max_gidx = 0

    while p < len(payload):
        b = payload[p]
        p += 1
        if b == 0:
            break
        if b & 0x80:
            fid = color = xoff = yoff = th = None
            if b & 0x08:
                (fid,) = struct.unpack_from("<H", payload, p)
                p += 2
                cur_fid = fid
            if b & 0x04:
                csz = 4 if tag_type == 33 else 3
                color = payload[p : p + csz]
                p += csz
            if b & 0x01:
                (xoff,) = struct.unpack_from("<h", payload, p)
                p += 2
            if b & 0x02:
                (yoff,) = struct.unpack_from("<h", payload, p)
                p += 2
            if b & 0x08:
                (th,) = struct.unpack_from("<H", payload, p)
                p += 2
            records.append(("style", b, fid, color, xoff, yoff, th))
        else:
            gcount = b & 0x7F
            bp = p * 8

            def gb(n: int) -> int:
                nonlocal bp
                v = 0
                for _ in range(n):
                    v = (v << 1) | ((payload[bp >> 3] >> (7 - (bp & 7))) & 1)
                    bp += 1
                return v

            def gbs(n: int) -> int:
                v = gb(n)
                if n and (v & (1 << (n - 1))):
                    v -= 1 << n
                return v

            entries: List[Tuple[int, int]] = []
            fmap = font_index_maps.get(cur_fid) if cur_fid is not None else None
            for _ in range(gcount):
                gi = gb(gbits)
                adv = gbs(abits)
                if fmap is not None and gi in fmap:
                    new_gi = fmap[gi]
                    if new_gi != gi:
                        any_remapped = True
                    gi = new_gi
                if gi > max_gidx:
                    max_gidx = gi
                entries.append((gi, adv))
            p = (bp + 7) // 8
            records.append(("glyph", entries))

    if not any_remapped:
        return payload, False

    new_gbits = max(gbits, max_gidx.bit_length())
    out = bytearray(header)
    out.append(new_gbits)
    out.append(abits)
    for rec in records:
        if rec[0] == "style":
            _, b, fid, color, xoff, yoff, th = rec
            out.append(b)
            if b & 0x08:
                out.extend(struct.pack("<H", fid))
            if b & 0x04:
                out.extend(color)
            if b & 0x01:
                out.extend(struct.pack("<h", xoff))
            if b & 0x02:
                out.extend(struct.pack("<h", yoff))
            if b & 0x08:
                out.extend(struct.pack("<H", th))
        else:
            _, entries = rec
            out.append(len(entries))
            acc = 0
            nbits = 0

            def put(v: int, n: int) -> None:
                nonlocal acc, nbits
                if n == 0:
                    return
                acc = (acc << n) | (v & ((1 << n) - 1))
                nbits += n
                while nbits >= 8:
                    nbits -= 8
                    out.append((acc >> nbits) & 0xFF)
                    acc &= (1 << nbits) - 1

            for gi, adv in entries:
                put(gi, new_gbits)
                put(adv, abits)
            if nbits > 0:
                out.append((acc << (8 - nbits)) & 0xFF)
    out.append(0)
    return bytes(out), True


# ---------------------------------------------------------------------------
# Presný kodek .swf.gsc (gsc\x04) + atlasový ShelfPacker
# ---------------------------------------------------------------------------

@dataclass
class GscGlyph:
    glyph_idx: int
    tex_idx: int
    u0: float
    v0: float
    u1: float
    v1: float
    ox: float
    oy: float


@dataclass
class GscFont:
    name: str
    flags: int
    nominal_size: int
    glyphs: List[GscGlyph]


@dataclass
class GscFile:
    textures: List[Tuple[int, int, bytes]]
    fonts: List[GscFont]
    tail: bytes


@dataclass
class GlyphBitmap:
    w: int
    h: int
    pixels: bytes  # len == w * h (8-bit grayscale alpha)
    rel_ox: float
    rel_oy: float


@dataclass
class DonorGlyph:
    shape: bytes
    advance: int
    bound_raw: bytes
    bitmap: Optional[GlyphBitmap]


def parse_gsc(path: pathlib.Path) -> GscFile:
    buf = path.read_bytes()
    if buf[:4] != GSC_MAGIC:
        raise ValueError(f"Neznáma hlavička .gsc v {path.name}: {buf[:4]!r}")
    off = 4
    (ntex,) = struct.unpack_from("<H", buf, off)
    off += 2
    textures: List[Tuple[int, int, bytes]] = []
    for _ in range(ntex):
        w, h = struct.unpack_from("<HH", buf, off)
        off += 4
        pixels = buf[off : off + w * h]
        off += w * h
        textures.append((w, h, pixels))
    (nfonts,) = struct.unpack_from("<H", buf, off)
    off += 2
    fonts: List[GscFont] = []
    for _ in range(nfonts):
        z = buf.index(0, off)
        fname = buf[off:z].decode("latin1", errors="replace")
        off = z + 1
        flags, nominal_sz, ng = struct.unpack_from("<HHI", buf, off)
        off += 8
        glyphs: List[GscGlyph] = []
        for _ in range(ng):
            gi, ti, u0, v0, u1, v1, ox, oy = struct.unpack_from("<IH6f", buf, off)
            off += 30
            glyphs.append(GscGlyph(gi, ti, u0, v0, u1, v1, ox, oy))
        fonts.append(GscFont(fname, flags, nominal_sz, glyphs))
    tail = buf[off:]
    return GscFile(textures=textures, fonts=fonts, tail=tail)


def write_gsc(gsc: GscFile) -> bytes:
    out = bytearray(GSC_MAGIC)
    out.extend(struct.pack("<H", len(gsc.textures)))
    for w, h, pix in gsc.textures:
        out.extend(struct.pack("<HH", w, h))
        out.extend(pix)
    out.extend(struct.pack("<H", len(gsc.fonts)))
    for gf in gsc.fonts:
        out.extend(gf.name.encode("latin1"))
        out.append(0)
        out.extend(struct.pack("<HHI", gf.flags, gf.nominal_size, len(gf.glyphs)))
        for gl in gf.glyphs:
            out.extend(
                struct.pack(
                    "<IH6f",
                    gl.glyph_idx,
                    gl.tex_idx,
                    gl.u0,
                    gl.v0,
                    gl.u1,
                    gl.v1,
                    gl.ox,
                    gl.oy,
                )
            )
    out.extend(gsc.tail)
    return bytes(out)


def extract_glyph_bitmap(gsc: GscFile, gl: GscGlyph) -> GlyphBitmap:
    tw, th, raw = gsc.textures[gl.tex_idx]
    x0 = max(0, int(round(gl.u0 * tw)))
    y0 = max(0, int(round(gl.v0 * th)))
    x1 = min(tw, int(round(gl.u1 * tw)))
    y1 = min(th, int(round(gl.v1 * th)))
    bw = max(1, x1 - x0)
    bh = max(1, y1 - y0)
    rows = [raw[y * tw + x0 : y * tw + x1] for y in range(y0, y1)]
    pix = b"".join(rows)
    if len(pix) != bw * bh:
        pix = (pix + b"\x00" * (bw * bh))[: bw * bh]
    rel_ox = gl.ox * tw - x0
    rel_oy = gl.oy * th - y0
    return GlyphBitmap(w=bw, h=bh, pixels=pix, rel_ox=rel_ox, rel_oy=rel_oy)


class ShelfPacker:
    """Zabalí nové 8-bitové bitmapy glyfov do nových 512x512 stránok pridaných za pôvodné textúry."""

    def __init__(self, base_tex_count: int) -> None:
        self.base_tex_count = base_tex_count
        self.pages: List[bytearray] = []
        self.cur_x = GUTTER_PX
        self.cur_y = GUTTER_PX
        self.shelf_h = 0

    def _new_page(self) -> None:
        self.pages.append(bytearray(ATLAS_W * ATLAS_H))
        self.cur_x = GUTTER_PX
        self.cur_y = GUTTER_PX
        self.shelf_h = 0

    def add(self, glyph_idx: int, bmp: GlyphBitmap) -> GscGlyph:
        w, h = bmp.w, bmp.h
        if w + GUTTER_PX * 2 > ATLAS_W or h + GUTTER_PX * 2 > ATLAS_H:
            raise ValueError(f"Glyf ({w}x{h}) presahuje veľkosť 512x512 stránky")
        if not self.pages:
            self._new_page()
        if self.cur_x + w + GUTTER_PX > ATLAS_W:
            self.cur_x = GUTTER_PX
            self.cur_y += self.shelf_h + GUTTER_PX
            self.shelf_h = 0
        if self.cur_y + h + GUTTER_PX > ATLAS_H:
            self._new_page()

        x0 = self.cur_x
        y0 = self.cur_y
        page_buf = self.pages[-1]
        for row in range(h):
            src_off = row * w
            dst_off = (y0 + row) * ATLAS_W + x0
            page_buf[dst_off : dst_off + w] = bmp.pixels[src_off : src_off + w]

        self.cur_x += w + GUTTER_PX
        if h > self.shelf_h:
            self.shelf_h = h

        tex_idx = self.base_tex_count + len(self.pages) - 1
        return GscGlyph(
            glyph_idx=glyph_idx,
            tex_idx=tex_idx,
            u0=x0 / ATLAS_W,
            v0=y0 / ATLAS_H,
            u1=(x0 + w) / ATLAS_W,
            v1=(y0 + h) / ATLAS_H,
            ox=(x0 + bmp.rel_ox) / ATLAS_W,
            oy=(y0 + bmp.rel_oy) / ATLAS_H,
        )


# ---------------------------------------------------------------------------
# Operácie nad 8-bitovými bitmapami (kompozícia natívnej diakritiky)
# ---------------------------------------------------------------------------

def _ink_bbox(bmp: GlyphBitmap, threshold: int = 16) -> Tuple[int, int, int, int]:
    minx, miny, maxx, maxy = bmp.w, bmp.h, -1, -1
    pix = bmp.pixels
    for y in range(bmp.h):
        row_off = y * bmp.w
        for x in range(bmp.w):
            if pix[row_off + x] > threshold:
                if x < minx:
                    minx = x
                if x > maxx:
                    maxx = x
                if y < miny:
                    miny = y
                if y > maxy:
                    maxy = y
    if maxx < minx:
        return (0, 0, bmp.w - 1, bmp.h - 1)
    return (minx, miny, maxx, maxy)


def _crop_to_ink(bmp: GlyphBitmap, threshold: int = 16) -> GlyphBitmap:
    x0, y0, x1, y1 = _ink_bbox(bmp, threshold)
    nw = x1 - x0 + 1
    nh = y1 - y0 + 1
    out = bytearray(nw * nh)
    for y in range(nh):
        src_row = (y0 + y) * bmp.w + x0
        out[y * nw : (y + 1) * nw] = bmp.pixels[src_row : src_row + nw]
    return GlyphBitmap(
        w=nw,
        h=nh,
        pixels=bytes(out),
        rel_ox=bmp.rel_ox - x0,
        rel_oy=bmp.rel_oy - y0,
    )


def _flip_vertical(bmp: GlyphBitmap) -> GlyphBitmap:
    out = bytearray(bmp.w * bmp.h)
    for y in range(bmp.h):
        src = (bmp.h - 1 - y) * bmp.w
        out[y * bmp.w : (y + 1) * bmp.w] = bmp.pixels[src : src + bmp.w]
    return GlyphBitmap(
        w=bmp.w,
        h=bmp.h,
        pixels=bytes(out),
        rel_ox=bmp.rel_ox,
        rel_oy=bmp.h - bmp.rel_oy,
    )


def _scale_bilinear(bmp: GlyphBitmap, scale_x: float, scale_y: float) -> GlyphBitmap:
    nw = max(1, int(round(bmp.w * scale_x)))
    nh = max(1, int(round(bmp.h * scale_y)))
    out = bytearray(nw * nh)
    sw, sh = bmp.w, bmp.h
    pix = bmp.pixels
    for dy in range(nh):
        sy = (dy + 0.5) / scale_y - 0.5
        y0 = max(0, min(sh - 1, int(sy)))
        y1 = min(sh - 1, y0 + 1)
        fy = max(0.0, min(1.0, sy - y0))
        for dx in range(nw):
            sx = (dx + 0.5) / scale_x - 0.5
            x0 = max(0, min(sw - 1, int(sx)))
            x1 = min(sw - 1, x0 + 1)
            fx = max(0.0, min(1.0, sx - x0))
            v00 = pix[y0 * sw + x0]
            v10 = pix[y0 * sw + x1]
            v01 = pix[y1 * sw + x0]
            v11 = pix[y1 * sw + x1]
            val = (
                v00 * (1.0 - fx) * (1.0 - fy)
                + v10 * fx * (1.0 - fy)
                + v01 * (1.0 - fx) * fy
                + v11 * fx * fy
            )
            out[dy * nw + dx] = min(255, max(0, int(round(val))))
    return GlyphBitmap(
        w=nw,
        h=nh,
        pixels=bytes(out),
        rel_ox=bmp.rel_ox * scale_x,
        rel_oy=bmp.rel_oy * scale_y,
    )


def _extract_stem_x_bounds(ink_bmp: GlyphBitmap, y_from: int, y_to: int) -> Tuple[int, int]:
    """Nájde horizontálny rozsah ťahu písmena v zadanom vertikálnom pásme (napr. horný driek d/l)."""
    minx, maxx = ink_bmp.w, -1
    for y in range(max(0, y_from), min(ink_bmp.h, y_to)):
        row = y * ink_bmp.w
        for x in range(ink_bmp.w):
            if ink_bmp.pixels[row + x] > 40:
                if x < minx:
                    minx = x
                if x > maxx:
                    maxx = x
    if maxx < minx:
        return (0, ink_bmp.w - 1)
    return (minx, maxx)


def _compose_with_accent(
    base_bmp: GlyphBitmap,
    accent_bmp: GlyphBitmap,
    mode: str,
    gap_px: int = 2,
    extra_x_shift: int = 0,
    x_align: str = "center",
) -> Tuple[GlyphBitmap, int]:
    """
    Zloží bitmapu základného písmena a diakritického znamienka s 3px GameSWF okrajom.
    mode:
      - 'above': znamienko nad horným okrajom ink boxu základného písmena
      - 'right_top': apostrof vpravo pri hornom okraji (pre ď, ť, ľ, Ľ)
    Vráti (zložený GlyphBitmap, extra šírka doprava mimo pôvodný ink box základného písmena).
    """
    base_ink = _crop_to_ink(base_bmp)
    acc_ink = _crop_to_ink(accent_bmp)

    if mode == "above":
        if x_align == "top_stem":
            sx0, sx1 = _extract_stem_x_bounds(base_ink, 0, max(3, base_ink.h // 4))
            bx_center = (sx0 + sx1) / 2.0
        elif x_align == "top_stem_l":
            sx0, sx1 = _extract_stem_x_bounds(base_ink, 0, max(3, base_ink.h // 2))
            bx_center = (sx0 + sx1) / 2.0
        else:
            bx_center = base_ink.w / 2.0
        acc_x = int(round(bx_center - acc_ink.w / 2.0)) + extra_x_shift
        base_y = acc_ink.h + gap_px
        acc_y = 0
        min_x = min(0, acc_x)
        max_x = max(base_ink.w, acc_x + acc_ink.w)
        base_x = -min_x
        acc_x -= min_x
        ink_w = max_x - min_x
        ink_h = base_y + base_ink.h
        extra_right = max(0, (acc_x + acc_ink.w) - (base_x + base_ink.w))
    elif mode == "right_top":
        base_x = 0
        # Nájdi najpravejší okraj hornej tretiny písmena (alebo ramena L pri l/L)
        if x_align == "upper_L_notch":
            # Vnútorný pravý priestor nad spodným ramenom veľkého L
            sx0, sx1 = _extract_stem_x_bounds(base_ink, 0, max(4, base_ink.h // 3))
            acc_x = sx1 + max(2, gap_px)
            acc_y = 0
            base_y = 0
        else:
            sx0, sx1 = _extract_stem_x_bounds(base_ink, 0, max(4, base_ink.h // 2))
            acc_x = sx1 + gap_px
            acc_y = 0
            base_y = max(0, (acc_ink.h // 4) - 1)
        ink_w = max(base_ink.w, acc_x + acc_ink.w)
        ink_h = max(base_y + base_ink.h, acc_y + acc_ink.h)
        extra_right = max(0, acc_x + acc_ink.w - base_ink.w)
    else:
        raise ValueError(f"Neznámy režim kompozície: {mode}")

    total_w = ink_w + GLYPH_PAD_PX * 2
    total_h = ink_h + GLYPH_PAD_PX * 2
    canvas = bytearray(total_w * total_h)

    def blit_max(src: GlyphBitmap, dst_x: int, dst_y: int) -> None:
        ox = dst_x + GLYPH_PAD_PX
        oy = dst_y + GLYPH_PAD_PX
        for y in range(src.h):
            srow = y * src.w
            drow = (oy + y) * total_w + ox
            for x in range(src.w):
                v = src.pixels[srow + x]
                if v > canvas[drow + x]:
                    canvas[drow + x] = v

    blit_max(base_ink, base_x, base_y)
    blit_max(acc_ink, acc_x, acc_y)

    new_rel_ox = base_ink.rel_ox + base_x + GLYPH_PAD_PX
    new_rel_oy = base_ink.rel_oy + base_y + GLYPH_PAD_PX
    return (
        GlyphBitmap(
            w=total_w,
            h=total_h,
            pixels=bytes(canvas),
            rel_ox=new_rel_ox,
            rel_oy=new_rel_oy,
        ),
        extra_right,
    )


# ---------------------------------------------------------------------------
# Zostavenie Donor Library zo samotnej hry + doplnenie Anastasia & LHF Bell Boy
# ---------------------------------------------------------------------------

def normalize_font_key(name: str, is_bold: bool) -> Optional[Tuple[str, bool]]:
    clean = name.strip().lower()
    if clean.startswith("century gothic"):
        return ("century gothic", is_bold)
    if clean == "bsg_gothic_bold":
        return ("bsg_gothic_bold", is_bold)
    if clean == "bsg_gothic":
        return ("bsg_gothic", False)
    if clean == "anastasia":
        return ("anastasia", is_bold)
    if clean == "lhf bell boy":
        return ("lhf bell boy", is_bold)
    if clean == "arial":
        return ("arial", False)
    return None


def _build_font_map(
    swf_path: pathlib.Path, font_idx: int
) -> Tuple[SwfFont2, Dict[int, DonorGlyph]]:
    _, _, _, tags = parse_swf(swf_path)
    gsc = parse_gsc(swf_path.parent / (swf_path.name + ".gsc"))
    sfonts = [parse_definefont2(t.payload) for t in tags if t.tag_type in (48, 75)]
    sf = sfonts[font_idx]
    gf = gsc.fonts[font_idx]
    gmap = {g.glyph_idx: g for g in gf.glyphs}

    cmap: Dict[int, DonorGlyph] = {}
    for gi, code in enumerate(sf.codes):
        sh = sf.shapes[gi]
        if len(sh) <= 2 or gi not in gmap:
            continue
        adv = sf.advances[gi] if gi < len(sf.advances) else 500
        br = sf.bounds_raw[gi] if gi < len(sf.bounds_raw) else b"\x00"
        bmp = extract_glyph_bitmap(gsc, gmap[gi])
        cmap[code] = DonorGlyph(shape=sh, advance=adv, bound_raw=br, bitmap=bmp)
    return sf, cmap


def _synthesize_anastasia_missing(cmap: Dict[int, DonorGlyph]) -> None:
    """
    Anastasia (all-caps Art Deco) má už kompletné: áäéíóôšúýžÁÄÉÍÓÔŠÚÝŽ a natívne ˇ ´ ° '.
    Doplní chýbajúce 20 SK+CZ znakov (čďěĺľňŕřťůČĎĚĹĽŇŔŘŤŮ).
    """
    caron = cmap[0x02C7].bitmap
    acute = cmap[0x00B4].bitmap
    ring = cmap[0x00B0].bitmap
    apos = cmap[0x0027].bitmap
    assert caron and acute and ring and apos

    # Mierne zmenšený krúžok ako pri originálnom Å/å (~80% veľkosti samostatného °)
    ring_small = _scale_bilinear(_crop_to_ink(ring), 0.78, 0.78)
    # Zmeriame reálny posun š vs s v Anastasii (zvyčajne 1 px)
    gap_caron = 1
    apos_small = _scale_bilinear(_crop_to_ink(apos), 0.78, 0.78)

    # (target_char, base_char, accent_bmp, mode, x_align, gap)
    specs = [
        ("č", "c", caron, "above", "center", gap_caron, 0),
        ("Č", "C", caron, "above", "center", gap_caron, 0),
        ("ď", "d", caron, "above", "center", gap_caron, 0),
        ("Ď", "D", caron, "above", "center", gap_caron, 0),
        ("ě", "e", caron, "above", "center", gap_caron, 0),
        ("Ě", "E", caron, "above", "center", gap_caron, 0),
        ("ĺ", "l", acute, "above", "top_stem_l", gap_caron, 2),
        ("Ĺ", "L", acute, "above", "top_stem_l", gap_caron, 2),
        ("ľ", "l", apos_small, "right_top", "upper_L_notch", 1, 0),
        ("Ľ", "L", apos_small, "right_top", "upper_L_notch", 1, 0),
        ("ň", "n", caron, "above", "center", gap_caron, 0),
        ("Ň", "N", caron, "above", "center", gap_caron, 0),
        ("ŕ", "r", acute, "above", "center", gap_caron, 0),
        ("Ŕ", "R", acute, "above", "center", gap_caron, 0),
        ("ř", "r", caron, "above", "center", gap_caron, -1),
        ("Ř", "R", caron, "above", "center", gap_caron, -1),
        ("ť", "t", caron, "above", "center", gap_caron, 0),
        ("Ť", "T", caron, "above", "center", gap_caron, 0),
        ("ů", "u", ring_small, "above", "center", 1, 0),
        ("Ů", "U", ring_small, "above", "center", 1, 0),
    ]
    for tgt, base, acc, mode, align, gap, xshift in specs:
        tc = ord(tgt)
        if tc in cmap:
            continue
        bd = cmap[ord(base)]
        assert bd.bitmap is not None
        comp_bmp, _ = _compose_with_accent(
            bd.bitmap, acc, mode=mode, gap_px=gap, extra_x_shift=xshift, x_align=align
        )
        cmap[tc] = DonorGlyph(
            shape=bd.shape,
            advance=bd.advance,
            bound_raw=bd.bound_raw,
            bitmap=comp_bmp,
        )


def _synthesize_bell_boy_missing(cmap: Dict[int, DonorGlyph]) -> None:
    """
    LHF Bell Boy má už áäéíóôúýÁÄÉÍÓÔÚÝ a natívne ´ ° ^ '.
    Chýba 24 znakov (čďěĺľňŕřšťůžČĎĚĹĽŇŔŘŠŤŮŽ).
    Mäkčeň ˇ vytvoríme vertikálnym preklopením natívneho ^.
    """
    caret_ink = _crop_to_ink(cmap[0x005E].bitmap)  # type: ignore[arg-type]
    caron_synth = _scale_bilinear(_flip_vertical(caret_ink), 0.90, 0.90)
    acute = cmap[0x00B4].bitmap
    ring = _scale_bilinear(_crop_to_ink(cmap[0x00B0].bitmap), 0.72, 0.72)  # type: ignore[arg-type]
    apos = _scale_bilinear(_crop_to_ink(cmap[0x0027].bitmap), 0.72, 0.72)  # type: ignore[arg-type]
    assert acute is not None

    specs = [
        # Malé písmená s mäkčeňom / dĺžňom / krúžkom hore
        ("č", "c", caron_synth, "above", "center", 2, False),
        ("ě", "e", caron_synth, "above", "center", 2, False),
        ("ň", "n", caron_synth, "above", "center", 2, False),
        ("ŕ", "r", acute, "above", "center", 2, False),
        ("ř", "r", caron_synth, "above", "center", 2, False),
        ("š", "s", caron_synth, "above", "center", 2, False),
        ("ž", "z", caron_synth, "above", "center", 2, False),
        ("ĺ", "l", acute, "above", "center", 2, False),
        ("ů", "u", ring, "above", "center", 1, False),
        # Vysoké malé písmená s apostrofom vpravo
        ("ď", "d", apos, "right_top", "stem", 2, True),
        ("ť", "t", apos, "right_top", "stem", 2, True),
        ("ľ", "l", apos, "right_top", "stem", 2, True),
        # Veľké písmená
        ("Č", "C", caron_synth, "above", "center", 2, False),
        ("Ď", "D", caron_synth, "above", "center", 2, False),
        ("Ě", "E", caron_synth, "above", "center", 2, False),
        ("Ĺ", "L", acute, "above", "top_stem_l", 2, False),
        ("Ľ", "L", apos, "right_top", "upper_L_notch", 2, False),
        ("Ň", "N", caron_synth, "above", "center", 2, False),
        ("Ŕ", "R", acute, "above", "center", 2, False),
        ("Ř", "R", caron_synth, "above", "center", 2, False),
        ("Š", "S", caron_synth, "above", "center", 2, False),
        ("Ť", "T", caron_synth, "above", "center", 2, False),
        ("Ů", "U", ring, "above", "center", 1, False),
        ("Ž", "Z", caron_synth, "above", "center", 2, False),
    ]
    for tgt, base, acc, mode, align, gap, widen_adv in specs:
        tc = ord(tgt)
        if tc in cmap:
            continue
        bd = cmap[ord(base)]
        assert bd.bitmap is not None
        comp_bmp, extra_right = _compose_with_accent(
            bd.bitmap, acc, mode=mode, gap_px=gap, x_align=align
        )
        # Pridaj úmernú šírku k advance len keď apostrof vyčnieva vpravo za pôvodné písmeno
        new_adv = bd.advance
        if widen_adv and extra_right > 0:
            new_adv = bd.advance + int(round(extra_right * 12))
        cmap[tc] = DonorGlyph(
            shape=bd.shape,
            advance=new_adv,
            bound_raw=bd.bound_raw,
            bitmap=comp_bmp,
        )


def build_donor_library(
    fm_dir: pathlib.Path,
) -> Dict[Tuple[str, bool], Dict[int, DonorGlyph]]:
    fonts_swf = fm_dir / "fonts.swf"
    hudpc_swf = fm_dir / "HUDPC.swf"

    _, donor_bell_reg = _build_font_map(fonts_swf, 0)
    _, donor_cg_bold = _build_font_map(fonts_swf, 1)
    _, donor_cg_reg = _build_font_map(fonts_swf, 2)
    _, donor_ana_reg = _build_font_map(fonts_swf, 3)
    _, donor_bsg_reg = _build_font_map(fonts_swf, 4)
    _, donor_ana_bold = _build_font_map(fonts_swf, 5)

    _synthesize_anastasia_missing(donor_ana_reg)
    _synthesize_anastasia_missing(donor_ana_bold)
    _synthesize_bell_boy_missing(donor_bell_reg)

    donors: Dict[Tuple[str, bool], Dict[int, DonorGlyph]] = {
        ("century gothic", True): donor_cg_bold,
        ("century gothic", False): donor_cg_reg,
        ("bsg_gothic", False): donor_bsg_reg,
        ("bsg_gothic", True): donor_cg_bold,
        ("anastasia", False): donor_ana_reg,
        ("anastasia", True): donor_ana_bold,
        ("lhf bell boy", False): donor_bell_reg,
    }

    if hudpc_swf.is_file() and (fm_dir / "HUDPC.swf.gsc").is_file():
        _, donor_arial = _build_font_map(hudpc_swf, 1)
        _, donor_bsg_bold_reg = _build_font_map(hudpc_swf, 2)
        _, donor_bsg_bold_bold = _build_font_map(hudpc_swf, 3)
        _, donor_bell_bold = _build_font_map(hudpc_swf, 4)
        _synthesize_bell_boy_missing(donor_bell_bold)
        donors[("arial", False)] = donor_arial
        donors[("arial", True)] = donor_arial
        donors[("bsg_gothic_bold", False)] = donor_bsg_bold_reg
        donors[("bsg_gothic_bold", True)] = donor_bsg_bold_bold
        donors[("lhf bell boy", True)] = donor_bell_bold
    else:
        donors[("lhf bell boy", True)] = donor_bell_reg
        donors[("bsg_gothic_bold", False)] = donor_cg_bold
        donors[("bsg_gothic_bold", True)] = donor_cg_bold

    return donors


# ---------------------------------------------------------------------------
# Patching jednotlivých SWF + SWF.GSC párov
# ---------------------------------------------------------------------------

@dataclass
class FontPatchStats:
    swf_scanned: int = 0
    swf_patched: int = 0
    fonts_patched: int = 0
    glyphs_fixed_or_added: int = 0
    rel_paths: List[pathlib.Path] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.rel_paths is None:
            self.rel_paths = []


def _compute_origin_delta_and_adv_ratio(
    sf: SwfFont2,
    gf: GscFont,
    gsc: GscFile,
    donor: Dict[int, DonorGlyph],
) -> Tuple[float, float, float]:
    gmap = {g.glyph_idx: g for g in gf.glyphs}
    for ref_code in (ord("A"), ord("E"), ord("H"), ord("O"), ord("0"), ord("a")):
        if ref_code in sf.codes and ref_code in donor:
            idx = sf.codes.index(ref_code)
            if idx in gmap and donor[ref_code].bitmap is not None:
                tbmp = extract_glyph_bitmap(gsc, gmap[idx])
                dbmp = donor[ref_code].bitmap
                t_adv = sf.advances[idx] if idx < len(sf.advances) else 0
                d_adv = donor[ref_code].advance
                ratio = (t_adv / d_adv) if (t_adv > 0 and d_adv > 0) else 1.0
                ratio = max(0.7, min(1.3, ratio))
                return (tbmp.rel_ox - dbmp.rel_ox, tbmp.rel_oy - dbmp.rel_oy, ratio)
    return (0.0, 0.0, 1.0)


def _patch_one_swf_pair(
    swf_path: pathlib.Path,
    gsc_path: pathlib.Path,
    donors: Dict[Tuple[str, bool], Dict[int, DonorGlyph]],
) -> Optional[Tuple[bytes, bytes, int, int]]:
    sig, version, movie_hdr, tags = parse_swf(swf_path)
    gsc = parse_gsc(gsc_path)

    font_tag_indices = [i for i, t in enumerate(tags) if t.tag_type in (48, 75)]
    if len(font_tag_indices) != len(gsc.fonts):
        raise ValueError(
            f"Nezhoda počtu fontov SWF ({len(font_tag_indices)}) vs GSC ({len(gsc.fonts)}) v {swf_path.name}"
        )

    packer = ShelfPacker(len(gsc.textures))
    text_remap_by_fid: Dict[int, Dict[int, int]] = {}
    fonts_changed = 0
    glyphs_changed = 0

    for fi, tag_pos in enumerate(font_tag_indices):
        sf = parse_definefont2(tags[tag_pos].payload)
        if not sf.codes:
            continue
        key = normalize_font_key(sf.name, sf.is_bold)
        if key is None or key not in donors:
            continue
        donor = donors[key]

        # Zisti, ktoré znaky chýbajú alebo majú prázdny <=2B tvar
        existing_idx = {c: i for i, c in enumerate(sf.codes)}
        gf = gsc.fonts[fi]
        existing_gsc = {g.glyph_idx: g for g in gf.glyphs}

        to_fill_indices: Dict[int, int] = {}  # old_idx -> code
        to_add_codes: List[int] = []

        for ch in TARGET_CHARS:
            c = ord(ch)
            if c not in donor:
                continue
            if c in existing_idx:
                gi = existing_idx[c]
                if len(sf.shapes[gi]) <= 2 or gi not in existing_gsc:
                    to_fill_indices[gi] = c
            elif c in SK_CZ_CODE_SET:
                to_add_codes.append(c)

        if not to_fill_indices and not to_add_codes:
            continue

        dx, dy, adv_ratio = _compute_origin_delta_and_adv_ratio(sf, gf, gsc, donor)
        old_gmap = {g.glyph_idx: g for g in gf.glyphs}

        # Zostavíme zoznam pôvodných záznamov (upravených tam, kde boli prázdne sloty)
        entries: List[Tuple[int, bytes, int, bytes, Optional[GscGlyph], bool]] = []
        for gi, code in enumerate(sf.codes):
            adv = sf.advances[gi] if gi < len(sf.advances) else 500
            br = sf.bounds_raw[gi] if gi < len(sf.bounds_raw) else b"\x00"
            if gi in to_fill_indices:
                dg = donor[code]
                assert dg.bitmap is not None
                scaled_adv = int(round(dg.advance * adv_ratio))
                entries.append((code, dg.shape, scaled_adv, dg.bound_raw, None, True))
                glyphs_changed += 1
            else:
                entries.append((code, sf.shapes[gi], adv, br, old_gmap.get(gi), False))

        # Pridaj chýbajúce kódy (zatriedime všetko podľa code, aby CodeTable zostal prísne zoradený!)
        orig_positions_by_obj = {id(ent): idx for idx, ent in enumerate(entries)}
        added_entries: List[Tuple[int, bytes, int, bytes, Optional[GscGlyph], bool]] = []
        for c in to_add_codes:
            dg = donor[c]
            scaled_adv = int(round(dg.advance * adv_ratio))
            added_entries.append((c, dg.shape, scaled_adv, dg.bound_raw, None, True))
            glyphs_changed += 1

        combined = entries + added_entries
        combined.sort(key=lambda e: e[0])

        # Zrekonštruuj SWF tabuľky + old_to_new mapu + nový zoznam GSC glyfov
        new_codes: List[int] = []
        new_shapes: List[bytes] = []
        new_advances: List[int] = []
        new_bounds: List[bytes] = []
        new_gsc_glyphs: List[GscGlyph] = []
        old_to_new: Dict[int, int] = {}

        for new_idx, ent in enumerate(combined):
            code, sh, adv, br, old_gl, needs_pack = ent
            oid = orig_positions_by_obj.get(id(ent))
            if oid is not None:
                old_to_new[oid] = new_idx
            new_codes.append(code)
            new_shapes.append(sh)
            new_advances.append(adv)
            new_bounds.append(br)

            if needs_pack:
                dg = donor[code]
                assert dg.bitmap is not None
                bmp_adj = GlyphBitmap(
                    w=dg.bitmap.w,
                    h=dg.bitmap.h,
                    pixels=dg.bitmap.pixels,
                    rel_ox=dg.bitmap.rel_ox + dx,
                    rel_oy=dg.bitmap.rel_oy + dy,
                )
                new_gsc_glyphs.append(packer.add(new_idx, bmp_adj))
            elif old_gl is not None:
                new_gsc_glyphs.append(
                    GscGlyph(
                        glyph_idx=new_idx,
                        tex_idx=old_gl.tex_idx,
                        u0=old_gl.u0,
                        v0=old_gl.v0,
                        u1=old_gl.u1,
                        v1=old_gl.v1,
                        ox=old_gl.ox,
                        oy=old_gl.oy,
                    )
                )

        if any(old_to_new[k] != k for k in old_to_new):
            text_remap_by_fid[sf.font_id] = old_to_new

        sf.codes = new_codes
        sf.shapes = new_shapes
        if sf.has_layout:
            sf.advances = new_advances
            sf.bounds_raw = new_bounds
        tags[tag_pos] = SwfTag(tags[tag_pos].tag_type, write_definefont2(sf), force_long=True)
        gf.glyphs = new_gsc_glyphs
        fonts_changed += 1

    if fonts_changed == 0:
        return None

    # Premapuj statické DefineText / DefineText2 tagy, ak sa posunuli indexy
    if text_remap_by_fid:
        for i, t in enumerate(tags):
            if t.tag_type in (11, 33):
                new_pl, remapped = remap_definetext_tag(t.tag_type, t.payload, text_remap_by_fid)
                if remapped:
                    tags[i] = SwfTag(t.tag_type, new_pl, force_long=t.force_long)

    for page_buf in packer.pages:
        gsc.textures.append((ATLAS_W, ATLAS_H, bytes(page_buf)))

    return write_swf(sig, version, movie_hdr, tags), write_gsc(gsc), fonts_changed, glyphs_changed


def patch_all_game_fonts(pc_dir: pathlib.Path, out_pc_dir: pathlib.Path) -> FontPatchStats:
    fm_in = pc_dir / "FlashMovies"
    fm_out = out_pc_dir / "FlashMovies"
    fm_out.mkdir(parents=True, exist_ok=True)

    stats = FontPatchStats()
    if not fm_in.is_dir() or not (fm_in / "fonts.swf").is_file():
        return stats

    donors = build_donor_library(fm_in)

    for swf_path in sorted(fm_in.glob("*.swf")):
        if swf_path.name.lower().startswith("fonts_"):
            continue
        gsc_path = fm_in / (swf_path.name + ".gsc")
        if not gsc_path.is_file():
            continue
        stats.swf_scanned += 1

        res = _patch_one_swf_pair(swf_path, gsc_path, donors)
        if res is None:
            continue
        new_swf, new_gsc, fc, gc = res
        out_swf = fm_out / swf_path.name
        out_gsc = fm_out / gsc_path.name
        out_swf.write_bytes(new_swf)
        out_gsc.write_bytes(new_gsc)

        stats.swf_patched += 1
        stats.fonts_patched += fc
        stats.glyphs_fixed_or_added += gc
        stats.rel_paths.append(pathlib.Path("FlashMovies") / swf_path.name)
        stats.rel_paths.append(pathlib.Path("FlashMovies") / gsc_path.name)

    return stats
