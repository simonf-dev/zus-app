# Prototyp: domácí cvičení pro ZUŠ (housle)

Implementace podle `ZUS-cviceni-prototyp-spec.md`. Učitel nahraje noty (MusicXML), žák
se na mobilu nahraje a appka obarví noty po taktech: zelená v pořádku, oranžová pozor,
červená chyba a šedá nejisté měření. Klik na takt přehraje ten úsek nahrávky.

```
backend/
  analyze.py          CLI: analyze.py noty.musicxml nahravka.wav [--html out.html] [--json out.json]
  eval.py             přesnost a záchyt proti ruční anotaci (testdata/annotations.csv)
  zus/
    score.py          MusicXML -> očekávané noty (music21), ligatury, indexy shodné s OSMD
    audio.py          dekódování (wav/webm/m4a přes ffmpeg), mono 16 kHz, normalizace, ořez ticha
    pitch.py          výška tónu: CREPE tiny (torchcrepe), nebo pYIN
    onsets.py         obálka nástupů (superflux + nové nasazení smyčcem)
    explain.py        slovní popis chyb a čistota hry
    badges.py         odznaky žáka
    pdf.py            noty v PDF -> obrázky stránek
    align.py          zarovnání not s nahrávkou (DTW/DP s modelem délky, vynecháním a notami navíc)
    refine.py         přesná výška noty z harmonického hřebene
    evaluate.py       hodnocení not, rytmus po korekci tempa, souhrn po taktech
    pipeline.py       celá analýza
    report.py         HTML report pro CLI
    auth.py           hesla, uživatelská jména, brzda proti hádání
    app.py, db.py     FastAPI + SQLite + fronta analýz (procesní pool)
  tools/
    make_scores.py    3 testovací cvičení v MusicXML
    synth.py          syntetické nahrávky se známými chybami + anotace
    e2e_record.py     E2E test nahrávání v headless Chrome s falešným mikrofonem
  tests/              pytest
frontend/             Vite + TypeScript, OpenSheetMusicDisplay 1.9.9
  src/score-view.js   obarvení not a taktů (sdílí appka i HTML report z CLI)
testdata/             noty, nahrávky (generují se), annotations.csv, manifest.csv
Dockerfile, docker-compose.yml, Caddyfile
```

## Spuštění

```bash
# backend (Python 3.11)
uv venv --python 3.11 .venv && source .venv/bin/activate
uv pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
uv pip install -r backend/requirements.txt pytest httpx

cd backend
python tools/make_scores.py          # testdata/scores/*.musicxml
python tools/synth.py                # testdata/recordings/*.wav + annotations.csv
python analyze.py ../testdata/scores/valcik_amoll.musicxml ../testdata/recordings/14_valcik_mix.wav --html /tmp/r.html
python eval.py -v                    # metriky; --backend pyin, --preset beginner
python -m pytest -q tests

# web (vývoj)
uvicorn zus.app:app --port 8000 &    # ZUS_DATA_DIR=./data
cd ../frontend && npm install && npm run dev    # http://localhost:5173, /api se proxuje na :8000

# produkce
DOMAIN=cviceni.example.cz docker compose up -d --build
```

Nasazení na Dokploy: služba typu Compose, Compose Path `./docker-compose.dokploy.yml`,
větev `main`. Doména `zus.sfoucek.cz`, HTTPS i port jsou v labels pro Traefik přímo v souboru,
takže v Dokploy se doména nenastavuje. DNS záznam musí mířit na server ještě před nasazením (certifikát).

Mikrofon v prohlížeči funguje jen přes HTTPS nebo na `localhost`. Proto `docker-compose.yml`
obsahuje Caddy, který HTTPS certifikát vyřídí sám. Proměnné prostředí jsou popsané
v hlavičce `backend/zus/app.py`. Do appky se
chodí přes účty: při prvním startu vznikne učitel `admin` a žák `zak`, oba s heslem `zus`.
Heslo je vidět v tomhle repozitáři, takže ho před skutečným provozem změňte na stránce Účet.

Obrazovky:

Úkol patří vždy jednomu žákovi (má vlastní kopii not, tempo, přísnost, cíl i vzkaz) a platí od hodiny
do hodiny: počítá se, kolikrát ho žák od poslední zapsané hodiny nahrál.

- `/` = učitel: žáci (plnění, příští hodina), poslední nahrávky s filtrem (neviděné, vybrané žákem, nevybrané),
  moje skladby a obecná knihovna (`backend/library/`, jen volná díla).
  Žák: poznámky z hodiny a úkoly do té příští.
- `/admin/zak/<id>` = žák: platné a ukončené úkoly, zadání nového, průběh hodin, nahrávky, přihlášení.
- `/admin/zak/<id>/hodina` = zápis hodiny: co z úkolů platí dál a co končí, nové cíle, poznámky (pro žáka i soukromé).
- `/ucitel/<token>` = jeden úkol jednoho žáka: plnění po hodinách, nahrávky, nastavení.
  V detailu nahrávky píše učitel komentář.
- `/skladba/<id>` = noty skladby a ukázka, jak to má znít (jen u vlastních skladeb).
- `/zak/<token>` = úkol z pohledu žáka: cíl, vzkaz a ukázka, nahrání, výsledek, vlastní nahrávky; jednu může
  vybrat jako nejlepší.
- `/ucet` = změna hesla, odhlášení.

Noty: MusicXML se hodnotí. PDF (`zus/pdf.py`) se převede na obrázky stránek, žák se k němu jen nahraje
a nahrávku si poslechne učitel.

Žák si u kterékoli nahrávky zvolí „Hrát znovu podle téhle“: v notách pak má jen značky, na co si dát pozor,
a po dohrání vidí, co je opravené, co zůstává a co je nové. Hraje se přes celou obrazovku a noty se samy
vejdou celé (dvěma prsty nebo na touchpadu jde přiblížit); metronom naváže na odpočet a klepe i při nahrávání.
Mezerník nahrává a ukončuje, šipky ← → chodí po chybách.

Kontroluje se pět věcí: správné noty, intonace, rytmus, tempo a čistota. Učitel u úkolu zvolí, co se kontroluje
a jak přísně (intonace, rytmus a tempo mají každý vlastní úroveň), a výsledky vidí vždycky podle toho. Žák si pohled
může filtrovat pro sebe (`/view?checks=…`), uložený výsledek se tím nemění. Průběh tónu je uložený vedle zvuku
(`*.track.npz`), takže nové hodnocení trvá zlomek sekundy.

Popis chyb (`zus/explain.py`) říká u každé noty, co se stalo: jiný tón a jaký, výš/níž, moc dlouhá nebo krátká
(chyba je u noty, která trvala jinak, ne u té po ní), mezera, vynechaná, navíc. „Čistota hry“ (krátký cizí tón, sjezd, mezera)
se ukazuje zvlášť a do chyb se nepočítá. Odznaky žáka počítá `zus/badges.py`, získaný stupeň už nezmizí.

Hesla jsou uložená jako scrypt, přihlášení drží cookie. Po 10 špatných pokusech z jedné adresy se
přihlášení na 5 minut zablokuje.

## Výsledky (syntetická testovací sada, CPU Ryzen 7 3800X)

`python eval.py` na 20 nahrávkách (5 čistých, 10 se záměrnými chybami, 5 v horších
podmínkách: šum, dozvuk, levné housle, mobil daleko, televize):

| | CREPE tiny (výchozí) | pYIN | cíl |
|---|---|---|---|
| Přesnost (nahlášené chyby, které jsou skutečné) | **92,9 %** (26/28) | 76,7 % | ≥ 90 % |
| Záchyt | **92,9 %** (26/28) | 82,1 % | ≥ 70 % |
| 2minutová nahrávka (264 not) | **7,8 s** | ~34 s | ≤ 15 s |

Po typech (CREPE): intonace 16/16, rytmus 5/5, vynechané 4/5, navíc 1/2. Předvolba
„začátečník“ (prahy 25/45 c): přesnost 100 %, záchyt 68 %. Je to očekávané, protože
čtvrttónové chyby kolem 45–55 c leží na hranici prahu.

Zbylé chyby:
- **plané:** 1× rytmus v nahrávce s šumem a dozvukem (0,25 doby, přesně na prahu)
  a 1× intonace −31 c na dlouhé závěrečné notě „levných houslí“, kde se výška
  během noty skutečně posouvá,
- **nezachycené:** nota navíc o stejné výšce jako následující nota (výškou nejde
  odlišit) a vynechaná opakovaná nota v nahrávce s televizí.

**Důležité:** jde o syntetické nahrávky. Ty ověří logiku a odolnost proti šumu,
ale skutečné dětské hraní nenahradí: smyky, chraplavé nasazení, nestálé tempo,
přeladěné struny. Prahy a konstanty v `align.py` a `evaluate.py` jsou vyladěné na
této sadě a na skutečných nahrávkách je bude potřeba přeladit (spec kap. 7: aspoň 10
skutečných nahrávek od učitelky). `eval.py` funguje stejně se skutečnými nahrávkami:
stačí je dát do `testdata/recordings/` a doplnit `manifest.csv` a `annotations.csv`.

## Jak analýza funguje

1. **Zvuk:** mono 16 kHz, odstranění DC, ořez ticha (časy ve výsledku jsou vždy vůči
   původní nahrávce), normalizace podle 99,5. percentilu.
2. **Výška:** CREPE tiny. Síť běží po 20 ms a výsledek se interpoluje na mřížku 10 ms
   (`ZUS_CREPE_HOP_MS=10` zapne plný krok, metriky jsou stejné a výpočet 2× delší).
   Tiché rámce se neanalyzují. Okna s jistotou pod 0,5 se ignorují.
3. **Nástupy:** superflux z mel spektra + nové nasazení smyčcem (vzestup hlasitosti po poklesu).
4. **Zarovnání** (`align.py`): DP přes stavy „hraje se nota i“ a „něco navíc mezi
   notami“, vždy jen dopředu. Nota je řetízek podstavů: musí trvat aspoň 20 %
   očekávané délky a zkrácení pod 60 % se penalizuje. Přechod na další notu je levný
   na detekovaném nástupu, takže jdou rozdělit i opakované noty stejné výšky. Do
   odchylky 0,75 půltónu výška hranici neovlivní, aby čtvrttónová chyba nepřetáhla
   hranici k sousednímu půltónu. Přeskočení noty stojí penalizaci a znamená
   „vynechaná“. Nezahraný konec nebo začátek je levnější a znamená „nezahráno“
   (šedá). Hra v jiném tempu se řeší druhým průchodem s odhadnutým tempem.
5. **Hodnocení** (`evaluate.py`):
   - *intonace:* medián ze stabilní části noty (bez prvních a posledních 20 %),
     zpřesněný harmonickým hřebenem ze spektra. Když se CREPE a hřeben rozcházejí
     o víc než 25 c, nota je „nejistá“. Globální rozladění nástroje do ±25 c se odečte
     a zobrazí. Prahy 15/30 c (pokročilý) nebo 25/45 c (začátečník), nastavitelné u úkolu.
   - *rytmus:* nástup se nezávisle zpřesní (špička nástupů potvrzená změnou výšky
     mezi skutečně zahranými tóny). Odchylka se počítá po korekci na lokální tempo
     (medián poměrů sousedních intervalů) a hodnotí se menší z odchylky od lokální
     časové osy a od předchozí noty. Krok v čase po vynechané notě tak nespustí
     řetěz poplachů. Po vynechané nebo špatné notě je rytmus „nejistý“.
   - *tempo:* celkové tempo se jen ukáže („hráno v tempu 68 místo 80“). Takt s
     odchylkou nad 15 % (20 % u začátečníka) je oranžový, ale ne v taktu s
     vynechanou nebo navíc zahranou notou.
   - *ochrana proti planým poplachům:* na červenou je potřeba aspoň 80 ms jistých
     oken, malý rozptyl uvnitř noty a shoda obou odhadů výšky. Jinak je nota šedá
     (nejisté). Když méně než polovina not sedí výškou (jiná skladba, špatné tempo),
     výsledek se neobarví vůbec. Ticho nebo šum vrátí srozumitelnou chybu.
6. **Výstup:** JSON po notách (`measure`, `note_index`, `expected_pitch`, `cents`,
   `onset_ms`, `onset_dev_ms`, `status`, `confidence`, …) a po taktech (`status`,
   `issues`, `start_ms`/`end_ms` pro přehrání, `tempo_bpm`) + slovní souhrn.

## Známá omezení a co dál

- Repetice (`|: :|`) a volty se nerozbalují. Žák musí hrát noty, jak jdou za sebou.
- Ozdoby (přírazy) se ignorují. Z akordu se bere horní tón (dvojhmaty jsou mimo prototyp).
- Nota navíc se stejnou výškou jako sousední nota se nepozná.
- MediaRecorder na starších iOS (< 14.3) neexistuje.
- Osobní údaje: nahrávky dětí leží na disku serveru (`/data`) bez šifrování.
  Učitel je může mazat. Před ostrým provozem je potřeba vyřešit souhlas rodičů
  a dobu uchování (spec kap. 9).
