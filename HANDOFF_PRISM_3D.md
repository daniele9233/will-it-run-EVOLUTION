# Handoff Prism Studio 3D v0.5.0

> Nota storica del flusso FreeCAD (17–18 dicembre 2026). Per lo stato attuale vedi [`PRISM_HANDOFF.md`](PRISM_HANDOFF.md) e [`STUDIO3D_SKILL.md`](STUDIO3D_SKILL.md).

## Aggiornamento del 18 dicembre 2026

La skill integrata **Facciata architettonica da riferimento** misura i profili dei singoli archi rispetto al cornicione. Il modello può indicare la quota della sommità come frazione dell'altezza della parete. Prism la converte nella quota d'imposta usata da FreeCAD. Il piano può anche specificare la profondità reale delle nicchie, i riquadri, i getti a conchiglia e gli elementi di contesto. La seconda richiesta di generazione, se il JSON non è valido, conserva le immagini e le istruzioni originali.

La prova diretta usa la versione locale del render di riferimento come unica immagine, con un prompt generico e senza un piano precompilato. Qwen3.8-27B IQ3_S-MTP ha generato un piano valido in 71,48 s, compreso un tentativo di correzione. La decodifica finale misurata è 45,81 tok/s. Il piano include cinque aperture, sei colonne, cinque getti e contesto. Il primo render Cycles è uscito su OptiX a 1280 × 800 e 48 campioni. I 13 test mirati CAD passano. Le prove sono in `.build/cad3d-acqua-paola/facade-target/`.

La revisione automatica ha aggiunto un edificio dietro il passaggio, cornici sopra gli archi più piccoli e pannelli scuri sul fondo delle nicchie centrali. Il render rivisto è riuscito su OptiX. L'attico occupa ancora l'intera larghezza, la vasca si vede poco, i rilievi sono semplificati e il soggetto è più piccolo nell'inquadratura rispetto al riferimento. Il livello del render rifinito a mano resta da raggiungere.

## Stato al 17 dicembre 2026

Prism Studio 3D è integrato in Chat e Benchmark 3D. La pipeline usa FreeCAD per il B-Rep, Blender Cycles AgX per il render e un critic visivo locale opzionale. Le rotte passano per il sidecar autenticato e Tauri scarica il runtime locale prima di rendering e a fine generazione.

La skill `architectural-facade` è nel progetto e appare nel selettore **Flusso di geometria** come **Facciata architettonica da riferimento**. Il modello emette un piano JSON. Prism convalida aperture, pilastri, vasca e coordinate, quindi genera i componenti CAD in modo parametrico. Materiali, iscrizioni, acqua ed elementi di contesto sono renderizzati in Blender. Lo script eseguito è consultabile dall'interfaccia.

## Prove e limiti

- Il test realistico di riferimento è Acqua Paola. Le prove precedenti con codice libero hanno raggiunto circa 6/10. La V2 di riferimento da circa 7,5–8/10 conteneva una rifinitura manuale e va esclusa dai punteggi automatici.
- La skill parametrica è stata provata sul Qwen3.8‑27B IQ3_S‑MTP con proiettore visivo. Il primo piano valido è stato generato in 19,57 s e renderizzato su OptiX, ma produceva una vista dall'alto a causa di uno scambio tra Y e Z. Il guardrail ora richiede una camera anteriore e asset di contesto a quota del terreno.
- Il critic ha poi generato un secondo piano con camera frontale, cinque aperture, sei colonne, frontone, iscrizioni, vasca e tre getti. Il piano locale è incluso in `examples/cad3d/acqua-paola-local-plan.json`. La correzione è del modello. Il render rivisto è riuscito su OptiX, a 1280 × 800 e 48 campioni. Gli archi risultano troppo bassi rispetto alle colonne e lo sfondo è vuoto. L'8/10 automatico resta da raggiungere.
- Passano 11 test CAD mirati, una prova reale di FreeCAD, TypeScript ed ESLint. In precedenza la suite Python completa ha avuto un errore nel test di rilevamento dischi di Windows. Test nativo macOS ancora da fare.

## Come riprendere

1. Ricontrollare il render del piano rivisto rispetto alla foto. Sul PC di questa prova gli output locali sono in `.build/cad3d-acqua-paola/facade-skill/`.
2. Per riprodurre la generazione aprire Chat o Benchmark 3D, selezionare **Facciata architettonica da riferimento**, il Qwen locale dotato di visione, una foto e il critic opzionale. Per ripetere soltanto l'assemblaggio, passare il piano di esempio a `prism_core.facade_plan.compile_plan()` e lo script risultante a `/v1/cad3d/build` mediante il sidecar autenticato.
3. Provare una seconda facciata con dimensioni e aperture diverse. Misurare separatamente silhouette, rapporto vasca/facciata, profondità delle nicchie e fedeltà dei rilievi. Conservare il piano generato e il render per ogni prova.
4. Per il prossimo miglioramento far scegliere al modello profondità delle nicchie, profili del frontone e asset per i bassorilievi tramite parametri limitati. Verificare anche la resa con più riferimenti e confrontare un critico visivo leggero a parità di input.
5. Preflight: `python -X utf8 scripts/build_locale.py`, `python -m pytest prism_core/tests/test_facade_plan.py prism_core/tests/test_cad3d.py -q`, `npm --prefix desktop run typecheck`, `npm --prefix desktop run lint`, `npm --prefix desktop test`. La guida interna `prism-build-deploy` riporta il comando di build Windows. La build locale con `--no-bundle` non è un installer all-in-one.

I log, gli esperimenti voluminosi, la foto di riferimento e i binari locali restano fuori dal sorgente versionato. I runtime e gli asset della scena vengono risolti sul PC o dalle risorse applicative.
