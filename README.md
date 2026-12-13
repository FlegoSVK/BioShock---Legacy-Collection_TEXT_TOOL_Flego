# BioShock: Legacy Collection - TEXT TOOL (Flego)

Lokalizačný nástroj na extrakciu, deduplikáciu, aktualizáciu a spätné zabalenie herných textov pre **BioShock: Legacy Collection / BioShock Remastered** (Unreal Engine 2.5 / DX11).

> **Poznámka k názvu `.exe` súboru:** Windows neumožňuje znak `:` v názvoch súborov, preto je nástroj zostavený ako `BioShock - Legacy Collection_TEXT_TOOL_Flego.exe`.

## Hlavné funkcie

- **1. spustenie (Extrakcia):** Automaticky nájde nainštalovanú hru na ľubovoľnom disku (Steam, Epic Games, GOG, Windows registre alebo dialóg výberu priečinka), rozbalí binárne archívy `ContentBaked\pc\Localized<jazyk>*.lbf`, doplní herné texty z `ConfigINI.IBF` (vrátane noviniek z aktualizácie *Legacy Edition* z decembra 2026: denníky a noviny v `NarrativeCollectible`, ďalej `Quests`, `Weapons`, `Bindings`, `Bathysphere`, `Spawning`), rekonštruuje aj 67 chýbajúcich balíkov z `Maps\*.bsm` a predvolených tried (`ShockAI`, `ShockAIClasses`, `Gui_MAIN`, `Gen_Containers`, `VengeanceShared`, `Transient`, `Gen_Signs`, `Prefabs` atď.) a pridá titulky komentárov režiséra z `BinkMovies\*_<JAZYK>.srt`. Všetky texty spojí, odstráni duplicity a uloží do `ORIGINAL.TXT` a `PREKLAD.TXT` (UTF-8).
- **2. spustenie (Import, aktivácia slotu `slo`, oprava fontov SK + CZ a balíček):** Ak existujú `ORIGINAL.TXT` aj `PREKLAD.TXT`, vždy vychádza z čistej zálohy `ZALOHA_ORIGINALOV\` (ak existuje), skontroluje počet riadkov a formátovacie značky (`%s`, `{0}`, `<Mapping=...>`, HTML tagy), zabráni rozbitiu INI riadkov sanitizáciou koncov riadkov, zapíše kompletný lokalizačný balík `ContentBaked\pc\Localizedslo.lbf` (plus opravený `Localizedint.lbf`) v kódovaní **UTF-16LE BOM**, aktivuje jazyk `slo` v `ConfigINI.IBF` aj `Build\*\Default.ini` (aby engine v `BioshockHD.exe` nepreskakoval `LoadLocalized()` ako pri `Language=int`, pričom anglický dabing ostáva zachovaný), automaticky opraví všetky ne-CJK Flash fonty `ContentBaked\pc\FlashMovies\*.swf` + `*.swf.gsc` pre kompletnú slovenskú aj českú diakritiku (`áäčďéěíĺľňóôŕřšťúůýžÁÄČĎÉĚÍĹĽŇÓÔŔŘŠŤÚŮÝŽ`), vytvorí zdieľateľný priečinok `BALICEK_NA_ZDIELANIE\` (vrátane `INSTALUJ_PREKLAD.bat`) a archív `BioShock_Legacy_Collection_SK_Preklad_<JAZYK>.zip`, spraví jednorazovú zálohu do `ZALOHA_ORIGINALOV\` a nainštaluje preklad do hry (vrátane `Maps\*_slo.bsm` a `Language=slo` v `Bioshock.ini`).
- **Kompatibilita uložených pozícií:** Mapy (`Maps\*.bsm`) sa neupravujú (neobsahujú texty, iba audio/logiku), takže uložené pozície zostávajú plne funkčné.
- **Podpora fontov SK + CZ (SWF + `.swf.gsc`):** Nástroj dopĺňa chýbajúce alebo prázdne glyfy vo všetkých 33 dotknutých `.swf` + `.swf.gsc` pároch (`Century Gothic`, `Century Gothic _20pt_st`, `BSG_Gothic`, `BSG_Gothic_bold`, `Arial` aj natívne zložené znaky pre dekoratívnu `Anastasia` a `LHF Bell Boy`), pričom pri zmene indexov premapuje aj `DefineText`/`DefineText2` tagy. Pôvodné textúry v `.gsc` ostávajú nedotknuté a nové znaky sa zabalia na pridanú 512×512 stránku.

## Použitie

1. Skopíruj `BioShock - Legacy Collection_TEXT_TOOL_Flego.exe` do pracovného priečinka (alebo priamo do priečinka hry).
2. **Prvé spustenie:** Dvojklikom spusti `.exe` -> vygenerujú sa `ORIGINAL.TXT` a `PREKLAD.TXT`.
3. **Preklad:** Upravuj **iba** `PREKLAD.TXT` (kódovanie UTF-8). Dodrž presný počet riadkov a zachovaj escape značky (`\\n` / `\\r` v texte `.int`/`.ini`, `\n` pre nový riadok v `.srt` titulkoch, `%s`, `<Mapping=...>`).
4. **Druhé spustenie:** Spusti `.exe` znova -> skontroluje preklad, vytvorí `BALICEK_NA_ZDIELANIE\`, `.zip` archív a nainštaluje preklad do hry.

## Voliteľné parametre príkazového riadku

- `--list-langs` — vypíše všetky dostupné jazykové balíky v `ContentBaked\pc` (`int`, `deu`, `esp`, `fra`, `ita`, `jpn`, `chn`, `cht`, `kor`).
- `--lang <kod>` — zvolí zdrojový jazyk (predvolene `int`).
- `--target-lang <kod>` — zvolí cieľový jazykový slot hry pri importe (predvolene `slo` pre `--lang int`).
- `--update` — po aktualizácii hry alebo pridaní DLC znova načíta všetky texty hry, zachová doterajší preklad z `PREKLAD.TXT` a doplní iba nové reťazce.
- `--restore` — obnoví pôvodné súbory hry zo zálohy `ZALOHA_ORIGINALOV\`.
- `--game-dir "<cesta>"` — ručne určí cestu k priečinku hry (alebo priečinok hry jednoducho pretiahni myšou na `.exe`).
- `--work-dir "<cesta>"` — vlastný pracovný priečinok pre `ORIGINAL.TXT` / `PREKLAD.TXT` a výstupný balíček.
- `--no-install` — vytvorí iba balíček na zdieľanie a `.zip` bez úpravy súborov hry.
- `--no-fonts` — pri importe preskočí opravu fontov (spracuje iba texty).
- `--fonts-only` — vytvorí iba opravené fonty SK + CZ (`.swf` + `.swf.gsc`) a balíček bez potreby `PREKLAD.TXT`.
- `--no-pause` — po dokončení nečaká na stlačenie klávesu ENTER.
