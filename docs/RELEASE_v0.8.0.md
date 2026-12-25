# Kikkoderiso Prism v0.8.0

![Prism v0.8.0](../assets/prism-v0.8.0.svg)

Con questa versione Prism si accorge da solo quando il modello si ripete, gira a vuoto o si blocca, mostra sempre che cosa sta facendo e permette di vedere e annullare ciò che ha cambiato. È anche la prima versione con un **installer completo per Windows**: su un PC nuovo resta da scaricare solo un modello.

## Installazione su Windows

1. Scarica `KikkoderisoPrism_0.8.0_x64-setup.exe` e, se vuoi, confronta il codice in `SHA256SUMS.txt`.
2. Aprilo. Non servono diritti di amministratore. L'installer non è firmato, quindi Windows SmartScreen avvisa: **Ulteriori informazioni › Esegui comunque**.
3. In Prism apri **Modelli** e scarica un modello. Prima di ogni download controlla che restino almeno 15 GiB liberi.

Dentro ci sono l'app, Python con le sue librerie, `llama-server` (NVIDIA, AMD, Intel Arc e solo processore) e il piccolo modello che serve alla memoria per cercare per significato.

**Se usavi già Prism** ritrovi chat, memoria, chiavi e modelli: stanno fuori dalla cartella del programma e non vengono toccati. Le chat passano da sole al nuovo formato al primo avvio. Chi usava due cartelle di modelli copia il proprio `model-libraries.json` accanto al nuovo programma, scrivendo i percorsi per intero.

## Novità principali

### Prism si accorge dei blocchi

| Che cosa succede | Che cosa fa Prism |
| --- | --- |
| Il modello ripete sempre lo stesso testo | Taglia la ripetizione e lo fa ripartire, al massimo due volte. Poi si ferma e lo dice. Un testo ripetitivo ma giusto, come una tabella, non viene toccato. |
| Rifà lo stesso errore o rimette un file com'era | Alla quarta volta (alla terza per un file) gli dice di cambiare strada. Al doppio ferma il lavoro e spiega perché. |
| Si congela | Dopo circa un minuto di silenzio lo chiude, lo riaccende e riprende. Mentre legge un testo lungo aspetta fino a cinque minuti. |
| È lento ma vivo | Lo lascia lavorare: ogni quattro secondi chiede a `llama-server` se sta facendo qualcosa. |

Vale per ogni prompt, con e senza strumenti. Le risposte più lunghe di cinque minuti non vengono più interrotte.

### Si vede sempre che sta lavorando

Sopra la casella del messaggio una riga dice che cosa sta facendo, da quanto tempo, a che passo e a che velocità. Se il modello tace da dieci secondi diventa arancione. Dalle altre pagine si vede un segnale accanto a **Chat**; anche lo Studio 3D mostra la fase e i secondi.

### Prima il piano, poi il lavoro, e si può annullare

- **Prima il piano:** Prism guarda senza toccare nulla, propone i passi e parte solo quando approvi.
- **File cambiati:** sotto ogni risposta si vedono le differenze riga per riga. **Annulla le modifiche** riporta tutto com'era, **Rimetti** torna indietro.
- **Controllo finale:** prima di dire «fatto» controlla parti ancora aperte, test falliti e codice mai provato.
- **Meno domande:** le modifiche ai file del progetto procedono da sole, perché prima se ne salva una copia. Eliminazioni, credenziali e comandi rischiosi chiedono sempre.

### Lavori lunghi

- Il lavoro si salva a ogni passo: dopo un arresto o la chiusura dell'app c'è **Riprendi**.
- Quando il contesto si riempie, l'agente riassume la parte vecchia e continua.
- Server e comandi lunghi restano accesi in sottofondo, visibili e fermabili dalla chat.
- Un avviso di Windows dice quando un lavoro finisce o aspetta una conferma.

### Chat

- Si può scrivere mentre Prism lavora, fermare con Esc, modificare un messaggio già inviato e rifare una risposta.
- Immagini, video, documenti e testo si trascinano o si incollano.
- Per creare un file non serve più scegliere una cartella: la chat ne crea una sua.
- Ogni chat è un file separato: niente limite di 80 e nessuna chat persa.

### Documenti e strumenti

- Legge PDF, Word, Excel e PowerPoint del progetto.
- Crea Word e PDF con copertina, indice e numeri di pagina, e fogli Excel con tabelle, grafici e formule già calcolate.
- Da **Impostazioni › Strumenti esterni** si collegano programmi e servizi che parlano MCP.
- Il browser gestisce moduli con suggerimenti, calendari, finestre sovrapposte e risultati in ritardo.

### Memoria e codice

- Una sola memoria, automatica, per progetto. Capisce quando cambi idea e si elimina con un comando.
- Mappa del codice: file, funzioni e chi le usa. L'agente la usa per trovare il punto giusto e il **Grafo** mostra il progetto vero.
- Rimosso Goldfish EGM, con le sue rotte `/v1/egm/*`.

### Studio 3D e modelli

- Video di anteprima con camera animata, storyboard e controllo delle collisioni (richiede FFmpeg).
- I modelli che vedono arrivano insieme al loro file della visione.

L'elenco completo è nel [changelog](../CHANGELOG.md).

## Verifiche

- **Test automatici:** 802 Python, 197 dell'interfaccia e 35 Rust superati; TypeScript ed ESLint senza errori.
- **Undici lavori veri con Qwen3.8-27B IQ3_S su RTX 4080 SUPER**, controllati sui file prodotti: 11 riusciti, 37 controlli su 37, 436 secondi in tutto. Una prova per lavoro.
- **Blocchi, nell'app vera:** motore congelato a metà risposta, riacceso da solo dopo circa un minuto e risposta completata; testo che si ripeteva, tagliato e ripreso.
- **Testi ripetitivi ma giusti** (scacchiera, 120 righe CSV, matrice, 60 righe SQL): quattro su quattro interi, nessun taglio.
- **Riga di attività:** in tutte le prove in chat nessun istante di lavoro senza la riga.
- **Versione installata dall'installer**, provata prima di pubblicarla: file di testo, documento Word, foglio Excel e programma Python creati ed eseguiti con il Python e il motore inclusi; chat e memoria di una 0.7.2 ritrovate identiche. La prova ha fatto emergere due difetti, corretti in questa versione.
- **Mappa del codice:** 11 risposte giuste su 12 domande con la mappa, 6 senza. Una prova per domanda.

## Limiti noti

- La finestra di contesto parte da 128K. Con un modello da 27B su 16 GiB di VRAM la velocità scende: circa 11 token al secondo a 128K contro 45 a 32K. Prism non lo segnala ancora; si cambia dal menu **Finestra di contesto**.
- L'installer non è firmato.
- La versione per macOS è predisposta ma non è mai stata provata su un Mac.
- **Annulla le modifiche** non copre i file oltre 20 MB, né, per ciò che cambia un comando, i file oltre 1 MB o i progetti con più di 3.000 file.
- I video di anteprima dello Studio 3D richiedono Blender e FFmpeg sul PC.

Per i dettagli tecnici: [architettura](ARCHITECTURE.md), [API](API_REFERENCE.md), [memoria](MEMORY_ENGINE.md), [chat](../CHAT_ARCHITECTURE.md).
