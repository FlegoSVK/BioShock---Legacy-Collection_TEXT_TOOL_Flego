#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
BioShock: Legacy Collection (BioShock Remastered / Legacy Edition) - Lokalizačný nástroj
Autor nástroja: Flego

Funkcie:
- Flexibilná detekcia priečinka hry (Steam, Epic Games, GOG, registre, vlastná cesta, GUI dialóg).
- 1. spustenie: extrakcia všetkých herných textov z Localized<lang>*.lbf,
  chýbajúcich overlay sekcií z ConfigINI.IBF (vrátane noviniek 2026: NarrativeCollectible, Quests,
  Weapons, Bindings, Bathysphere, Spawning) a titulkov komentárov BinkMovies\*_<LANG>.srt.
  Zjednotenie a deduplikácia -> ORIGINAL.TXT + PREKLAD.TXT (UTF-8).
- 2. spustenie: ak existujú ORIGINAL.TXT aj PREKLAD.TXT -> kontrola počtu riadkov a formátovacích značiek,
  import prekladu (UTF-16LE BOM pre diakritiku bez problémov), vytvorenie BALICEK_NA_ZDIELANIE\ + .zip,
  jednorazová záloha ZALOHA_ORIGINALOV\ a inštalácia do hry (pokiaľ nie je --no-install).
- Podpora parametrov príkazového riadku vrátane --lang, --list-langs, --update, --restore,
  --game-dir, --work-dir, --no-install, --no-pause.
"""

from __future__ import annotations

import argparse
import codecs
from collections import Counter
import configparser
import ctypes
from dataclasses import dataclass
import json
import os
import pathlib
import re
import shutil
import struct
import sys
import traceback
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
import zipfile

from bioshock_bsm_overlays import (
    build_missing_package_overlays,
    find_game_default_inis,
    find_user_bioshock_inis,
    generate_localized_audio_maps,
    patch_default_ini_text,
)
from bioshock_font_patcher import patch_all_game_fonts

APP_TITLE = "BioShock: Legacy Collection - TEXT TOOL (Flego)"
PACKAGE_PREFIX = "BioShock_Legacy_Collection_SK_Preklad"
DEFAULT_LANG = "int"
DEFAULT_COMMUNITY_TARGET_LANG = "slo"

LANG_NAMES: Dict[str, str] = {
    "int": "Angličtina (predvolená)",
    "slo": "Slovenčina / Čeština (komunitný slot)",
    "deu": "Nemčina",
    "esp": "Španielčina",
    "fra": "Francúzština",
    "ita": "Taliančina",
    "jpn": "Japončina",
    "chn": "Čínština (zjednodušená)",
    "cht": "Čínština (tradičná)",
    "kor": "Kórejčina",
}

TEXT_EXTENSIONS = {
    ".int", ".slo", ".deu", ".esp", ".fra", ".ita", ".jpn", ".chn", ".cht", ".kor",
    ".ini", ".txt",
}

SKIP_KEYS_LOWER = {
    "object",
    "preferences",
    "classname",
    "fontname",
    "fonts",
    "package",
    "parentname",
    "mapname",
    "startlocationlabel",
    "arrowactor",
    "arrowactorlevellabel",
    "releventlevellabel",
    "mapuiregion",
    "maphudregions",  # skipped only when empty/unquoted; handled cleanly if quoted structs exist
}

TECHNICAL_VALUE_RE = re.compile(
    r"^(?:[-+]?\d+(?:\.\d+)?|true|false|none|null)$", re.IGNORECASE
)
SRT_TIME_RE = re.compile(
    r"^\s*\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}(?:.*)?$"
)
FORMAT_TOKEN_RE = re.compile(
    r"%(?:\d+\$)?[-+0#]*\d*(?:\.\d+)?[sdfiuoxXeEgGckw%]"
    r"|\{\d+(?::[^}]+)?\}"
    r"|<Mapping=[^>]+>"
    r"|</?[A-Za-z][^<>\r\n]*>"
)


# ---------------------------------------------------------------------------
# Pomocné konzolové a IO funkcie
# ---------------------------------------------------------------------------

def init_console() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def print_banner() -> None:
    print("=" * 72)
    print(f"  {APP_TITLE}")
    print("  Extrakcia, deduplikácia, aktualizácia a balenie lokalizácie")
    print("=" * 72)


def pause_exit(no_pause: bool, code: int = 0) -> None:
    if not no_pause and sys.stdin and sys.stdin.isatty():
        try:
            input("\nStlač ENTER pre ukončenie...")
        except EOFError:
            pass
    sys.exit(code)


def get_base_dir() -> pathlib.Path:
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parent


def read_lines_strict(path: pathlib.Path) -> List[str]:
    """Načíta riadky striktne ako UTF-8 (toleruje UTF-8 BOM) bez splošťovania zátvoriek."""
    raw = path.read_bytes()
    if raw.startswith(codecs.BOM_UTF8):
        raw = raw[len(codecs.BOM_UTF8):]
    text = raw.decode("utf-8")
    if not text:
        return []
    lines = text.splitlines()
    if text.endswith(("\r\n", "\n", "\r")):
        # Koncový prázdny riadok na konci súboru nepridáva fiktívnu položku
        pass
    return lines


def write_lines_strict(path: pathlib.Path, lines: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(lines) + ("\n" if lines else "")
    path.write_bytes(content.encode("utf-8"))


def escape_line(text: str) -> str:
    """Bijektívny prevod ľubovoľného reťazca na jeden riadok pre ORIGINAL/PREKLAD.TXT."""
    return (
        text.replace("\\", "\\\\")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def unescape_line(line: str) -> str:
    """Inverzný prevod jedného riadka späť na pôvodný reťazec."""
    out: List[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            nxt = line[i + 1]
            if nxt == "\\":
                out.append("\\")
                i += 2
                continue
            if nxt == "r":
                out.append("\r")
                i += 2
                continue
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == "t":
                out.append("\t")
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Flexibilná detekcia inštalácie hry
# ---------------------------------------------------------------------------

def is_valid_game_dir(candidate: pathlib.Path, allow_any: bool = False) -> bool:
    pc_dir = candidate / "ContentBaked" / "pc"
    if not pc_dir.is_dir() or not any(pc_dir.glob("Localized*.lbf")):
        return False
    if not allow_any:
        low_name = candidate.name.lower()
        if "bioshock 2" in low_name or "bioshock2" in low_name or "infinite" in low_name:
            return False
        if any(candidate.glob("Build/**/Bioshock2HD.exe")):
            return False
    return True


def resolve_game_root_from_any(
    path: pathlib.Path, allow_any: bool = False
) -> Optional[pathlib.Path]:
    """Prijme koreň hry, ContentBaked, ContentBaked\\pc alebo súbor v hre a vráti koreň hry."""
    if not path.exists():
        return None
    cur = path if path.is_dir() else path.parent
    for check in [cur, *cur.parents]:
        if is_valid_game_dir(check, allow_any=allow_any):
            return check
        if check.name.lower() == "pc" and check.parent.name.lower() == "contentbaked":
            if is_valid_game_dir(check.parent.parent, allow_any=allow_any):
                return check.parent.parent
    return None


def _scan_steam_libraries() -> List[pathlib.Path]:
    candidates: List[pathlib.Path] = []
    steam_roots: List[pathlib.Path] = [
        pathlib.Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
        pathlib.Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
    ]
    if os.name == "nt":
        try:
            import winreg
            for hive, subkey in [
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
            ]:
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, "SteamPath")
                        if val:
                            steam_roots.append(pathlib.Path(val))
                except OSError:
                    pass
        except ImportError:
            pass

    lib_paths: List[pathlib.Path] = []
    for sr in steam_roots:
        if sr.is_dir():
            lib_paths.append(sr / "steamapps")
            vdf = sr / "steamapps" / "libraryfolders.vdf"
            if vdf.is_file():
                try:
                    txt = vdf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r'"path"\s*"([^"]+)"', txt):
                        p = pathlib.Path(m.group(1).replace("\\\\", "\\")) / "steamapps"
                        if p.is_dir():
                            lib_paths.append(p)
                except OSError:
                    pass

    seen = set()
    for lp in lib_paths:
        norm = str(lp).lower()
        if norm in seen:
            continue
        seen.add(norm)
        for folder in (
            "BioShock Remastered",
            "BioShock Legacy Edition",
            "BioShock",
            "BioshockRemastered",
        ):
            candidates.append(lp / "common" / folder)
        # Skontroluj aj appmanifest_409710.acf
        acf = lp / "appmanifest_409710.acf"
        if acf.is_file():
            try:
                txt = acf.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"installdir"\s*"([^"]+)"', txt)
                if m:
                    candidates.append(lp / "common" / m.group(1))
            except OSError:
                pass
    return candidates


def _scan_epic_and_registry() -> List[pathlib.Path]:
    candidates: List[pathlib.Path] = []
    # Epic Games manifesty
    manifests_dir = pathlib.Path(
        os.environ.get("ProgramData", r"C:\ProgramData")
    ) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if manifests_dir.is_dir():
        for item in manifests_dir.glob("*.item"):
            try:
                txt = item.read_text(encoding="utf-8", errors="ignore")
                if "bioshock" in txt.lower():
                    m = re.search(r'"InstallLocation"\s*:\s*"([^"]+)"', txt)
                    if m:
                        candidates.append(pathlib.Path(m.group(1).replace("\\\\", "\\")))
            except OSError:
                pass

    # Windows Uninstall registre (GOG, Epic, Steam, vlastné inštalácie)
    if os.name == "nt":
        try:
            import winreg
            reg_paths = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games"),
            ]
            for hive, root_key in reg_paths:
                try:
                    with winreg.OpenKey(hive, root_key) as rk:
                        idx = 0
                        while True:
                            try:
                                sub = winreg.EnumKey(rk, idx)
                                idx += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(rk, sub) as sk:
                                    name = ""
                                    loc = ""
                                    for val_name in ("DisplayName", "gameName"):
                                        try:
                                            name, _ = winreg.QueryValueEx(sk, val_name)
                                            break
                                        except OSError:
                                            pass
                                    for val_name in ("InstallLocation", "path"):
                                        try:
                                            loc, _ = winreg.QueryValueEx(sk, val_name)
                                            break
                                        except OSError:
                                            pass
                                    if loc and "bioshock" in (str(name) + str(loc)).lower():
                                        candidates.append(pathlib.Path(str(loc)))
                            except OSError:
                                pass
                except OSError:
                    pass
        except ImportError:
            pass
    return candidates


def load_config_game_dir(work_dir: pathlib.Path) -> Optional[pathlib.Path]:
    cfg_path = work_dir / "tool_config.ini"
    if not cfg_path.is_file():
        return None
    cp = configparser.ConfigParser()
    try:
        cp.read(cfg_path, encoding="utf-8")
        val = cp.get("Paths", "game_dir", fallback="").strip()
        if val:
            return resolve_game_root_from_any(pathlib.Path(val))
    except Exception:
        pass
    return None


def save_config_game_dir(work_dir: pathlib.Path, game_dir: pathlib.Path) -> None:
    cfg_path = work_dir / "tool_config.ini"
    cp = configparser.ConfigParser()
    cp["Paths"] = {"game_dir": str(game_dir)}
    try:
        with cfg_path.open("w", encoding="utf-8") as fh:
            cp.write(fh)
    except OSError:
        pass


def auto_detect_game_dir(
    explicit_arg: Optional[str],
    work_dir: pathlib.Path,
    no_pause: bool,
) -> pathlib.Path:
    if explicit_arg:
        resolved = resolve_game_root_from_any(pathlib.Path(explicit_arg), allow_any=True)
        if resolved:
            save_config_game_dir(work_dir, resolved)
            return resolved
        raise FileNotFoundError(
            f"Zadaná cesta neobsahuje ContentBaked\\pc\\Localized*.lbf: {explicit_arg}"
        )

    # 1. Lokálna konfigurácia
    cfg_dir = load_config_game_dir(work_dir)
    if cfg_dir:
        return cfg_dir

    # 2. Okolie spustenia nástroja a rodičovské priečinky
    probe_list: List[pathlib.Path] = [
        work_dir,
        pathlib.Path.cwd(),
        *list(work_dir.parents)[:4],
    ]

    # 3. Steam, Epic, registre
    probe_list.extend(_scan_steam_libraries())
    probe_list.extend(_scan_epic_and_registry())

    # 4. Všetky pripojené disky a bežné priečinky hier
    if os.name == "nt":
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            drive = pathlib.Path(f"{letter}:\\")
            if not drive.exists():
                continue
            for rel in (
                "BioshockRemastered",
                "BioShock Remastered",
                "BioShock Legacy Edition",
                r"Games\BioshockRemastered",
                r"Games\BioShock Remastered",
                r"Xgames\BioshockRemastered",
                r"Xgames\BioShock Remastered",
                r"XboxGames\BioShock Remastered\Content",
                r"Program Files\Epic Games\BioShockRemastered",
                r"Program Files (x86)\Epic Games\BioShockRemastered",
                r"Program Files (x86)\GOG Galaxy\Games\BioShock Remastered",
                r"GOG Games\BioShock Remastered",
                r"SteamLibrary\steamapps\common\BioShock Remastered",
                r"SteamLibrary\steamapps\common\BioshockRemastered",
            ):
                probe_list.append(drive / rel)

    for cand in probe_list:
        resolved = resolve_game_root_from_any(cand)
        if resolved:
            save_config_game_dir(work_dir, resolved)
            return resolved

    # 5. GUI výber priečinka (len ak nie sme v --no-pause skriptovom režime)
    if not no_pause:
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            chosen = filedialog.askdirectory(
                title="Vyber hlavný priečinok hry BioShock: Legacy Collection (obsahuje ContentBaked)"
            )
            root.destroy()
            if chosen:
                resolved = resolve_game_root_from_any(pathlib.Path(chosen))
                if resolved:
                    save_config_game_dir(work_dir, resolved)
                    return resolved
        except Exception:
            pass

    raise FileNotFoundError(
        "Nepodarilo sa automaticky nájsť priečinok hry BioShock: Legacy Collection.\n"
        "Spusti nástroj s parametrom: --game-dir \"CESTA_K_HRE\" alebo vlož nástroj do priečinka hry."
    )


# ---------------------------------------------------------------------------
# Binárny formát .lbf / .ibf (overené byte-for-byte na všetkých archívoch hry)
# ---------------------------------------------------------------------------

def parse_lbf(path: pathlib.Path) -> List[Tuple[str, bytes]]:
    buf = path.read_bytes()
    off = 0
    total = len(buf)
    entries: List[Tuple[str, bytes]] = []
    while off < total:
        b0 = buf[off]
        off += 1
        nchars = b0 & 0x3F
        if b0 & 0x40:
            b1 = buf[off]
            off += 1
            nchars |= (b1 & 0x7F) << 6
        end_name = off + nchars * 2
        raw_name = buf[off:end_name]
        off = end_name
        if len(raw_name) < 2 or raw_name[-2:] != b"\x00\x00":
            raise ValueError(f"Poškodený záznam názvu súboru v {path.name} na pozícii {off}")
        name = raw_name[:-2].decode("utf-16-le")
        (sz,) = struct.unpack_from("<I", buf, off)
        off += 4
        payload = buf[off : off + sz]
        off += sz
        if len(payload) != sz:
            raise ValueError(f"Neúplný payload pre {name} v {path.name}")
        entries.append((name, payload))
    return entries


def write_lbf(entries: Sequence[Tuple[str, bytes]]) -> bytes:
    out = bytearray()
    for name, payload in entries:
        raw_name = (name + "\x00").encode("utf-16-le")
        nchars = len(name) + 1
        if nchars < 0x40:
            out.append(nchars)
        elif nchars < 0x4000:
            out.append((nchars & 0x3F) | 0x40)
            out.append((nchars >> 6) & 0x7F)
        else:
            raise ValueError(f"Názov vnútorného súboru je príliš dlhý: {name}")
        out.extend(raw_name)
        out.extend(struct.pack("<I", len(payload)))
        out.extend(payload)
    return bytes(out)


def decode_text_payload(raw: bytes) -> str:
    if raw.startswith(b"\xff\xfe\xef\xbb\xbf"):
        return raw[5:].decode("utf-8")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def encode_utf16_bom_crlf(text: str) -> bytes:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    return b"\xff\xfe" + normalized.encode("utf-16-le")


# ---------------------------------------------------------------------------
# Zisťovanie jazykov a zdrojových súborov (vrátane budúcich aktualizácií/DLC)
# ---------------------------------------------------------------------------

def discover_languages(pc_dir: pathlib.Path) -> List[str]:
    langs: List[str] = []
    seen = set()
    for p in sorted(pc_dir.glob("Localized*.lbf")):
        m = re.fullmatch(r"localized([a-z0-9]{2,6})(?:_.*)?", p.stem, re.IGNORECASE)
        if m:
            code = m.group(1).lower()
            if code not in seen:
                seen.add(code)
                langs.append(code)
    # Usporiadaj 'int' na začiatok
    if DEFAULT_LANG in langs:
        langs.remove(DEFAULT_LANG)
        langs.insert(0, DEFAULT_LANG)
    return langs


def discover_lang_lbf_files(pc_dir: pathlib.Path, lang: str) -> List[pathlib.Path]:
    rx = re.compile(rf"^localized{re.escape(lang)}(?:_.*)?\.lbf$", re.IGNORECASE)
    found = [p for p in sorted(pc_dir.iterdir()) if p.is_file() and rx.match(p.name)]
    return found


def discover_lang_srt_files(pc_dir: pathlib.Path, lang: str) -> List[pathlib.Path]:
    suffix_rx = re.compile(rf".*_{re.escape(lang)}\.srt$", re.IGNORECASE)
    found: List[pathlib.Path] = []
    # Prehľadaj BinkMovies aj prípadné budúce DLC podpriečinky v ContentBaked\pc
    for p in sorted(pc_dir.rglob("*.srt")):
        if suffix_rx.match(p.name):
            found.append(p)
    return found


# ---------------------------------------------------------------------------
# Parser a zapisovač Unreal .int / .ini textových riadkov
# ---------------------------------------------------------------------------

def _split_top_level_quoted_segments(rhs: str) -> Optional[List[Tuple[int, int, str]]]:
    """
    Nájde všetky reťazce v úvodzovkách "..." v rámci štruktúrovaného poľa (napr. ("a","b")
    alebo ((Title="...",Text="..."),...)). Vráti zoznam (start_quote, end_quote, inner_text),
    kde rozsah zahŕňa iba vnútro úvodzoviek [start_quote+1 : end_quote-1] -> vrátime presne
    indexy obsahu (inner_start, inner_end, inner_text).
    """
    segments: List[Tuple[int, int, str]] = []
    i = 0
    n = len(rhs)
    while i < n:
        if rhs[i] == '"':
            j = i + 1
            buf: List[str] = []
            while j < n:
                ch = rhs[j]
                if ch == "\\" and j + 1 < n and rhs[j + 1] in ('"', "\\"):
                    buf.append(rhs[j + 1])
                    j += 2
                    continue
                if ch == '"':
                    break
                buf.append(ch)
                j += 1
            if j >= n:
                # Neuzavreté úvodzovky -> radšej bezpečne preskočiť ako poškodiť riadok
                return None
            segments.append((i + 1, j, "".join(buf)))
            i = j + 1
        else:
            i += 1
    return segments


def _escape_for_unreal_quoted(val: str) -> str:
    # V BioShock .int/.slo súboroch sa používajú literály \n a \r; surové '"' v texte nahradíme,
    # aby nerozbili hranicu úvodzoviek v UE parseri.
    return val.replace('"', "'")


def _sanitize_ini_value(val: str) -> str:
    """
    Zaručí, že hodnota v UE2.5 .int/.slo súbore nikdy neobsahuje surový znak konca riadka
    (0x0A / 0x0D) alebo tabulátor, čím predchádza rozbitiu poli TrainingMessages / TrainingTips.
    """
    return (
        val.replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", " ")
    )


def process_ini_style_text(
    text: str,
    translator_map: Optional[Dict[str, str]] = None,
) -> Tuple[List[str], str, bool]:
    """
    Extrahuje lokalizovateľné texty zo štruktúry UE2.5 .int / .<lang> súboru.
    Ak je translator_map zadaná (escaped_orig -> translated_unescaped), nahradí ich a vráti
    aktualizovaný text a príznak zmeny.
    """
    extracted: List[str] = []
    out_lines: List[str] = []
    changed = False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";") or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            out_lines.append(line)
            continue

        eq_pos = line.find("=")
        if eq_pos < 0:
            out_lines.append(line)
            continue

        lhs = line[:eq_pos]
        rhs = line[eq_pos + 1 :]
        key_clean = lhs.strip().lower()
        rhs_strip = rhs.strip()

        if key_clean in SKIP_KEYS_LOWER or not rhs_strip:
            if key_clean == "maphudregions" and '"' in rhs_strip:
                pass
            elif key_clean == "mapuiregions" and '"' in rhs_strip:
                pass
            else:
                out_lines.append(line)
                continue

        # 1. Štruktúrované polia s úvodzovkami: ("a","b") alebo ((Text="...",Speaker="..."),...)
        if (rhs_strip.startswith('("') or rhs_strip.startswith("((") or (
            rhs_strip.startswith("(") and '"' in rhs_strip
        )):
            segs = _split_top_level_quoted_segments(rhs)
            if segs is None:
                out_lines.append(line)
                continue
            rebuilt_parts: List[str] = []
            last_idx = 0
            line_changed = False
            for inner_start, inner_end, inner_val in segs:
                if not inner_val or not inner_val.strip():
                    continue
                extracted.append(inner_val)
                if translator_map is not None:
                    tr = translator_map.get(escape_line(inner_val))
                    if tr is not None and tr != inner_val:
                        safe_tr = _escape_for_unreal_quoted(_sanitize_ini_value(tr))
                        rebuilt_parts.append(rhs[last_idx:inner_start])
                        rebuilt_parts.append(safe_tr)
                        last_idx = inner_end
                        line_changed = True
            if translator_map is not None and line_changed:
                rebuilt_parts.append(rhs[last_idx:])
                out_lines.append(lhs + "=" + "".join(rebuilt_parts))
                changed = True
            else:
                out_lines.append(line)
            continue

        # Prázdne pole čiarok napr. MapUIRegions=(,,,,,,) alebo ()
        if rhs_strip.startswith("(") and rhs_strip.endswith(")") and re.fullmatch(
            r"\([,\s]*\)", rhs_strip
        ):
            out_lines.append(line)
            continue

        # 2. Klasický reťazec v úvodzovkách: Key="Value"
        if len(rhs_strip) >= 2 and rhs_strip.startswith('"') and rhs_strip.endswith('"'):
            lead_ws = rhs[: len(rhs) - len(rhs.lstrip())]
            trail_ws = rhs[len(rhs.rstrip()) :]
            inner_val = rhs_strip[1:-1]
            if not inner_val or not inner_val.strip():
                out_lines.append(line)
                continue
            extracted.append(inner_val)
            if translator_map is not None:
                tr = translator_map.get(escape_line(inner_val))
                if tr is not None and tr != inner_val:
                    safe_tr = _escape_for_unreal_quoted(_sanitize_ini_value(tr))
                    out_lines.append(
                        f'{lhs}={lead_ws}"{safe_tr}"{trail_ws}'
                    )
                    changed = True
                    continue
            out_lines.append(line)
            continue

        # 3. Neúvodzovkový riadok (napr. Gui.int, Engine.int, Startup.int, Editor.int, Window.int)
        if TECHNICAL_VALUE_RE.match(rhs_strip):
            out_lines.append(line)
            continue

        # Zachová presné koncové medzery iba ak existovali mimo samotného textu?
        # V Gui.int / Engine.int zachováme pôvodnú hodnotu rhs (okrem koncového \r z CRLF, ktoré splitlines už odstránil)
        if not rhs.strip():
            out_lines.append(line)
            continue
        extracted.append(rhs)
        if translator_map is not None:
            tr = translator_map.get(escape_line(rhs))
            if tr is not None and tr != rhs:
                safe_tr = _sanitize_ini_value(tr)
                out_lines.append(f"{lhs}={safe_tr}")
                changed = True
                continue
        out_lines.append(line)

    return extracted, "\r\n".join(out_lines) + ("\r\n" if out_lines else ""), changed


# ---------------------------------------------------------------------------
# Generátor overlay súborov z ConfigINI.IBF (pre jazyky bez vlastnej kópie v .lbf,
# najmä 'int' + budúce nové záznamy pridané v aktualizáciách)
# ---------------------------------------------------------------------------

def _parse_ini_sections_preserve_multi(text: str) -> List[Tuple[str, List[Tuple[str, str]]]]:
    sections: List[Tuple[str, List[Tuple[str, str]]]] = []
    cur_name: Optional[str] = None
    cur_items: List[Tuple[str, str]] = []
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            if cur_name is not None:
                sections.append((cur_name, cur_items))
            cur_name = s[1:-1].strip()
            cur_items = []
        elif "=" in raw_line and cur_name is not None:
            k, v = raw_line.split("=", 1)
            cur_items.append((k.strip(), v.strip()))
    if cur_name is not None:
        sections.append((cur_name, cur_items))
    return sections


def _strip_quotes(val: str) -> str:
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        return val[1:-1]
    return val


def _extract_struct_field(struct_val: str, field_name: str) -> Optional[str]:
    m = re.search(rf'(?i)\b{re.escape(field_name)}\s*=\s*"([^"]*)"', struct_val)
    return m.group(1) if m else None


def build_configini_overlay_files(
    pc_dir: pathlib.Path, lang: str
) -> Dict[str, Tuple[str, str]]:
    """
    Z ConfigINI.IBF vygeneruje syntetické .<lang> texty pre sekcie, ktoré engine
    v BioShock načítava z Localized<lang>.lbf (Quests, NarrativeCollectible/s, Bindings,
    Weapons, Bathysphere, Spawning). Takto fungujú aj novinky z decembra 2026
    (NarrativeCollectible.ini) a prípadné ďalšie aktualizácie bez úprav .exe alebo .bsm.
    Vráti mapu lower_filename -> (presny_nazov_suboru, obsah).
    """
    ibf_path = pc_dir / "ConfigINI.IBF"
    if not ibf_path.is_file():
        return {}

    ibf_entries = {name.lower(): decode_text_payload(raw) for name, raw in parse_lbf(ibf_path)}
    generated: Dict[str, Tuple[str, str]] = {}
    ext = lang.lower()

    def reg(proper_name: str, text_content: str) -> None:
        generated[proper_name.lower()] = (proper_name, text_content)

    # 1. Quests.<lang>
    if "quests.ini" in ibf_entries:
        quest_keys = {
            "friendlyname",
            "description",
            "completeddescription",
            "completedobjectivedescription",
            "levelfriendlyname",
            "objectivedescription",
            "completemessage",
            "objectivemessage",
        }
        lines: List[str] = []
        for sec, items in _parse_ini_sections_preserve_multi(ibf_entries["quests.ini"]):
            if sec.lower() == "shockgame.questmanager":
                continue
            hints: List[str] = []
            sec_lines: List[str] = []
            for k, v in items:
                kl = k.lower()
                if kl in quest_keys:
                    val = _strip_quotes(v)
                    if val.strip():
                        sec_lines.append(f'{kl}="{_escape_for_unreal_quoted(val)}"')
                elif kl == "questhints":
                    ht = _extract_struct_field(v, "Text")
                    if ht and ht.strip():
                        hints.append(f'(Text="{_escape_for_unreal_quoted(ht)}")')
            if hints:
                sec_lines.append("questhints=(" + ",".join(hints) + ")")
            if sec_lines:
                lines.append(f"[{sec}]")
                lines.extend(sec_lines)
                lines.append("")
        if lines:
            reg(f"Quests.{ext}", "\r\n".join(lines) + "\r\n")

    # 2. NarrativeCollectibles.<lang> & NarrativeCollectible.<lang> (nový obsah Legacy Edition 2026)
    if "narrativecollectible.ini" in ibf_entries:
        item_lines: List[str] = []
        entry_lines: List[str] = []
        for sec, items in _parse_ini_sections_preserve_multi(
            ibf_entries["narrativecollectible.ini"]
        ):
            if sec.lower().startswith("narrativecollectibles."):
                short_sec = sec.split(".", 1)[1]
                sec_out: List[str] = []
                for k, v in items:
                    kl = k.lower()
                    if kl in ("friendlyname", "useverbtext"):
                        val = _strip_quotes(v)
                        if val.strip():
                            sec_out.append(f'{kl}="{_escape_for_unreal_quoted(val)}"')
                if sec_out:
                    item_lines.append(f"[{short_sec}]")
                    item_lines.extend(sec_out)
                    item_lines.append("")
            else:
                sec_out = []
                texts: List[str] = []
                for k, v in items:
                    kl = k.lower()
                    if kl in ("type", "friendlyname"):
                        val = _strip_quotes(v)
                        if val.strip():
                            sec_out.append(f'{kl}="{_escape_for_unreal_quoted(val)}"')
                    elif kl == "text":
                        val = _strip_quotes(v)
                        if val.strip():
                            texts.append(f'"{_escape_for_unreal_quoted(val)}"')
                if texts:
                    sec_out.append("text=(" + ",".join(texts) + ")")
                if sec_out:
                    entry_lines.append(f"[{sec}]")
                    entry_lines.extend(sec_out)
                    entry_lines.append("")
        if item_lines:
            reg(f"NarrativeCollectibles.{ext}", "\r\n".join(item_lines) + "\r\n")
        if entry_lines:
            reg(f"NarrativeCollectible.{ext}", "\r\n".join(entry_lines) + "\r\n")

    # 3. bindings.<lang>
    if "bindings.ini" in ibf_entries:
        lines = []
        for sec, items in _parse_ini_sections_preserve_multi(ibf_entries["bindings.ini"]):
            sec_out = []
            for k, v in items:
                if k.lower() == "localizedcommandstring":
                    val = _strip_quotes(v)
                    if val.strip():
                        sec_out.append(f'localizedcommandstring="{_escape_for_unreal_quoted(val)}"')
            if sec_out:
                lines.append(f"[{sec}]")
                lines.extend(sec_out)
                lines.append("")
        if lines:
            reg(f"bindings.{ext}", "\r\n".join(lines) + "\r\n")

    # 4. weapons.<lang>
    if "weapons.ini" in ibf_entries:
        lines = []
        for sec, items in _parse_ini_sections_preserve_multi(ibf_entries["weapons.ini"]):
            sec_out = []
            descs: List[str] = []
            for k, v in items:
                kl = k.lower()
                if kl in ("friendlyname", "armedfriendlyname", "unarmedfriendlyname", "useverbtext"):
                    val = _strip_quotes(v)
                    if val.strip():
                        sec_out.append(f'{kl}="{_escape_for_unreal_quoted(val)}"')
                elif kl == "description":
                    val = _strip_quotes(v)
                    if val.strip():
                        descs.append(f'"{_escape_for_unreal_quoted(val)}"')
            if len(descs) == 1:
                sec_out.append(f"description={descs[0]}")
            elif len(descs) > 1:
                sec_out.append("description=(" + ",".join(descs) + ")")
            if sec_out:
                lines.append(f"[{sec}]")
                lines.extend(sec_out)
                lines.append("")
        if lines:
            reg(f"weapons.{ext}", "\r\n".join(lines) + "\r\n")

    # 5. bathysphere.<lang>
    if "bathysphere.ini" in ibf_entries:
        lines = []
        for sec, items in _parse_ini_sections_preserve_multi(ibf_entries["bathysphere.ini"]):
            dests: List[str] = []
            for k, v in items:
                if k.lower() == "destinations":
                    title = _extract_struct_field(v, "Title")
                    if title and title.strip():
                        dests.append(f'(Title="{_escape_for_unreal_quoted(title)}")')
            if dests:
                lines.append(f"[{sec}]")
                lines.append("destinations=(" + ",".join(dests) + ")")
                lines.append("")
        if lines:
            reg(f"bathysphere.{ext}", "\r\n".join(lines) + "\r\n")

    # 6. spawning.<lang>
    if "spawning.ini" in ibf_entries:
        lines = []
        for sec, items in _parse_ini_sections_preserve_multi(ibf_entries["spawning.ini"]):
            sec_out = []
            for k, v in items:
                if k.lower() == "friendlyname":
                    val = _strip_quotes(v)
                    if val.strip():
                        sec_out.append(f'friendlyname="{_escape_for_unreal_quoted(val)}"')
            if sec_out:
                lines.append(f"[{sec}]")
                lines.extend(sec_out)
                lines.append("")
        if lines:
            reg(f"spawning.{ext}", "\r\n".join(lines) + "\r\n")

    return generated


def merge_overlay_sections_if_missing(
    existing_text: str, overlay_text: str
) -> str:
    """
    Doplní sekcie z ConfigINI.IBF, ktoré chýbajú v už existujúcom .<lang> súbore
    (napr. keď aktualizácia hry pridá nové questy alebo zberateľské noviny).
    """
    existing_secs = {
        sec.lower() for sec, _ in _parse_ini_sections_preserve_multi(existing_text)
    }
    extra_blocks: List[str] = []
    for sec, items in _parse_ini_sections_preserve_multi(overlay_text):
        if sec.lower() not in existing_secs and items:
            block = [f"[{sec}]"] + [f"{k}={v}" for k, v in items] + [""]
            extra_blocks.extend(block)
    if not extra_blocks:
        return existing_text
    sep = "\r\n" if existing_text.endswith(("\n", "\r")) else "\r\n\r\n"
    return existing_text + sep + "\r\n".join(extra_blocks) + "\r\n"


# ---------------------------------------------------------------------------
# Parser a zapisovač .srt titulkov (BinkMovies\*_<LANG>.srt)
# ---------------------------------------------------------------------------

def process_srt_text(
    text: str,
    translator_map: Optional[Dict[str, str]] = None,
) -> Tuple[List[str], str, bool]:
    extracted: List[str] = []
    out_lines: List[str] = []
    changed = False

    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = norm.split("\n")
    n = len(raw_lines)
    i = 0

    while i < n:
        line = raw_lines[i]
        # Nájdi riadok časovania XX:XX:XX,XXX --> XX:XX:XX,XXX
        if SRT_TIME_RE.match(line):
            out_lines.append(line.rstrip())
            i += 1
            cue_lines: List[str] = []
            while i < n and raw_lines[i].strip() != "":
                cue_lines.append(raw_lines[i])
                i += 1
            if cue_lines:
                cue_joined = "\n".join(cue_lines)
                extracted.append(cue_joined)
                if translator_map is not None:
                    tr = translator_map.get(escape_line(cue_joined))
                    if tr is not None and tr != cue_joined:
                        tr_norm = (
                            tr.replace("\\r\\n", "\n")
                            .replace("\\n", "\n")
                            .replace("\r\n", "\n")
                            .replace("\r", "\n")
                        )
                        out_lines.extend(tr_norm.split("\n"))
                        changed = True
                    else:
                        out_lines.extend(cue_lines)
                else:
                    out_lines.extend(cue_lines)
            continue

        out_lines.append(line.rstrip())
        i += 1

    return extracted, "\r\n".join(out_lines).rstrip("\r\n") + "\r\n", changed


# ---------------------------------------------------------------------------
# Jadro pracovných postupov: Extrakcia, Aktualizácia, Import, Záloha, Balenie
# ---------------------------------------------------------------------------

@dataclass
class ExtractStats:
    lbf_files_count: int = 0
    internal_files_count: int = 0
    overlay_files_count: int = 0
    bsm_pkg_files_count: int = 0
    srt_files_count: int = 0
    raw_strings_count: int = 0
    unique_strings_count: int = 0


def _pick_clean_file(
    rel_from_game: pathlib.Path,
    game_dir: pathlib.Path,
    backup_dirs: Sequence[pathlib.Path],
) -> pathlib.Path:
    """Uprednostní čistý originál zo ZALOHA_ORIGINALOV pred prípadne upraveným súborom v hre."""
    for bdir in backup_dirs:
        cand = bdir / rel_from_game
        if cand.is_file():
            return cand
    return game_dir / rel_from_game


def _get_backup_search_dirs(game_dir: pathlib.Path, work_dir: pathlib.Path) -> List[pathlib.Path]:
    dirs: List[pathlib.Path] = []
    for cand in (work_dir / "ZALOHA_ORIGINALOV", game_dir / "ZALOHA_ORIGINALOV"):
        if cand.is_dir() and cand not in dirs:
            dirs.append(cand)
    return dirs


def _collect_existing_kv_map(texts: Iterable[str]) -> Dict[Tuple[str, str], str]:
    kv: Dict[Tuple[str, str], str] = {}
    for txt in texts:
        cur_sec: Optional[str] = None
        for raw_line in txt.splitlines():
            s = raw_line.strip()
            if not s or s.startswith(";"):
                continue
            if s.startswith("[") and s.endswith("]"):
                cur_sec = s[1:-1].strip().lower()
            elif "=" in raw_line and cur_sec is not None:
                k, v = raw_line.split("=", 1)
                val = _strip_quotes(v.strip())
                if val:
                    kv.setdefault((cur_sec, k.strip().lower()), val)
    return kv


def collect_ordered_unique_lines(
    pc_dir: pathlib.Path,
    lang: str,
    work_dir: Optional[pathlib.Path] = None,
) -> Tuple[List[str], ExtractStats]:
    stats = ExtractStats()
    seen = set()
    ordered_escaped: List[str] = []
    game_dir = pc_dir.parent.parent
    backup_dirs = _get_backup_search_dirs(game_dir, work_dir or get_base_dir())

    def add_raw_strings(items: Iterable[str]) -> None:
        for s in items:
            stats.raw_strings_count += 1
            esc = escape_line(s)
            if esc and esc not in seen:
                seen.add(esc)
                ordered_escaped.append(esc)

    # 1. Localized<lang>*.lbf + doplnenia z ConfigINI.IBF
    lbf_paths = discover_lang_lbf_files(pc_dir, lang)
    if not lbf_paths:
        raise FileNotFoundError(
            f"V priečinku {pc_dir} sa nenašiel žiadny súbor Localized{lang}*.lbf."
        )

    clean_ibf = _pick_clean_file(
        pathlib.Path("ContentBaked") / "pc" / "ConfigINI.IBF", game_dir, backup_dirs
    )
    overlays = build_configini_overlay_files(clean_ibf.parent, lang)
    consumed_overlays = set()
    existing_stems: Set[str] = set()
    gui_int_text = ""
    raw_texts_for_kv: List[str] = []

    for lbf_path in lbf_paths:
        clean_lbf = _pick_clean_file(
            pathlib.Path("ContentBaked") / "pc" / lbf_path.name, game_dir, backup_dirs
        )
        stats.lbf_files_count += 1
        entries = parse_lbf(clean_lbf)
        for name, raw in entries:
            ext = pathlib.Path(name).suffix.lower()
            if ext and ext not in TEXT_EXTENSIONS:
                continue
            stats.internal_files_count += 1
            txt = decode_text_payload(raw)
            name_low = name.lower()
            stem_low = name_low.rsplit(".", 1)[0]
            existing_stems.add(stem_low)
            if stem_low == "gui":
                gui_int_text = txt
            if name_low in overlays:
                _, ov_txt = overlays[name_low]
                txt = merge_overlay_sections_if_missing(txt, ov_txt)
                consumed_overlays.add(name_low)
            raw_texts_for_kv.append(txt)
            raw_strs, _, _ = process_ini_style_text(txt, None)
            add_raw_strings(raw_strs)

    for ov_key, (_, overlay_txt) in overlays.items():
        existing_stems.add(ov_key.rsplit(".", 1)[0])
        if ov_key not in consumed_overlays:
            stats.overlay_files_count += 1
            raw_texts_for_kv.append(overlay_txt)
            raw_strs, _, _ = process_ini_style_text(overlay_txt, None)
            add_raw_strings(raw_strs)

    # 2. Chýbajúce balíky z Maps\*.bsm + predvolených tried (Gui_MAIN, ShockAI, ShockAIClasses, atď.)
    if lang == DEFAULT_LANG:
        existing_kv = _collect_existing_kv_map(raw_texts_for_kv)
        bsm_overlays = build_missing_package_overlays(
            pc_dir=pc_dir,
            existing_stems_lower=existing_stems,
            gui_int_text=gui_int_text,
            existing_kv_english=existing_kv,
            ext=lang,
            sanitize_fn=_sanitize_ini_value,
        )
        for _, (_, bsm_txt) in sorted(bsm_overlays.items()):
            stats.bsm_pkg_files_count += 1
            raw_strs, _, _ = process_ini_style_text(bsm_txt, None)
            add_raw_strings(raw_strs)

    # 3. BinkMovies\*_<LANG>.srt (vrátane komentárov režiséra a budúcich SRT)
    for srt_path in discover_lang_srt_files(pc_dir, lang):
        clean_srt = _pick_clean_file(
            pathlib.Path("ContentBaked") / "pc" / srt_path.relative_to(pc_dir),
            game_dir,
            backup_dirs,
        )
        stats.srt_files_count += 1
        txt = decode_text_payload(clean_srt.read_bytes())
        raw_strs, _, _ = process_srt_text(txt, None)
        add_raw_strings(raw_strs)

    stats.unique_strings_count = len(ordered_escaped)
    return ordered_escaped, stats


def validate_placeholders(
    pairs: Sequence[Tuple[str, str]]
) -> List[Tuple[int, str, List[str], List[str]]]:
    warnings: List[Tuple[int, str, List[str], List[str]]] = []
    for idx, (orig_esc, tr_esc) in enumerate(pairs, start=1):
        if orig_esc == tr_esc:
            continue
        orig_u = unescape_line(orig_esc)
        tr_u = unescape_line(tr_esc)
        t_orig = Counter(FORMAT_TOKEN_RE.findall(orig_u))
        t_tr = Counter(FORMAT_TOKEN_RE.findall(tr_u))
        if t_orig != t_tr:
            warnings.append(
                (
                    idx,
                    orig_esc[:70],
                    list(t_orig.elements()),
                    list(t_tr.elements()),
                )
            )
    return warnings


def ensure_backup_game(
    game_dir: pathlib.Path,
    work_dir: pathlib.Path,
    rel_from_game_root: Sequence[pathlib.Path],
    user_inis: Sequence[pathlib.Path],
    created_rel_files: Sequence[pathlib.Path],
) -> pathlib.Path:
    backup_dir = work_dir / "ZALOHA_ORIGINALOV"
    manifest_path = backup_dir / "_MANIFEST.json"
    manifest: Dict[str, object] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    for rel in rel_from_game_root:
        src = game_dir / rel
        dst = backup_dir / rel
        if src.is_file() and not dst.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    user_bak_dir = backup_dir / "_USER_APPDATA"
    user_map: Dict[str, str] = dict(manifest.get("user_inis", {}))  # type: ignore[arg-type]
    for idx, ini_p in enumerate(user_inis):
        ini_str = str(ini_p)
        if ini_p.is_file() and ini_str not in user_map:
            user_bak_dir.mkdir(parents=True, exist_ok=True)
            bak_name = f"ini_{idx}_{ini_p.name}"
            bak_file = user_bak_dir / bak_name
            if not bak_file.is_file():
                shutil.copy2(ini_p, bak_file)
            user_map[ini_str] = bak_name

    old_created = set(manifest.get("created_files", []))  # type: ignore[arg-type]
    for rel in created_rel_files:
        rel_str = str(rel).replace("\\", "/")
        if not (backup_dir / rel).is_file():
            old_created.add(rel_str)

    manifest["user_inis"] = user_map
    manifest["created_files"] = sorted(old_created)
    backup_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return backup_dir


def restore_backup(game_dir: pathlib.Path, work_dir: pathlib.Path) -> int:
    backup_dir = work_dir / "ZALOHA_ORIGINALOV"
    if not backup_dir.is_dir():
        raise FileNotFoundError(
            f"Záloha originálnych súborov neexistuje: {backup_dir}"
        )
    restored = 0
    for src in sorted(backup_dir.rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(backup_dir)
        if rel.parts[0] in ("_USER_APPDATA", "_MANIFEST.json"):
            continue
        dst = game_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        restored += 1

    manifest_path = backup_dir / "_MANIFEST.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for ini_orig, bak_name in manifest.get("user_inis", {}).items():
                bak_file = backup_dir / "_USER_APPDATA" / bak_name
                if bak_file.is_file():
                    dst = pathlib.Path(ini_orig)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(bak_file, dst)
                    restored += 1
            for rel_created in manifest.get("created_files", []):
                target = game_dir / pathlib.Path(rel_created)
                if target.is_file():
                    target.unlink()
        except Exception:
            pass
    return restored


def run_extract(pc_dir: pathlib.Path, work_dir: pathlib.Path, lang: str) -> None:
    print(f"\n[1. SPUSTENIE] Extrakcia textov pre jazyk '{lang.upper()}'...")
    lines, stats = collect_ordered_unique_lines(pc_dir, lang, work_dir=work_dir)

    orig_path = work_dir / "ORIGINAL.TXT"
    preklad_path = work_dir / "PREKLAD.TXT"
    write_lines_strict(orig_path, lines)
    write_lines_strict(preklad_path, lines)

    print(f"  Spracované LBF archívy        : {stats.lbf_files_count}")
    print(f"  Vnútorné lokalizačné súbory   : {stats.internal_files_count}")
    print(f"  Doplnené ConfigINI overlaye   : {stats.overlay_files_count}")
    print(f"  Rekonštruované z máp (.bsm)   : {stats.bsm_pkg_files_count}")
    print(f"  Nájdené SRT súbory titulkov   : {stats.srt_files_count}")
    print(f"  Celkom surových textov        : {stats.raw_strings_count}")
    print(f"  Unikátnych riadkov (po dedup.): {stats.unique_strings_count}")
    print("\nVytvorené súbory na preklad (UTF-8):")
    print(f"  - {orig_path}")
    print(f"  - {preklad_path}")
    print("\nPokyny pre prekladateľa:")
    print("  1. Prelož iba riadky v súbore PREKLAD.TXT (ORIGINAL.TXT neupravuj!).")
    print("  2. Zachovaj presný počet riadkov (1 riadok v PREKLAD.TXT = 1 riadok v ORIGINAL.TXT).")
    print("  3. Značky \\\\n / \\\\r v texte zachovaj; v SRT titulkoch znamená \\n nový riadok.")
    print("  4. Po dokončení prekladu spusti tento nástroj znova pre import a vytvorenie balíčka.")


def run_update(pc_dir: pathlib.Path, work_dir: pathlib.Path, lang: str) -> None:
    orig_path = work_dir / "ORIGINAL.TXT"
    preklad_path = work_dir / "PREKLAD.TXT"
    if not (orig_path.is_file() and preklad_path.is_file()):
        raise FileNotFoundError(
            "Pre režim --update musia v pracovnom priečinku existovať ORIGINAL.TXT aj PREKLAD.TXT."
        )

    old_orig = read_lines_strict(orig_path)
    old_tr = read_lines_strict(preklad_path)
    if len(old_orig) != len(old_tr):
        raise ValueError(
            f"Počet riadkov ORIGINAL.TXT ({len(old_orig)}) != PREKLAD.TXT ({len(old_tr)}). "
            "Pred aktualizáciou zosúlaď riadky."
        )

    old_map: Dict[str, str] = {}
    for o, t in zip(old_orig, old_tr):
        if o not in old_map or (old_map[o] == o and t != o):
            old_map[o] = t

    print(f"\n[UPDATE] Kontrolujem nové/zmenené texty hry pre jazyk '{lang.upper()}'...")
    new_orig, stats = collect_ordered_unique_lines(pc_dir, lang, work_dir=work_dir)

    reused = 0
    added = 0
    new_tr: List[str] = []
    for o in new_orig:
        if o in old_map:
            new_tr.append(old_map[o])
            if old_map[o] != o:
                reused += 1
        else:
            new_tr.append(o)
            added += 1

    write_lines_strict(orig_path, new_orig)
    write_lines_strict(preklad_path, new_tr)

    print(f"  Aktuálnych unikátnych textov : {stats.unique_strings_count}")
    print(f"  Prenesených preložených      : {reused}")
    print(f"  Nových nepreložených textov  : {added}")


def _write_community_readme(
    pkg_root: pathlib.Path,
    src_lang: str,
    target_lang: str,
    includes_fonts: bool = True,
    includes_installer_bat: bool = False,
) -> None:
    fonts_line = (
        "  ContentBaked\\pc\\FlashMovies\\*.swf (+ *.swf.gsc) -> opravené fonty (SK + CZ)\r\n"
        if includes_fonts
        else ""
    )
    slo_block = (
        f"  ContentBaked\\pc\\Localized{target_lang}.lbf + BinkMovies\\*_{target_lang.upper()}.srt -> SK/CZ jazykový balík\r\n"
        "  ContentBaked\\pc\\ConfigINI.IBF + Build\\*\\Default.ini -> aktivácia jazyka "
        f"({target_lang})\r\n"
        "  INSTALUJ_PREKLAD.bat -> vytvorí Maps\\*_"
        f"{target_lang}.bsm a nastaví Language={target_lang} v Bioshock.ini\r\n"
        if target_lang != src_lang
        else ""
    )
    step4 = (
        "  4. Spusti priamo v priečinku hry priložený súbor INSTALUJ_PREKLAD.bat\r\n"
        "     (nastaví Language=slo a skopíruje lokalizované mapové obálky bez zmeny uložených pozícií).\r\n"
        if includes_installer_bat and target_lang != src_lang
        else "  4. Uložené pozície zostávajú plne kompatibilné (.bsm mapy hry sa nemenia).\r\n"
    )
    readme_txt = (
        "BioShock: Legacy Collection - Komunitný preklad (SK / CZ)\r\n"
        "==========================================================\r\n\r\n"
        f"Jazyková základňa: {src_lang.upper()} -> Cielový slot: {target_lang.upper()}\r\n\r\n"
        "Obsah balíčka:\r\n"
        "  ContentBaked\\pc\\...   -> preložené súbory (.lbf a BinkMovies\\*.srt)\r\n"
        f"{slo_block}{fonts_line}\r\n"
        "Inštalácia:\r\n"
        "  1. Otvor hlavný priečinok hry (kde sa nachádza ContentBaked a Build).\r\n"
        "  2. Voliteľne si zálohuj pôvodné priečinky ContentBaked a Build.\r\n"
        "  3. Skopíruj celý obsah tohto balíčka (ContentBaked a Build) do hlavného\r\n"
        "     priečinka hry a potvrď prepísanie súborov.\r\n"
        f"{step4}"
    )
    (pkg_root / "INSTALACIA.txt").write_bytes(readme_txt.encode("utf-8"))


def _write_community_installer_bat(
    pkg_root: pathlib.Path, src_lang: str, target_lang: str
) -> None:
    ps_cmd = (
        "$maps = Join-Path $PSScriptRoot 'ContentBaked\\pc\\Maps'; "
        f"$oldU = [Text.Encoding]::Unicode.GetBytes('_{src_lang}' + [char]0); "
        f"$newU = [Text.Encoding]::Unicode.GetBytes('_{target_lang}' + [char]0); "
        f"Get-ChildItem -Path $maps -Filter '*_{src_lang}.bsm' -ErrorAction SilentlyContinue | ForEach-Object {{ "
        f"$base = $_.BaseName.Substring(0, $_.BaseName.Length - {len(src_lang) + 1}); "
        f"$dst = Join-Path $maps ($base + '_{target_lang}.bsm'); "
        "$bytes = [IO.File]::ReadAllBytes($_.FullName); "
        "$idx = -1; "
        "for($i=0; $i -le $bytes.Length - $oldU.Length; $i++){ "
        "$ok=$true; for($j=0;$j -lt $oldU.Length;$j++){ if($bytes[$i+$j] -ne $oldU[$j]){ $ok=$false; break } } "
        "if($ok){ $idx=$i; break } } "
        "if($idx -ge 0){ [Array]::Copy($newU, 0, $bytes, $idx, $newU.Length) } "
        "[IO.File]::WriteAllBytes($dst, $bytes); Write-Host ('  OK: ' + (Split-Path -Leaf $dst)) }; "
        "$roots = @((Join-Path $env:APPDATA 'My Games'), $env:APPDATA); "
        "foreach($r in $roots){ if(Test-Path $r){ Get-ChildItem -Path $r -Recurse -Filter 'Bioshock.ini' -ErrorAction SilentlyContinue | ForEach-Object { "
        "if($_.FullName -notmatch 'bioshock 2'){ "
        "$txt = Get-Content -Raw -Path $_.FullName; "
        "$txt = [regex]::Replace($txt, '(?m)^Language=.*$', 'Language="
        + target_lang
        + "'); "
        "[IO.File]::WriteAllText($_.FullName, $txt); Write-Host ('  INI: ' + $_.FullName) } } } }"
    )
    bat = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "echo BioShock: Legacy Collection - Aktivacia SK/CZ prekladu...\r\n"
        f'powershell -NoProfile -ExecutionPolicy Bypass -Command "{ps_cmd}"\r\n'
        "echo Hotovo! Hru mozes spustit.\r\n"
        "pause\r\n"
    )
    (pkg_root / "INSTALUJ_PREKLAD.bat").write_bytes(bat.encode("utf-8"))


def _finalize_package_and_install(
    game_dir: pathlib.Path,
    pc_dir: pathlib.Path,
    work_dir: pathlib.Path,
    pkg_dir: pathlib.Path,
    rel_from_game_root: Sequence[pathlib.Path],
    created_extra_rel: Sequence[pathlib.Path],
    zip_name: str,
    no_install: bool,
    src_lang: str,
    target_lang: str,
) -> None:
    zip_path = work_dir / zip_name
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(pkg_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(pkg_dir))

    print(f"  Balíček (priečinok)           : {pkg_dir}")
    print(f"  Balíček (ZIP archív)          : {zip_path}")

    if no_install:
        print("  Inštalácia do hry             : PRESKOČENÁ (--no-install)")
        return

    user_inis = find_user_bioshock_inis()
    extra_created = list(created_extra_rel)
    if target_lang != src_lang and len(target_lang) == len(src_lang):
        for src_bsm in sorted((pc_dir / "Maps").glob(f"*_{src_lang}.bsm")):
            stem_base = src_bsm.stem[: -(len(src_lang) + 1)]
            extra_created.append(
                pathlib.Path("ContentBaked") / "pc" / "Maps" / f"{stem_base}_{target_lang}.bsm"
            )

    backup_dir = ensure_backup_game(
        game_dir=game_dir,
        work_dir=work_dir,
        rel_from_game_root=rel_from_game_root,
        user_inis=user_inis,
        created_rel_files=extra_created,
    )

    installed = 0
    for rel in rel_from_game_root:
        src = pkg_dir / rel
        dst = game_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        installed += 1

    if target_lang != src_lang:
        maps_created = generate_localized_audio_maps(
            pc_dir / "Maps", src_lang, target_lang
        )
        installed += len(maps_created)
        for ini_p in user_inis:
            try:
                old_txt = ini_p.read_text(encoding="utf-8", errors="ignore")
                new_txt = patch_default_ini_text(old_txt, target_lang)
                if new_txt != old_txt:
                    ini_p.write_text(new_txt, encoding="utf-8")
                    print(f"  Aktualizovaný profil hry      : {ini_p} (Language={target_lang})")
            except OSError:
                pass

    print(f"  Záloha originálov             : {backup_dir}")
    print(f"  Nainštalovaných do hry        : {installed} súborov ({game_dir})")


def run_fonts_only(
    game_dir: pathlib.Path,
    pc_dir: pathlib.Path,
    work_dir: pathlib.Path,
    lang: str,
    no_install: bool,
) -> None:
    print("\n[FONTY] Opravujem herné fonty (SWF + .swf.gsc) pre SK + CZ diakritiku...")
    pkg_dir = work_dir / "BALICEK_NA_ZDIELANIE"
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_pc_dir = pkg_dir / "ContentBaked" / "pc"
    pkg_pc_dir.mkdir(parents=True, exist_ok=True)

    backup_dirs = _get_backup_search_dirs(game_dir, work_dir)
    clean_pc_for_fonts = pc_dir
    for bdir in backup_dirs:
        if (bdir / "ContentBaked" / "pc" / "FlashMovies" / "fonts.swf").is_file():
            clean_pc_for_fonts = bdir / "ContentBaked" / "pc"
            break

    fstats = patch_all_game_fonts(clean_pc_for_fonts, pkg_pc_dir)
    _write_community_readme(pkg_dir, lang, lang, includes_fonts=True)

    print(f"  Skontrolovaných SWF+GSC párov : {fstats.swf_scanned}")
    print(f"  Upravených SWF+GSC párov      : {fstats.swf_patched}")
    print(f"  Opravených fontov             : {fstats.fonts_patched}")
    print(f"  Doplnených/opravených glyfov  : {fstats.glyphs_fixed_or_added}")

    rel_game = [pathlib.Path("ContentBaked") / "pc" / r for r in fstats.rel_paths]
    _finalize_package_and_install(
        game_dir=game_dir,
        pc_dir=pc_dir,
        work_dir=work_dir,
        pkg_dir=pkg_dir,
        rel_from_game_root=rel_game,
        created_extra_rel=[],
        zip_name=f"{PACKAGE_PREFIX}_FONTY_SK_CZ.zip",
        no_install=no_install,
        src_lang=lang,
        target_lang=lang,
    )


def run_import(
    game_dir: pathlib.Path,
    pc_dir: pathlib.Path,
    work_dir: pathlib.Path,
    lang: str,
    target_lang: str,
    no_install: bool,
    no_fonts: bool = False,
) -> None:
    orig_path = work_dir / "ORIGINAL.TXT"
    preklad_path = work_dir / "PREKLAD.TXT"

    print(f"\n[2. SPUSTENIE] Import prekladu pre jazyk '{lang.upper()}'...")
    orig_lines = read_lines_strict(orig_path)
    tr_lines = read_lines_strict(preklad_path)

    if len(orig_lines) != len(tr_lines):
        raise ValueError(
            f"CHYBA: Počet riadkov sa nezhoduje!\n"
            f"  ORIGINAL.TXT: {len(orig_lines)} riadkov\n"
            f"  PREKLAD.TXT : {len(tr_lines)} riadkov\n"
            "Oprav zarovnanie riadkov a spusti nástroj znova."
        )

    pairs = list(zip(orig_lines, tr_lines))
    translator_map: Dict[str, str] = {}
    translated_lines_count = 0
    for o_esc, t_esc in pairs:
        if o_esc not in translator_map or t_esc != o_esc:
            translator_map[o_esc] = unescape_line(t_esc)
        if t_esc != o_esc:
            translated_lines_count += 1

    print(f"  Načítaných párov riadkov      : {len(pairs)}")
    print(f"  Zmenených (preložených)       : {translated_lines_count}")

    # Kontrola značiek (%s, {0}, <Mapping=...>)
    warnings = validate_placeholders(pairs)
    if warnings:
        print(
            f"\n  [UPOZORNENIE] Nájdených {len(warnings)} rozdielov vo formátovacích značkách:"
        )
        for ln, preview, t_o, t_t in warnings[:10]:
            print(f"    Riadok {ln}: '{preview}'")
            print(f"      ORIG: {t_o} | PREKLAD: {t_t}")
        if len(warnings) > 10:
            print(f"    ... a ďalších {len(warnings) - 10} upozornení.")

    pkg_dir = work_dir / "BALICEK_NA_ZDIELANIE"
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_pc_dir = pkg_dir / "ContentBaked" / "pc"
    pkg_pc_dir.mkdir(parents=True, exist_ok=True)

    backup_dirs = _get_backup_search_dirs(game_dir, work_dir)
    clean_ibf = _pick_clean_file(
        pathlib.Path("ContentBaked") / "pc" / "ConfigINI.IBF", game_dir, backup_dirs
    )
    overlays = build_configini_overlay_files(clean_ibf.parent, lang)
    consumed_overlays = set()
    rel_game_outputs: List[pathlib.Path] = []
    created_extra_rel: List[pathlib.Path] = []
    files_changed_count = 0

    lbf_paths = discover_lang_lbf_files(pc_dir, lang)
    if not lbf_paths:
        raise FileNotFoundError(
            f"V priečinku {pc_dir} sa nenašiel žiadny súbor Localized{lang}*.lbf."
        )
    # Nečítaj už existujúci Localized<target_lang>.lbf ak bol predtým vygenerovaný a lang != target_lang
    if target_lang != lang:
        lbf_paths = [
            p for p in lbf_paths if not p.name.lower().startswith(f"localized{target_lang}")
        ]

    use_lang_slot = target_lang != lang
    print(
        f"  Cieľový jazykový slot hry     : {target_lang.upper()}"
        + (" (plný LoadLocalized režim)" if use_lang_slot else "")
    )

    existing_stems: Set[str] = set()
    gui_int_text = ""
    raw_texts_for_kv: List[str] = []
    all_int_entries_clean: List[Tuple[str, bytes, bool]] = []  # (name, payload, changed_or_merged)

    for idx, lbf_path in enumerate(lbf_paths):
        clean_lbf = _pick_clean_file(
            pathlib.Path("ContentBaked") / "pc" / lbf_path.name, game_dir, backup_dirs
        )
        orig_entries = parse_lbf(clean_lbf)
        new_entries: List[Tuple[str, bytes]] = []
        target_entries: List[Tuple[str, bytes]] = []
        lbf_modified = False

        for name, raw in orig_entries:
            ext = pathlib.Path(name).suffix.lower()
            if ext and ext not in TEXT_EXTENSIONS:
                new_entries.append((name, raw))
                target_entries.append((name, raw))
                continue
            name_low = name.lower()
            stem = name.rsplit(".", 1)[0]
            stem_low = stem.lower()
            existing_stems.add(stem_low)

            txt = decode_text_payload(raw)
            if stem_low == "gui" and not gui_int_text:
                gui_int_text = txt
            merged_from_overlay = False
            if name_low in overlays:
                _, ov_txt = overlays[name_low]
                merged_txt = merge_overlay_sections_if_missing(txt, ov_txt)
                if merged_txt != txt:
                    txt = merged_txt
                    merged_from_overlay = True
                consumed_overlays.add(name_low)

            raw_texts_for_kv.append(txt)
            _, updated_txt, changed = process_ini_style_text(txt, translator_map)
            if changed or merged_from_overlay:
                encoded = encode_utf16_bom_crlf(updated_txt)
                new_entries.append((name, encoded))
                lbf_modified = True
            else:
                encoded = raw
                new_entries.append((name, raw))

            if use_lang_slot:
                tgt_name = f"{stem}.{target_lang}"
                # Pre target_lang zápis vždy ako UTF-16LE BOM so sanitizovanými riadkami
                tgt_payload = (
                    encoded
                    if encoded.startswith(b"\xff\xfe")
                    else encode_utf16_bom_crlf(updated_txt)
                )
                target_entries.append((tgt_name, tgt_payload))

        if idx == 0:
            # 1. ConfigINI overlaye (Quests, NarrativeCollectible/s, bindings, weapons, bathysphere, spawning)
            for ov_key, (ov_name, ov_txt) in overlays.items():
                ov_stem = ov_name.rsplit(".", 1)[0]
                existing_stems.add(ov_stem.lower())
                raw_texts_for_kv.append(ov_txt)
                if ov_key not in consumed_overlays:
                    _, updated_ov, changed = process_ini_style_text(ov_txt, translator_map)
                    ov_bytes = encode_utf16_bom_crlf(updated_ov)
                    if changed:
                        new_entries.append((ov_name, ov_bytes))
                        lbf_modified = True
                    if use_lang_slot:
                        target_entries.append((f"{ov_stem}.{target_lang}", ov_bytes))

            # 2. Chýbajúce balíky z Maps\*.bsm + tried (Gui_MAIN, ShockAI, ShockAIClasses, atď.)
            if lang == DEFAULT_LANG:
                existing_kv = _collect_existing_kv_map(raw_texts_for_kv)
                bsm_overlays = build_missing_package_overlays(
                    pc_dir=pc_dir,
                    existing_stems_lower=existing_stems,
                    gui_int_text=gui_int_text,
                    existing_kv_english=existing_kv,
                    ext=lang,
                    sanitize_fn=_sanitize_ini_value,
                )
                for _, (bsm_name, bsm_txt) in sorted(bsm_overlays.items()):
                    bsm_stem = bsm_name.rsplit(".", 1)[0]
                    _, updated_bsm, changed = process_ini_style_text(bsm_txt, translator_map)
                    bsm_bytes = encode_utf16_bom_crlf(updated_bsm)
                    if changed:
                        new_entries.append((bsm_name, bsm_bytes))
                        lbf_modified = True
                    if use_lang_slot:
                        target_entries.append((f"{bsm_stem}.{target_lang}", bsm_bytes))

        # Zapíš pôvodný <lang>.lbf (opravený fallback)
        out_rel_src = pathlib.Path("ContentBaked") / "pc" / lbf_path.name
        out_path_src = pkg_dir / out_rel_src
        if lbf_modified:
            out_path_src.write_bytes(write_lbf(new_entries))
            files_changed_count += 1
        else:
            shutil.copy2(clean_lbf, out_path_src)
        rel_game_outputs.append(out_rel_src)

        # Zapíš cieľový Localized<target_lang>.lbf (napr. Localizedslo.lbf)
        if use_lang_slot:
            tgt_lbf_name = lbf_path.name.lower().replace(
                f"localized{lang}", f"Localized{target_lang}", 1
            )
            out_rel_tgt = pathlib.Path("ContentBaked") / "pc" / tgt_lbf_name
            (pkg_dir / out_rel_tgt).write_bytes(write_lbf(target_entries))
            rel_game_outputs.append(out_rel_tgt)
            created_extra_rel.append(out_rel_tgt)
            files_changed_count += 1

    # SRT súbory komentárov a titulkov
    for srt_path in discover_lang_srt_files(pc_dir, lang):
        rel_srt = srt_path.relative_to(pc_dir)
        clean_srt = _pick_clean_file(
            pathlib.Path("ContentBaked") / "pc" / rel_srt, game_dir, backup_dirs
        )
        txt = decode_text_payload(clean_srt.read_bytes())
        _, updated_srt, changed = process_srt_text(txt, translator_map)
        out_srt_bytes = encode_utf16_bom_crlf(updated_srt)

        if changed:
            rel_src_srt = pathlib.Path("ContentBaked") / "pc" / rel_srt
            out_srt = pkg_dir / rel_src_srt
            out_srt.parent.mkdir(parents=True, exist_ok=True)
            out_srt.write_bytes(out_srt_bytes)
            files_changed_count += 1
            rel_game_outputs.append(rel_src_srt)

        if use_lang_slot:
            # Skopíruj všetky *_<LANG>.srt ako *_<TARGET>.srt
            tgt_srt_name = re.sub(
                rf"_{re.escape(lang)}(\.srt)$",
                f"_{target_lang.upper()}\\1",
                srt_path.name,
                flags=re.IGNORECASE,
            )
            rel_tgt_srt = pathlib.Path("ContentBaked") / "pc" / rel_srt.parent / tgt_srt_name
            out_tgt_srt = pkg_dir / rel_tgt_srt
            out_tgt_srt.parent.mkdir(parents=True, exist_ok=True)
            out_tgt_srt.write_bytes(out_srt_bytes)
            rel_game_outputs.append(rel_tgt_srt)
            created_extra_rel.append(rel_tgt_srt)
            if changed:
                files_changed_count += 1

    # Aktivácia jazyka v ConfigINI.IBF + Build\*\Default.ini pri použití target_lang != lang
    if use_lang_slot and clean_ibf.is_file():
        ibf_orig = parse_lbf(clean_ibf)
        ibf_new: List[Tuple[str, bytes]] = []
        ibf_changed = False
        for nm, raw in ibf_orig:
            if nm.lower() == "default.ini":
                patched_ini = patch_default_ini_text(decode_text_payload(raw), target_lang)
                ibf_new.append((nm, patched_ini.encode("utf-8")))
                ibf_changed = True
            else:
                ibf_new.append((nm, raw))
        if ibf_changed:
            rel_ibf = pathlib.Path("ContentBaked") / "pc" / "ConfigINI.IBF"
            (pkg_dir / rel_ibf).write_bytes(write_lbf(ibf_new))
            rel_game_outputs.append(rel_ibf)
            files_changed_count += 1

        for def_ini in find_game_default_inis(game_dir):
            rel_ini = def_ini.relative_to(game_dir)
            clean_ini = _pick_clean_file(rel_ini, game_dir, backup_dirs)
            patched_ini = patch_default_ini_text(
                decode_text_payload(clean_ini.read_bytes()), target_lang
            )
            out_ini = pkg_dir / rel_ini
            out_ini.parent.mkdir(parents=True, exist_ok=True)
            out_ini.write_bytes(patched_ini.encode("utf-8"))
            rel_game_outputs.append(rel_ini)
            files_changed_count += 1

    if not no_fonts:
        print("\n[FONTY] Opravujem herné fonty (SWF + .swf.gsc) pre SK + CZ diakritiku...")
        clean_pc_for_fonts = pc_dir
        for bdir in backup_dirs:
            if (bdir / "ContentBaked" / "pc" / "FlashMovies" / "fonts.swf").is_file():
                clean_pc_for_fonts = bdir / "ContentBaked" / "pc"
                break
        fstats = patch_all_game_fonts(clean_pc_for_fonts, pkg_pc_dir)
        rel_game_outputs.extend(
            pathlib.Path("ContentBaked") / "pc" / r for r in fstats.rel_paths
        )
        print(
            f"  Fonty: opravených {fstats.swf_patched}/{fstats.swf_scanned} SWF+GSC párov "
            f"({fstats.fonts_patched} fontov, {fstats.glyphs_fixed_or_added} glyfov)"
        )
    else:
        print("\n[FONTY] Oprava fontov preskočená (--no-fonts).")

    if use_lang_slot:
        _write_community_installer_bat(pkg_dir, lang, target_lang)

    _write_community_readme(
        pkg_dir,
        lang,
        target_lang,
        includes_fonts=not no_fonts,
        includes_installer_bat=use_lang_slot,
    )
    print(f"  Upravených/vytvorených súborov: {files_changed_count}")

    _finalize_package_and_install(
        game_dir=game_dir,
        pc_dir=pc_dir,
        work_dir=work_dir,
        pkg_dir=pkg_dir,
        rel_from_game_root=rel_game_outputs,
        created_extra_rel=created_extra_rel,
        zip_name=f"{PACKAGE_PREFIX}_{lang.upper()}.zip",
        no_install=no_install,
        src_lang=lang,
        target_lang=target_lang,
    )


# ---------------------------------------------------------------------------
# CLI vstupný bod
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="BioShock: Legacy Collection - Lokalizačný nástroj (Flego)"
    )
    p.add_argument(
        "dropped_path",
        nargs="?",
        help="Voliteľná cesta k priečinku hry (napr. pri pretiahnutí priečinka na .exe).",
    )
    p.add_argument("--game-dir", help="Cesta ku koreňovému priečinku hry BioShock.")
    p.add_argument(
        "--work-dir",
        help="Pracovný priečinok pre ORIGINAL.TXT, PREKLAD.TXT a BALICEK_NA_ZDIELANIE.",
    )
    p.add_argument(
        "--lang",
        default=DEFAULT_LANG,
        help="Zdrojový kód jazyka na extrakciu/import (predvolene: int). Napr. int, deu, fra, esp.",
    )
    p.add_argument(
        "--target-lang",
        default=None,
        help="Cieľový kód jazyka v hre (predvolene: slo pri --lang int, aby hra načítala všetky preklady).",
    )
    p.add_argument(
        "--list-langs",
        action="store_true",
        help="Vypíše všetky dostupné jazyky nájdené v priečinku hry.",
    )
    p.add_argument(
        "--update",
        action="store_true",
        help="Aktualizuje ORIGINAL.TXT a PREKLAD.TXT po aktualizácii hry (zachová existujúci preklad).",
    )
    p.add_argument(
        "--restore",
        action="store_true",
        help="Obnoví originálne herné súbory zo ZALOHA_ORIGINALOV.",
    )
    p.add_argument(
        "--no-install",
        action="store_true",
        help="Vytvorí iba BALICEK_NA_ZDIELANIE a ZIP bez prepísania súborov v hre.",
    )
    p.add_argument(
        "--no-fonts",
        action="store_true",
        help="Pri importe preskočí opravu herných fontov (.swf + .swf.gsc).",
    )
    p.add_argument(
        "--fonts-only",
        action="store_true",
        help="Opraví iba herné fonty pre SK + CZ diakritiku (bez potreby PREKLAD.TXT).",
    )
    p.add_argument(
        "--no-pause",
        action="store_true",
        help="Nečaká na stlačenie ENTER na konci behu.",
    )
    return p


def main() -> int:
    init_console()
    print_banner()

    parser = build_arg_parser()
    args = parser.parse_args()

    work_dir = pathlib.Path(args.work_dir).resolve() if args.work_dir else get_base_dir()
    work_dir.mkdir(parents=True, exist_ok=True)
    explicit_game = args.game_dir or args.dropped_path

    try:
        game_dir = auto_detect_game_dir(explicit_game, work_dir, args.no_pause)
        pc_dir = game_dir / "ContentBaked" / "pc"
        print(f"  Priečinok hry      : {game_dir}")
        print(f"  Pracovný priečinok : {work_dir}")

        avail_langs = discover_languages(pc_dir)
        if args.list_langs:
            print("\nDostupné jazyky v ContentBaked\\pc:")
            for code in avail_langs:
                desc = LANG_NAMES.get(code, "Jazykový balík")
                print(f"  - {code:<5s} : {desc}")
            pause_exit(args.no_pause, 0)
            return 0

        lang = args.lang.strip().lower()
        if lang not in avail_langs:
            print(
                f"\n[CHYBA] Jazyk '{lang}' sa v hre nenašiel. Dostupné: {', '.join(avail_langs)}"
            )
            pause_exit(args.no_pause, 1)
            return 1

        if args.restore:
            restored = restore_backup(game_dir, work_dir)
            print(f"\n[OBNOVA] Obnovených {restored} originálnych súborov pre {game_dir}.")
            pause_exit(args.no_pause, 0)
            return 0

        if args.update:
            run_update(pc_dir, work_dir, lang)
            pause_exit(args.no_pause, 0)
            return 0

        if args.fonts_only:
            run_fonts_only(game_dir, pc_dir, work_dir, lang, args.no_install)
            pause_exit(args.no_pause, 0)
            return 0

        orig_path = work_dir / "ORIGINAL.TXT"
        preklad_path = work_dir / "PREKLAD.TXT"

        if orig_path.is_file() and preklad_path.is_file():
            target_lang = (
                args.target_lang.strip().lower()
                if args.target_lang
                else (DEFAULT_COMMUNITY_TARGET_LANG if lang == DEFAULT_LANG else lang)
            )
            run_import(
                game_dir,
                pc_dir,
                work_dir,
                lang,
                target_lang,
                args.no_install,
                no_fonts=args.no_fonts,
            )
        else:
            run_extract(pc_dir, work_dir, lang)

        pause_exit(args.no_pause, 0)
        return 0

    except Exception as exc:
        print(f"\n[CHYBA] {exc}")
        traceback.print_exc()
        pause_exit(args.no_pause, 1)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
