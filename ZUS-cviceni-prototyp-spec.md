# Prototyp: domácí cvičení pro ZUŠ (smyčce)

Spec pro Claude Code. Cíl prototypu je ověřit jednu věc: **dokáže appka na dětské nahrávce spolehlivě najít falešné a rytmicky špatné noty, aniž by hlásila chyby tam, kde žádné nejsou?** Všechno ostatní je vedlejší.

## 1. Co prototyp dělá

1. Učitel nahraje noty (MusicXML) a pojmenuje úkol, např. „Wohlfahrt op. 45 č. 1, tempo 80“.
2. Vznikne odkaz na úkol. Žák ho otevře na mobilu a v prohlížeči se nahraje.
3. Server nahrávku srovná s notami a vrátí výsledek po notách: výška (v centech), nástup (v ms), chybějící a navíc zahrané noty.
4. Žák i učitel vidí noty obarvené po taktech: zelená v pořádku, oranžová pozor, červená chyba. Klik na takt přehraje ten úsek nahrávky.
5. Učitel vidí seznam nahrávek k úkolu s datem a souhrnem („3 takty k opravě, tempo o 12 % pomalejší“).

## 2. Mimo prototyp

- Čtení not z fotek a PDF (OMR). Na začátku jen MusicXML. PDF přes Audiveris až ve 2. fázi.
- Účty, přihlašování, platby. Úkol je dostupný přes neuhodnutelný odkaz.
- Pohled pro rodiče, statistiky cvičení, notifikace.
- Více nástrojů. Jen housle, monofonní hra, bez dvojhmatů.
- Noty z českých učebnic kvůli autorským právům. Testovat na volných dílech z IMSLP: Wohlfahrt op. 45, Kayser op. 20, stupnice.

## 3. Architektura

| Část | Volba | Poznámka |
|---|---|---|
| Frontend | Jednoduchá webová appka (Vite + TypeScript) | Mobil first, bez instalace |
| Zobrazení not | OpenSheetMusicDisplay (OSMD) | Obarvení not a taktů podle výsledku |
| Nahrávání | MediaRecorder API, webm/opus nebo wav | Před nahráváním odpočet a ladička A |
| Backend | Python, FastAPI | Analýza běží asynchronně ve frontě |
| Analýza | `music21` (parsování MusicXML), `torchcrepe` nebo pYIN z `librosa` (výška tónu), `librosa` (nástupy), DTW zarovnání | Viz kapitola 4 |
| Úložiště | SQLite + soubory na disku | Na prototyp stačí |
| Hosting | Vlastní server (Hetzner), Docker | Výpočet je levný, CPU stačí |

## 4. Analýza nahrávky (jádro)

1. **Příprava zvuku:** převod na mono 16 kHz, normalizace hlasitosti, ořez ticha na začátku a konci.
2. **Výška tónu:** CREPE (torchcrepe, model `tiny` nebo `full`) po 10 ms. U každého okna se ukládá frekvence a jistota (confidence). Okna s jistotou pod 0,5 se ignorují, protože jde o šum, smyk nebo televizi v pozadí.
3. **Nástupy not:** onset detekce z `librosa` doplněná o změny výšky. Housle mají měkké nástupy, takže samotná energie nestačí.
4. **Zarovnání s notami:** z MusicXML se vytvoří očekávaná sekvence (výška v MIDI, délka podle tempa). Ta se zarovná s křivkou výšky přes DTW (podle chroma nebo přímo podle výšky v centech). Výsledkem je pro každou notu z not úsek nahrávky, případně „nezahráno“.
5. **Hodnocení noty:**
   - **Intonace:** medián odchylky v centech ze stabilní části noty (bez prvních a posledních 20 % kvůli nasazení a vibratu).
     - do ±15 c v pořádku,
     - 15–30 c pozor,
     - nad 30 c chyba.
     - Prahy musí jít nastavit pro úkol. U začátečníků budou volnější.
   - **Rytmus:** odchylka nástupu od očekávaného času po korekci na celkové tempo. Celkové tempo se nehodnotí jako chyba, jen se ukáže (např. „hráno v tempu 68 místo 80“).
   - **Vynechané nebo navíc zahrané noty:** podle zarovnání.
6. **Ochrana proti planým poplachům:** notu označit jako chybu jen tehdy, když jí měření důvěřuje (dost oken s vysokou jistotou a dostatečná délka). Jinak dostane stav „nejisté“ a zobrazí se šedě. **Falešný poplach je horší než přehlédnutá chyba.**
7. **Výstup:** JSON po notách (`measure`, `note_index`, `expected_pitch`, `cents`, `onset_ms`, `onset_dev_ms`, `status`, `confidence`) a souhrn po taktech.

## 5. Datový model

- `Assignment`: id, název, soubor MusicXML, tempo, prahy, token odkazu, datum vytvoření.
- `Submission`: id, assignment_id, audio soubor, datum, stav analýzy, výsledek (JSON), souhrn.

## 6. Obrazovky

1. **Učitel – nový úkol:** nahrát MusicXML, název, tempo, prahy (předvolby začátečník / pokročilý). Výstup: odkaz pro žáka.
2. **Žák – úkol:** noty, tlačítko „Nahrát“ s odpočtem, po analýze obarvené noty a přehrání úseků.
3. **Učitel – přehled:** seznam nahrávek, souhrn a detail stejný jako u žáka.

## 7. Jak ověřit, že to funguje

- **Testovací sada:** 20 nahrávek na 3 etudách, kde je předem známo, kde jsou chyby:
  - 5 čistých,
  - 10 se záměrnými chybami (posunutý prst o čtvrttón, zrychlení, vynechaná nota),
  - 5 v horších podmínkách (levné housle, šum v místnosti, mobil daleko).
- **Ručně označené chyby** v CSV: takt, nota, typ chyby.
- **Skript `eval.py`:** porovná výstup s ruční anotací a spočítá přesnost (kolik nahlášených chyb byla skutečná chyba) a záchyt.
- **Cíl prototypu:**
  - přesnost aspoň 90 % (málo planých poplachů),
  - záchyt aspoň 70 %,
  - analýza 2minutové nahrávky do 15 s na CPU.
- Nejpozději v druhé fázi získat aspoň 10 skutečných dětských nahrávek od učitelky ze ZUŠ, se souhlasem rodičů.

## 8. Postup

1. **Víkend 1, bez UI:** CLI `analyze.py noty.musicxml nahravka.wav`, který vypíše tabulku not a vygeneruje HTML s obarvenými notami. Plus `eval.py` a první testovací nahrávky.
2. **Víkend 2:** webová appka (úkol, nahrávání, výsledek, přehled pro učitele) a nasazení na server.
3. **Pak:** ukázat 2–3 učitelkám ze ZUŠ a podle reakce rozhodnout o PDF importu, pohledu pro rodiče a dalších nástrojích.

## 9. Otevřené otázky

- Jaké noty učitelky reálně zadávají, a dají se získat v MusicXML, nebo bude nutný import z PDF?
- Jak se bude pracovat s osobními údaji dětí (nahrávky dětí = osobní údaje, souhlas rodičů, kde budou uložené)?
- Kdo zaplatí? Škola, rodiče, nebo učitel jako nástroj pro svou třídu?
- Stačí obarvené noty, nebo učitelky chtějí i slovní komentář (LLM nad výsledkem, řádově desítky haléřů za nahrávku)?
