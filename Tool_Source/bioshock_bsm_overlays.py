#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
BioShock: Legacy Collection - Extrakcia chýbajúcich balíkov z Maps\*.bsm + aktivácia jazyka `slo`
Autor nástroja: Flego

Funkcie:
1. V pôvodnom `Localizedint.lbf` chýba 67 lokalizačných balíkov (oproti `Localizeddeu/fra/esp/ita.lbf`),
   napr. `Gui_MAIN`, `ShockAI`, `ShockAIClasses`, `Transient`, `Gen_Containers`, `VengeanceShared`,
   `Prefabs`, `Gen_Signs`, `Med_signs`, `Rec_signs`, `Sci_Signs`, `Scripting`, `AIAttachments`,
   `AnimatedDecorClasses`, `FXClass` atď. Tento modul ich rekonštruuje v čistej angličtine z:
   - existujúcich `.int` a `ConfigINI.IBF` súborov (vrátane `Gui_MAIN` z `Gui.int`),
   - serializovaných `StrProperty` vlastností v 21 základných mapách `Maps\*.bsm`,
   - overenej tabuľky predvolených anglických názvov tried UE2.5 (`Booty` -> Corpse / SEARCH, atď.).
   Nikdy nepoužíva cudzojazyčný text ako zálohu.
2. Pomocné funkcie pre aktiváciu natívneho jazykového slotu `slo` (`Default.ini`, `ConfigINI.IBF`,
   používateľský `Bioshock.ini` a `Maps\*_slo.bsm`), aby engine v `BioshockHD.exe` nepreskakoval
   `UObject::LoadLocalized()` pri `GLanguage == "int"`.
"""

from __future__ import annotations

import os
import pathlib
import re
import struct
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Autoritatívne anglické defaulty tried/objektov, ktoré nie sú serializované v Maps\*.bsm
CLASS_ENGLISH_DEFAULTS: Dict[Tuple[str, str], str] = {
    # --- ShockAI ---
    ("aiweapon", "friendlyname"): "Default AI Weapon Name",
    ("aiweapon", "useverbtext"): "PICK UP",
    ("assassin", "friendlyname"): "Houdini Splicer",
    ("assassinmeleeweapon", "friendlyname"): "Club",
    ("assassinmeleeweapon", "useverbtext"): "SEARCH",
    ("atlas", "friendlyname"): "Fontaine",
    ("atlas", "useverbtext"): "Harvest ADAM.",
    ("booty", "friendlyname"): "Corpse",
    ("booty", "useverbtext"): "SEARCH",
    ("ceilingcrawler", "friendlyname"): "Spider Splicer",
    ("electrifiedmeleethugclub", "friendlyname"): "Electrified Club",
    ("gatherer", "useverbtext"): "Rescue",
    ("gatherervent", "friendlyname"): "Little Sister Vent",
    ("gatherervent", "useverbtext"): "SUMMON A LITTLE SISTER",
    ("grenadiergrenadeweapon", "friendlyname"): "Grenade",
    ("grenadiergrenadeweapon", "useverbtext"): "SEARCH",
    ("grenadierlivegrenadeweapon", "friendlyname"): "Grenade",
    ("grenadierlivegrenadeweapon", "useverbtext"): "SEARCH",
    ("grenadiermolotovweapon", "friendlyname"): "Molotov Cocktail",
    ("grenadiersmokegrenadeweapon", "friendlyname"): "Smoke Grenade",
    ("grenadiersmokegrenadeweapon", "useverbtext"): "SEARCH",
    ("mediumsecuritybot", "dormantstring"): "Broken Security Bot",
    ("mediumsecuritybot", "deactivatedstring"): "Deactivated Security Bot",
    ("mediumsecuritybot", "friendlyname"): "Security Bot",
    ("meleethugclub", "friendlyname"): "Club",
    ("meleethugclub", "useverbtext"): "SCAVENGE",
    ("rangedaggressormachinegun", "friendlyname"): "Machine Gun",
    ("rangedaggressormachinegun", "useverbtext"): "SEARCH",
    ("rangedaggressorpistolweapon", "friendlyname"): "Pistol",
    ("rangedaggressorpistolweapon", "useverbtext"): "SEARCH",
    ("rosiegrenadeweapon", "friendlyname"): "Grenade",
    ("rosiegrenadeweapon", "useverbtext"): "SEARCH",
    ("rosierangedweapon", "friendlyname"): "Rivet Gun",
    ("rosierangedweapon", "useverbtext"): "SEARCH",
    ("securitybot", "dormantstring"): "Set in AI.ini SecurityBot (Dormant)",
    ("securitybot", "deactivatedstring"): "Set in AI.ini SecurityBot (Deactivated)",
    ("securitybot", "deactivateuseverbstring"): "Deactivate",
    ("securitybot", "activateuseverbstring"): "Reactivate",
    ("securitybot", "hackingsuccessfeedbacktext"): "Hacked Security Bots are on your side, and will attack your enemies.",
    ("securitybot", "corpsestring"): "Destroyed Bot",
    ("securitycameradeadbody", "friendlyname"): "Destroyed Security Camera",
    ("shockai", "friendlyname"): "FriendlyName not set for this AI in AI.ini",
    ("shockai", "useverbtext"): "SEARCH",
    ("shockai", "collectcrossbowsverbtext"): "COLLECT BOLTS",
    ("shockai", "corpsestring"): "Corpse",
    ("turret", "hackingsuccessfeedbacktext"): "Hacking a Turret successfully makes it work for the Player.",
    ("turret", "corpsestring"): "Destroyed Turret",
    ("turretrpgammo", "friendlyname"): "Heat Seeking RPG",
    # --- ShockAIClasses ---
    ("spawnedbouncer", "friendlyname"): "Bouncer",
    ("spawnedbouncerelite", "friendlyname"): "Elite Bouncer",
    ("spawnedelectrifiedmeleethug", "friendlyname"): "Thuggish Splicer",
    ("spawnedgatherer", "friendlyname"): "Little Sister",
    ("spawnedgrenadier", "friendlyname"): "Nitro Splicer",
    ("spawnedmeleethug", "friendlyname"): "Thuggish Splicer",
    ("spawnedmolotovgrenadier", "friendlyname"): "Nitro Splicer",
    ("spawnedplayerescortedgatherer", "friendlyname"): "Little Sister",
    ("spawnedrangedaggressorpistol", "friendlyname"): "Leadhead Splicer",
    ("spawnedrangedaggressorsmg", "friendlyname"): "Leadhead Splicer",
    ("spawnedrosie", "friendlyname"): "Rosie",
    ("spawnedrosieelite", "friendlyname"): "Elite Rosie",
    ("spawnedspf", "friendlyname"): "SlowProFUM",
    ("spawnedspfelite", "friendlyname"): "SlowProFUM",
    ("spawnedscriptedgatherer", "friendlyname"): "Little Sisters",
    ("spawneddecoyhumanai", "friendlyname"): "Target Dummy",
    ("spawnedmaximumsecuritybot", "dormantstring"): "Security Bot Mark 2 (Dormant)",
    ("spawnedmaximumsecuritybot", "deactivatedstring"): "Security Bot Mark 2 (Deactivated)",
    ("spawnedmaximumsecuritybot", "friendlyname"): "Security Bot Mark 2",
    ("spawnedmaximumsecurityturret", "friendlyname"): "RPG Turret",
    ("spawnedmediumsecurityturret", "friendlyname"): "Flamethrower Turret",
    ("spawnedminimumsecuritybot", "dormantstring"): "Security Bot (Dormant)",
    ("spawnedminimumsecuritybot", "deactivatedstring"): "Security Bot (Deactivated)",
    ("spawnedminimumsecuritybot", "friendlyname"): "Security Bot",
    ("spawnedminimumsecurityturret", "friendlyname"): "Rivet Gun",
    ("spawnedsecuritycamera", "hackingsuccessfeedbacktext"): "Hacked Cameras work for you, and will alert Security Bots when they see enemies.",
    ("spawnedsecuritycamera", "friendlyname"): "Security Camera",
    ("spawnedsecuritycamera", "corpsestring"): "Destroyed Camera",
    # --- VengeanceShared & Gen_Containers & AIAttachments & Scripting ---
    ("reactiveactor", "friendlyname"): "Unknown Object",
    ("reactiveactor", "useverbtext"): "USE",
    ("container1", "emptystring"): "Empty",
    ("container1", "searchedstring"): "Searched",
    ("storage_container_placeholder_fab_0", "friendlyname"): "Storage Crate",
    ("storage_container_placeholder_fab_0", "useverbtext"): "SEARCH",
    ("grenadebox", "friendlyname"): "Crate of Grenades",
    ("grenadebox", "useverbtext"): "Search",
    ("grenadeboxmolotov", "friendlyname"): "Crate of Grenades",
    ("grenadeboxmolotov", "useverbtext"): "Search",
    ("actionchangelevel", "noleavingtext"): "You cannot leave while a Security Alarm is active.",
    ("decoyhackablemachine", "hackingsuccessfeedbacktext"): "HACKING SUCCESS EFFECT: Side door opens!",
    ("decoyhackablemachine", "friendlyname"): "Open Side Door",
    # --- Transient ---
    ("chemicalthrower0", "friendlyname"): "Chemical Thrower",
    ("crossbow0", "friendlyname"): "Crossbow",
    ("grenadelauncher0", "friendlyname"): "Grenade Launcher",
    ("inventorymanager0", "inventorystackfullmessage"): "You cannot carry any more %s.",
    ("machinegun0", "friendlyname"): "Machine Gun",
    ("pistol0", "friendlyname"): "Pistol",
    ("researchcamera0", "friendlyname"): "Research Camera",
    ("shockplayer0", "gpsdestinationarrivedmessage"): "Destination Reached.",
    ("shockplayer0", "gpsnodestinationmessage"): "There is no location information for this goal.",
    ("shockplayer0", "gpsnotinlevelmessage"): "This goal is located in another level.",
    ("shockplayer0", "newplasmidactivetrackmessage"): "You are out of SLOTS and must replace a PLASMID.\\n\\nYou may swap PLASMIDS at any GATHERER'S GARDEN.",
    ("shockplayer0", "newplasmidtrackslotavailmessage"): "You have acquired a NEW PLASMID.",
    ("shockplayer0", "newtonictrackslotavailmessage"): "You have acquired a NEW TONIC.",
    ("shockplayer0", "noactivequeststring"): "No Active Goal",
    ("shockplayer0", "nousedebrisstring"): "Clear the obstruction!",
    ("shockplayer0", "plasmidslotsfullstring"): "You are out of SLOTS and must replace a PLASMID.",
    ("shockplayer0", "rechargedadambodypartstring"): "Body Slot",
    ("shockplayer0", "rechargedadamweaponpartstring"): "Weapon Slot",
    ("shockplayer0", "researchcamerabonk"): "Camera already equipped! Aim and press <img src=Button_RT> to take a PHOTO.",
    ("shockplayer0", "researchcamerabonkpc"): "Camera already equipped! Aim and press <Mapping=Fire> to take a PHOTO.",
    ("shockplayer0", "savedgamecorruptederror"): "Saved Game Data was corrupted and could not be loaded.",
    ("shockplayer0", "savedgamedifferingdlcerror"): "This saved game requires downloadable content that is not present.",
    ("shockplayer0", "switchedtoautoleveltext"): "No Active Goal found.  Defaulting to:",
    ("shockplayer0", "tonicactivefullstring"): "You are out of SLOTS and must replace a TONIC.",
    ("shockplayer0", "tonicphysicalfullstring"): "You are out of PHYSICAL SLOTS and must replace a TONIC.",
    ("shockplayer0", "tonicweaponfullstring"): "You are out of COMBAT SLOTS and must replace a TONIC.",
    ("shockplayer0", "weaponschangedstring"): "You have been armed with new weapons and Plasmids.",
    ("shotgun0", "friendlyname"): "Shotgun",
    ("telekinesisability0", "tooheavyfailmessage"): "Too heavy!",
    ("telekinesisability0", "noammoleftstring"): "There is no ammunition for this ability!",
    ("telekinesisability0", "noreloadstring"): "This ability cannot be reloaded!",
    ("telekinesisability0", "outofenergyfailmessage"): "Not enough EVE!",
    ("wrench0", "friendlyname"): "Wrench",
    # --- Entry / ZoneInfo / museum ---
    ("levelinfo0", "title"): "Untitled",
    ("levelsummary", "title"): "Untitled",
    ("levelinfo0", "labelfictionalmapname"): "Point Prometheus",
}


# ---------------------------------------------------------------------------
# Pomocné binárne funkcie UE2.5 (.bsm)
# ---------------------------------------------------------------------------

def _read_compact_index(buf: bytes, off: int) -> Tuple[int, int]:
    b0 = buf[off]
    off += 1
    neg = bool(b0 & 0x80)
    val = b0 & 0x3F
    if b0 & 0x40:
        b1 = buf[off]
        off += 1
        val |= (b1 & 0x7F) << 6
        if b1 & 0x80:
            b2 = buf[off]
            off += 1
            val |= (b2 & 0x7F) << 13
            if b2 & 0x80:
                b3 = buf[off]
                off += 1
                val |= (b3 & 0x7F) << 20
                if b3 & 0x80:
                    b4 = buf[off]
                    off += 1
                    val |= b4 << 27
    return (-val if neg else val), off


def _encode_compact_index(v: int) -> bytes:
    bs = bytearray()
    b0 = v & 0x3F
    v >>= 6
    if v:
        b0 |= 0x40
    bs.append(b0)
    while v:
        bn = v & 0x7F
        v >>= 7
        if v:
            bn |= 0x80
        bs.append(bn)
    return bytes(bs)


def _decode_payload(raw: bytes) -> str:
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _parse_lbf_raw(path: pathlib.Path) -> Dict[str, Tuple[str, bytes]]:
    buf = path.read_bytes()
    off = 0
    out: Dict[str, Tuple[str, bytes]] = {}
    while off < len(buf):
        b0 = buf[off]
        off += 1
        nc = b0 & 0x3F
        if b0 & 0x40:
            b1 = buf[off]
            off += 1
            nc |= (b1 & 0x7F) << 6
        nm = buf[off : off + nc * 2][:-2].decode("utf-16-le")
        off += nc * 2
        (sz,) = struct.unpack_from("<I", buf, off)
        off += 4
        out[nm.lower()] = (nm, buf[off : off + sz])
        off += sz
    return out


def _parse_kv_sections(text: str) -> List[Tuple[str, List[Tuple[str, str]]]]:
    sections: List[Tuple[str, List[Tuple[str, str]]]] = []
    cur: Optional[str] = None
    items: List[Tuple[str, str]] = []
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            if cur is not None:
                sections.append((cur, items))
            cur = s[1:-1].strip()
            items = []
        elif "=" in raw_line and cur is not None:
            k, v = raw_line.split("=", 1)
            items.append((k.strip(), v.strip()))
    if cur is not None:
        sections.append((cur, items))
    return sections


def _extract_bsm_str_properties(
    pc_dir: pathlib.Path,
    needed_secs: Dict[str, Set[str]],
) -> Dict[Tuple[str, str], str]:
    r"""
    Parsuje NameTable a ExportTable všetkých 21 základných máp Maps\*.bsm
    a vytiahne anglické hodnoty StrProperty pre zadané (section_low, key_low).
    """
    maps_dir = pc_dir / "Maps"
    if not maps_dir.is_dir() or not needed_secs:
        return {}

    found: Dict[Tuple[str, str], str] = {}
    all_needed_keys = {k for ks in needed_secs.values() for k in ks}

    for bsm_path in sorted(maps_dir.glob("*.bsm")):
        if "_" in bsm_path.stem:
            continue
        try:
            b = bsm_path.read_bytes()
            if len(b) < 40:
                continue
            magic, ver, lic, _, ncnt, noff, ecnt, eoff, _, ioff = struct.unpack_from(
                "<IHHIIIIIII", b, 0
            )
            if magic != 0x9E2A83C1 or ver != 142 or lic != 56:
                continue

            off = noff
            names: List[str] = []
            for _ in range(ncnt):
                nch, off = _read_compact_index(b, off)
                names.append(b[off : off + nch * 2 - 2].decode("utf-16-le", errors="replace"))
                off += nch * 2 + 8

            key_patterns: Dict[str, bytes] = {}
            for ni, nm in enumerate(names):
                nl = nm.lower()
                if nl in all_needed_keys:
                    key_patterns[nl] = _encode_compact_index(ni) + b"\x00\x00\x00\x00"
            if not key_patterns:
                continue

            off = eoff
            for _ in range(ecnt):
                _, off = _read_compact_index(b, off)
                _, off = _read_compact_index(b, off)
                off += 8  # PackageIndex + unk1
                onm, off = _read_compact_index(b, off)
                off += 12  # ObjectName num + ObjectFlags
                ssz, off = _read_compact_index(b, off)
                soff = 0
                if ssz > 0:
                    soff, off = _read_compact_index(b, off)
                off += 4  # tail_cnt
                if ssz <= 0 or not (0 <= onm < len(names)):
                    continue
                sec_low = names[onm].lower()
                if sec_low not in needed_secs:
                    continue

                chunk = b[soff : soff + ssz]
                for kl in needed_secs[sec_low]:
                    if (sec_low, kl) in found:
                        continue
                    pat = key_patterns.get(kl)
                    if not pat:
                        continue
                    pos = chunk.find(pat)
                    if pos < 0:
                        continue
                    p = pos + len(pat)
                    if p >= len(chunk):
                        continue
                    info = chunk[p]
                    p += 1
                    if (info & 0x0F) != 0x0D:  # StrProperty
                        continue
                    scode = (info >> 4) & 0x07
                    if scode == 5:
                        p += 1
                    elif scode == 6:
                        p += 2
                    elif scode == 7:
                        p += 4
                    if info & 0x80 and p < len(chunk):
                        if chunk[p] < 0x80:
                            p += 1
                        elif chunk[p] < 0xC0:
                            p += 2
                        else:
                            p += 4
                    if p >= len(chunk):
                        continue
                    nch, p = _read_compact_index(chunk, p)
                    if nch > 0 and p + nch * 2 <= len(chunk):
                        val = chunk[p : p + nch * 2 - 2].decode("utf-16-le", errors="replace")
                        if val.strip():
                            found[(sec_low, kl)] = val
        except Exception:
            continue

    return found


def build_missing_package_overlays(
    pc_dir: pathlib.Path,
    existing_stems_lower: Set[str],
    gui_int_text: str,
    existing_kv_english: Dict[Tuple[str, str], str],
    ext: str,
    sanitize_fn: Callable[[str], str],
) -> Dict[str, Tuple[str, str]]:
    """
    Zistí všetky lokalizačné balíky prítomné v referenčnom archíve (napr. Localizeddeu.lbf),
    ktoré chýbajú v základnom Localizedint.lbf, a zrekonštruuje pre ne čisté anglické súbory.
    """
    ref_lbf: Optional[pathlib.Path] = None
    for cand_name in (
        "Localizeddeu.lbf",
        "Localizedfra.lbf",
        "Localizedesp.lbf",
        "Localizedita.lbf",
    ):
        cand = pc_dir / cand_name
        if cand.is_file():
            ref_lbf = cand
            break
    if ref_lbf is None:
        return {}

    ref_entries = _parse_lbf_raw(ref_lbf)
    needed_secs: Dict[str, Set[str]] = {}
    templates: List[Tuple[str, List[Tuple[str, List[Tuple[str, str]]]]]] = []

    for key_low, (orig_name, raw) in sorted(ref_entries.items()):
        stem = key_low.rsplit(".", 1)[0]
        if stem in existing_stems_lower:
            continue
        secs = _parse_kv_sections(_decode_payload(raw))
        templates.append((orig_name, secs))
        if stem != "gui_main":
            for sec_name, items in secs:
                sl = sec_name.lower()
                s_keys = needed_secs.setdefault(sl, set())
                for k, _ in items:
                    s_keys.add(k.lower())

    if not templates:
        return {}

    # Priprav lookup mapu z Gui.int pre Gui_MAIN.<ext>
    gui_kv: Dict[Tuple[str, str], str] = {}
    for sec_name, items in _parse_kv_sections(gui_int_text):
        sl = sec_name.lower()
        for k, v in items:
            kl = k.lower()
            if v:
                gui_kv.setdefault((sl, kl), v)

    bsm_props = _extract_bsm_str_properties(pc_dir, needed_secs)

    out_overlays: Dict[str, Tuple[str, str]] = {}
    ext_clean = ext.lower()

    for orig_name, secs in templates:
        stem = orig_name.rsplit(".", 1)[0]
        stem_low = stem.lower()
        target_name = f"{stem}.{ext_clean}"
        lines: List[str] = []

        if stem_low == "gui_main":
            for sec_name, items in secs:
                sl = sec_name.lower()
                sec_out: List[str] = []
                for k, v in items:
                    kl = k.lower()
                    en_v = gui_kv.get((sl, kl))
                    if en_v is None:
                        continue
                    sec_out.append(f"{k}={sanitize_fn(en_v)}")
                if sec_out:
                    lines.append(f"[{sec_name}]")
                    lines.extend(sec_out)
                    lines.append("")
        else:
            for sec_name, items in secs:
                sl = sec_name.lower()
                sec_out = []
                for k, ref_v in items:
                    kl = k.lower()
                    # Preskoč štruktúrované prázdne polia ako mapuiregions=()
                    if ref_v.strip() in ("()", "(,)") or re.fullmatch(r"\([,\s]*\)", ref_v.strip()):
                        continue
                    en_raw = (
                        bsm_props.get((sl, kl))
                        or CLASS_ENGLISH_DEFAULTS.get((sl, kl))
                        or existing_kv_english.get((sl, kl))
                    )
                    if not en_raw:
                        # Bežné generické interaktívne objekty v Rapture
                        if kl == "useverbtext" and ref_v.strip().strip('"').upper() == "BENUTZEN":
                            en_raw = "USE"
                        elif kl == "friendlyname" and ref_v.strip().strip('"') == "Unbekanntes Objekt":
                            en_raw = "Unknown Object"
                    if en_raw:
                        safe_v = sanitize_fn(en_raw).replace('"', "'")
                        sec_out.append(f'{k}="{safe_v}"')
                if sec_out:
                    lines.append(f"[{sec_name}]")
                    lines.extend(sec_out)
                    lines.append("")

        if lines:
            out_overlays[target_name.lower()] = (target_name, "\r\n".join(lines) + "\r\n")

    return out_overlays


# ---------------------------------------------------------------------------
# Pomocné funkcie pre aktiváciu jazyka `slo` (`Default.ini`, `Bioshock.ini`, `Maps\*_slo.bsm`)
# ---------------------------------------------------------------------------

def patch_default_ini_text(ini_text: str, target_lang: str) -> str:
    """
    Pridá `language=<target_lang>` do [Languages] (ak chýba) a nastaví `Language=<target_lang>`
    v [Engine.Engine]. Zachová CRLF štýl pôvodného súboru.
    """
    target_lang = target_lang.strip().lower()
    use_crlf = "\r\n" in ini_text
    lines = ini_text.splitlines()
    out: List[str] = []

    in_languages = False
    in_engine = False
    lang_list_has_target = False
    wrote_lang_in_engine = False

    def flush_languages_if_needed() -> None:
        nonlocal lang_list_has_target
        if in_languages and not lang_list_has_target:
            out.append(f"language={target_lang}")
            lang_list_has_target = True

    def flush_engine_if_needed() -> None:
        nonlocal wrote_lang_in_engine
        if in_engine and not wrote_lang_in_engine:
            out.append(f"Language={target_lang}")
            wrote_lang_in_engine = True

    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            flush_languages_if_needed()
            flush_engine_if_needed()
            sec_low = s[1:-1].strip().lower()
            in_languages = sec_low == "languages"
            in_engine = sec_low == "engine.engine"
            out.append(line)
            continue

        if in_languages and re.match(r"^\s*language\s*=", line, re.IGNORECASE):
            val = line.split("=", 1)[1].strip().lower()
            if val == target_lang:
                lang_list_has_target = True
        elif in_engine and re.match(r"^\s*Language\s*=", line):
            line = f"Language={target_lang}"
            wrote_lang_in_engine = True

        out.append(line)

    flush_languages_if_needed()
    flush_engine_if_needed()

    sep = "\r\n" if use_crlf else "\n"
    trailing = sep if ini_text.endswith(("\r\n", "\n")) else ""
    return sep.join(out) + trailing


def find_game_default_inis(game_dir: pathlib.Path) -> List[pathlib.Path]:
    build_dir = game_dir / "Build"
    if not build_dir.is_dir():
        return []
    found: List[pathlib.Path] = []
    for p in sorted(build_dir.rglob("Default.ini")):
        if p.is_file():
            found.append(p)
    return found


def find_user_bioshock_inis() -> List[pathlib.Path]:
    candidates: List[pathlib.Path] = []
    if os.name != "nt":
        return candidates
    appdata_str = os.environ.get("APPDATA", "")
    if not appdata_str:
        return candidates
    appdata = pathlib.Path(appdata_str)
    for base in (appdata / "My Games", appdata):
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("Bioshock.ini")):
            if p.is_file() and "bioshock 2" not in str(p).lower():
                candidates.append(p)
    # Deduplikuj case-insensitive
    seen: Set[str] = set()
    uniq: List[pathlib.Path] = []
    for p in candidates:
        k = str(p).lower()
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def generate_localized_audio_maps(
    maps_dir: pathlib.Path, src_lang: str, target_lang: str
) -> List[pathlib.Path]:
    """
    Ak je target_lang != src_lang a majú rovnakú dĺžku (napr. 'int' -> 'slo'), vygeneruje
    v Maps\\ súbory *_<target_lang>.bsm z existujúcich *_<src_lang>.bsm presnou binárnou
    náhradou jediného UTF-16LE názvu balíka (<Map>_int -> <Map>_slo).
    """
    src_l = src_lang.strip().lower()
    tgt_l = target_lang.strip().lower()
    if not maps_dir.is_dir() or src_l == tgt_l or len(src_l) != len(tgt_l):
        return []

    created: List[pathlib.Path] = []
    suffix = f"_{src_l}"
    for src_bsm in sorted(maps_dir.glob(f"*_{src_l}.bsm")):
        stem_base = src_bsm.stem[: -len(suffix)]
        tgt_bsm = maps_dir / f"{stem_base}_{tgt_l}.bsm"

        old_tok = f"{stem_base}_{src_l}\x00".encode("utf-16-le")
        new_tok = f"{stem_base}_{tgt_l}\x00".encode("utf-16-le")
        raw = src_bsm.read_bytes()
        if raw.count(old_tok) == 1:
            patched = raw.replace(old_tok, new_tok, 1)
        else:
            # Prípadná nezhoda veľkosti písmen v stem názve vo vnútri súboru
            old_tok_ci = re.compile(re.escape(old_tok), re.IGNORECASE)
            patched, n = old_tok_ci.subn(new_tok, raw, count=1)
            if n == 0:
                patched = raw

        if not tgt_bsm.is_file() or tgt_bsm.read_bytes() != patched:
            tgt_bsm.write_bytes(patched)
        created.append(tgt_bsm)
    return created
