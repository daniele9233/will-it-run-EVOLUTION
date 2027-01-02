# Chat locale di Prism

Come la chat trova modelli e runtime, prepara il contesto e risponde. Aggiornato al 2 gennaio 2027. Per il quadro completo vedi [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

| Componente | Responsabilità |
| --- | --- |
| React (`LocalChat.tsx`, `lib/chat.ts`, `RuntimeUpdateNotice.tsx`) | Selezione del modello, conversazioni, allegati, invio e stop, testo in arrivo in diretta, avviso verde ogni 24 ore se un motore locale ha una nuova release. |
| Catalogo Rust (`chat/catalog.rs`) | Ricerca dei GGUF e dei pacchetti `.basalt` nella libreria, riconoscimento di visione (`mmproj`, header `BASALTMF`, `Vision.strata`), `*.expert_count` per modelli MoE, somma degli shard multi-parte, discovery semantico automatico di `Strata*` con asset cross-version, livelli e contesto massimo. Esclude i proiettori, i draft separati e i frammenti successivi al primo. |
| Gestore Rust (`chat/runtime.rs`, `chat/window.rs`, `chat/mod.rs`) | Avvio su richiesta serializzato con `start_lock` e `LoadingGuard`, scelta della finestra, di `--moe-cache-fit --cache-ram 0` sui MoE oversized e dell'accelerazione, `--fit-max-tokens` su Basalt-RTX40, controllo readiness JSON `/health`, cambio modello, arresto dell'intero albero di processi, scarico della VRAM dopo 10 minuti senza uso (protetto da `take_if(\|rt\| rt.ready)` per non interrompere mai un caricamento in corso). |
| Runtime | `llama-server` (CUDA 13.5 + Vulkan: `b13799` nella v0.9.3, `b13909` in lavorazione), `Basalt-RTX40`, `Strata` (rilevamento automatico della versione più recente; provata fino a `v0.2.49` / `0.1.101`) o `qwen4_fast`, uno alla volta, su loopback con porta e credenziale temporanee. |
| Sidecar Python | Agente con strumenti, memoria automatica, mappa del codice, documenti, browser. |

## Due strade per una risposta

1. **Agente.** È la strada di ogni chat con un modello locale, con o senza cartella di progetto, e dei modelli cloud. Un modello cloud senza cartella risponde senza strumenti, a meno che la richiesta riguardi il browser o ci siano strumenti esterni. Il turno passa a `prism_core/agent.py` (`/v1/agent/turn`), che può cercare e leggere sul web, aprire app e siti, leggere e scrivere file, usare la mappa del codice, creare documenti e navigare. Le azioni che non si possono annullare chiedono conferma.
2. **Chat semplice.** Resta per le finestre sotto 12K (gli strumenti ne occupano circa 5K) e per Blender aperto con gli script da avviare a mano: i messaggi vanno direttamente al runtime (`chat_send`). La scelta è in `worksWithTools` (`lib/chat.ts`).

Una chat senza cartella lavora in una cartella privata, che compare solo quando contiene qualcosa. Lì il modello risponde come farebbe da solo (temperatura 0,6, ragionamento secondo il modello) e i suoi token veri continuano ad animare Home e LLM.

### Il lavoro ricordato fra i messaggi

Il modello ritrova tutto ciò che ha fatto prima, non solo le parole della chat: file letti, comandi, risultati, pagine web. Ogni risposta porta un `answerId`; il messaggio dopo lo indica (`follows`) e Prism riparte da quella conversazione (tabella `agent_history`, 100 chat, 30 giorni). L'inizio non cambia, ragionamenti compresi, quindi il motore non rilegge ciò che ha già letto; solo ai modelli cloud i ragionamenti vecchi non tornano. Un file cambiato nel frattempo viene segnalato una volta, e così le novità del progetto; se è cambiato molto, l'inizio viene riscritto. Modificando un messaggio vecchio si riparte dalla risposta che lo precede. Ciò che ha letto un modello locale non passa mai a un modello cloud. Cancellando la chat sparisce tutto.

In entrambi i casi il messaggio della persona viene salvato subito nella memoria del progetto.

### Errori controllati mentre lavora

*In lavorazione: non ancora pubblicato.* Quando l'agente cambia un file TypeScript o Rust, Prism usa il compilatore del progetto per vedere che cosa si è rotto anche negli altri file, e lo dice al modello prima che prosegua.

- **Solo gli errori nuovi.** Quelli che il progetto aveva già non vengono nominati: il modello non si mette a sistemare altro.
- **Una volta per giro.** Il controllo parte quando tutte le modifiche di quel giro sono fatte, non dopo ognuna. Se dura più di 5 secondi si fa una volta sola, prima della risposta.
- **Messaggi brevi.** Un errore è spiegato una volta; poi restano solo file e righe.
- **Prima di dire «fatto».** Se restano errori il lavoro torna indietro una volta. Se restano ancora, la risposta lo dice: «Attenzione: dopo le modifiche il controllo del progetto trova …».

Mentre controlla, la riga di attività dice «Controlla gli errori del progetto (TypeScript)» e **Ferma** funziona subito. Non c'è niente da impostare né da installare: se il progetto non ha il suo compilatore, non succede nulla. Dettagli, limiti e misure in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#controllo-degli-errori-dopo-ogni-modifica).

### Quando Prism si ferma e chiede

| Risposta | Decisione | Quanto vale |
| --- | --- | --- |
| Solo questa volta / Solo per questa richiesta | `approved` | L'azione, oppure la cartella o il sito fino alla fine della richiesta |
| Sempre: … | `approved_always` | Quel comando, quella cartella o quello strumento, in quel progetto (`permissions.py`) |
| Tutto in questa chat | `approved_session` | Ogni azione della chat che si può approvare così; mai il web |
| No, o una frase scritta nella casella | `denied` | Il modello legge il motivo e cambia strada |

Una domanda del modello (`ask_user`) usa la stessa sospensione: la risposta arriva come `approved` con il testo in `comment`, **Decidi tu** come `denied` senza testo. La scheda è `ApprovalCard.tsx`, le regole dei pulsanti sono in `lib/approval.ts`. Un permesso ricordato non vale per ciò che chiede sempre: eliminare, sovrascrivere la storia di git, credenziali.

## Se il modello si ripete o si blocca

| Caso | Chat semplice | Agente |
| --- | --- | --- |
| Testo che si ripete | `lib/repetition.ts` e `lib/rescue.ts`: taglia e fa ripartire, al massimo due volte | `watchdog.py`, stesse regole (casi comuni in `repetition-cases.json`) |
| Errori o versioni di file che tornano | non serve | `watchdog.py` (`going_round`): prima avvisa il modello, poi ferma il lavoro |
| Un file riletto senza andare avanti | non serve | `read_file` parte dalla riga chiesta anche se il modello indica pure i caratteri, e dice quando il file è finito |
| Silenzio | `chat/pulse.rs` chiede a `llama-server` (`/slots`) se sta lavorando | `watchdog.py` (`Pulse`), stessa domanda |
| Motore congelato | dopo 60 s mentre scrive, 300 s mentre legge, viene chiuso e riacceso | lo stesso; il lavoro riprende dall'ultimo passo (`continue_run`) |

Il tempo in cui il computer è in sospensione non conta. `lib/activity.ts` traduce lo stato in parole e `WorkingLine.tsx` lo mostra sopra la casella del messaggio: esiste solo mentre Prism lavora, quindi a riposo non c'è nessuna animazione.

## Dove cerca i modelli

Nell'ordine: la cartella scelta in Chat, `PRISM_MODELS_DIR`, le librerie indicate in `model-libraries.json` accanto all'eseguibile, una cartella `models` accanto all'eseguibile, `D:\Models` se esiste (Windows), la cartella `models` nei dati dell'app. I modelli stanno sempre fuori dalla cartella d'installazione.

## Dove cerca `llama-server`

Nell'ordine: `PRISM_LLAMA_SERVER`, il runtime che accompagna quel modello, una cartella `runtime` accanto a `models`, nei dati dell'app, nelle risorse dell'app (è il caso dell'installer), accanto all'eseguibile, e per ultimo le build in `D:\Models\llama.cpp`. Le librerie del runtime viaggiano nella stessa cartella del binario.

Un modello che ha bisogno di un altro motore si collega da **Runtime del modello**: basta un server locale compatibile con OpenAI (`/v1/models` e `/v1/chat/completions`).

## Contesto

- Finestra **Automatica** di partenza, oppure fissa da `8K` a `128K`. In automatico Prism non passa `--ctx-size`: `llama-server` (`--fit on`) prende la finestra più grande che lascia tutto il modello sulla scheda video, da 16K in su; oltre 128K Prism si ferma a 128K. La misura ottenuta si legge da `/props` e viene ricordata per ogni modello. KV-cache `q8_0`. Senza scheda video si usa 16K, con un server esterno al massimo 32K.
- Con una finestra fissa il motore tiene la misura chiesta e, se non ci sta, sposta una parte del modello sul processore: la risposta rallenta. Un 27B su 16 GiB ha misurato nell'app 80–88 token al secondo in automatico (58K), 83 a 32K e 45 a 64K. Con la finestra automatica quasi piena (50.000 token, solo motore) ne scrive 52 al secondo.
- **Cache dinamica MoE (`--moe-cache-fit --cache-ram 0`):** in modalità `GPU auto`, quando un modello MoE GGUF (`*.expert_count > 1`) supera la VRAM libera meno 2.048 MiB di margine (sommando tutti gli shard multi-parte), Prism attiva lo swapping dinamico degli expert in VRAM/RAM e azzera `--cache-ram` così la cache host pinned in RAM non viene erosa dagli 8 GiB di default di `llama-server` su PC da 32 GB RAM. Se un binario precedente non supporta il flag, Prism riprova automaticamente senza.
- **MTP:** i modelli con `-mtp` nel nome partono con l'accelerazione incorporata. Prism la toglie, riavviando il motore una volta, se in automatico la finestra scende al minimo di 24K o se con una finestra fissa restano meno di 1.700 MiB liberi sulla scheda. Lo ricorda finché la scheda non ha almeno 1 GiB libero in più. Il motore non conta la memoria del draft DFlash, quindi Prism la mette da parte (`--fit-target`).
- Risposte fino a 8192 token; 4096 con un server esterno.
- Ordine fisso del prompt: istruzioni, memoria stabile del progetto, conversazione, e in coda ciò che cambia a ogni turno (allegati, ricordi ritrovati). Così il runtime riusa la parte già letta.
- Quando la conversazione supera la finestra, la parte vecchia esce e resta nella memoria del progetto. Nell'agente la parte vecchia viene riassunta e il lavoro prosegue.
- Le immagini usano il proiettore `mmproj`; i modelli più grandi lo caricano solo quando serve. Se modello e proiettore occupano più di metà della memoria libera della scheda, il proiettore resta nella memoria normale (`--no-mmproj-offload`): un'immagine richiede 4–8 secondi invece di uno, ma la finestra è molto più grande. Vale per i proiettori fino a 1,2 GB. I video diventano fino a otto fotogrammi, senza audio.

## Velocità mostrata

Il selettore mostra solo velocità misurate durante una risposta, conservate per modello e runtime. Un modello mai provato non mostra un numero. Con `llama-server` tempi e conteggi arrivano dal runtime durante la generazione; con un server che dà solo i totali, la media compare a fine risposta.

## Progetti, GitHub e Blender

L'elenco di file e cartelle del progetto si aggiorna a ogni messaggio. **GitHub** usa GitHub CLI, che apre l'accesso nel browser; Prism non legge il token. **Blender** si collega da solo (`127.0.0.1:9876`) oppure lavora senza finestra.

L'anteprima HTML serve a guardare l'interfaccia: modelli, GitHub, Blender e memoria funzionano solo nell'app desktop.

## Distribuzione

- **Windows x64: fatto.** `installer/build_windows.py` crea un unico `-setup.exe` con app, Python, librerie e `llama-server` (NVIDIA, processore e, se indicata, la build Vulkan per AMD e Intel Arc). È pubblicato nelle [Releases](https://github.com/daniele9233/will-it-run-EVOLUTION/releases) dalla v0.8.0; non è ancora firmato.
- **macOS Apple Silicon: da fare.** Il codice è predisposto, ma mancano runtime Metal, pacchetto, firma e una prova su un Mac.
- **Da fare per entrambi:** verifica automatica a ogni modifica con un modello piccolo e aggiornamento separato di app e runtime.
