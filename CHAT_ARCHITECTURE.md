# Chat locale di Prism

La sezione Chat di Prism usa React per l’interfaccia, Tauri per le operazioni native e `llama-server` per l’inferenza. È un’app indipendente con identificatore `com.kikkoderiso.prism`.

| Componente | Responsabilità |
| --- | --- |
| React | Selezione del modello, conversazione in memoria, invio e stop, visualizzazione in streaming. |
| Catalogo Rust | Ricerca ricorsiva dei GGUF e risoluzione dei file all’interno della libreria. Esclude i proiettori, i draft separati e i frammenti successivi al primo. |
| Gestore Rust | Avvio su richiesta, cambio modello, arresto del processo figlio e inoltro dello streaming via canale Tauri. |
| Runtime `llama-server` | Caricamento e inferenza. Il servizio comunica con Rust su loopback, su una porta temporanea con credenziale generata per l’avvio. |

## Percorsi e configurazione

Il catalogo usa la cartella selezionata in Chat, `PRISM_MODELS_DIR` se impostata o la cartella `models` nei dati applicativi. Su questo PC rileva anche `D:\Models` come percorso predefinito. Il runtime si cerca tramite `PRISM_LLAMA_SERVER`, nei dati applicativi locali, nelle risorse Tauri o nella cartella `runtime` accanto all’eseguibile. Su questo PC può usare il runtime già presente in `D:\Models\llama.cpp\runtime-b13145`. Su macOS il binario previsto è `llama-server`, mentre su Windows è `llama-server.exe`. Le librerie del runtime viaggiano nella stessa cartella del binario.

I pesi risiedono fuori dalla cartella d'installazione. La chat usa un modello alla volta e un contesto di 4096 token. Il catalogo segnala la visione quando trova un proiettore GGUF associato al modello. I video sono inviati come tre fotogrammi senza audio. L'architettura e la quantizzazione dei pesi determinano la compatibilità con il runtime configurato.

Per modelli con un engine dedicato, come i file Qwen4 PLE, la sezione **Runtime del modello** collega un server locale che espone `/v1/models` e `/v1/chat/completions`. Il server va avviato con gli strumenti del suo engine. La chat abilita gli allegati visivi quando il server dichiara il supporto alle immagini. Il monitor aggiorna la velocità durante lo streaming quando il server pubblica il conteggio e i tempi dei token. Con i soli dati di utilizzo finali mostra una media a fine risposta.

## Monitor e contesto

Il selettore usa la velocità di generazione misurata durante la risposta e conserva l'ultima misura per modello e runtime. Su questo PC il riferimento iniziale di Inkling è la misura di 111,9 tok/s. Per Qwen4 Fast e Strata sono disponibili le stime dei preset di Will It Run per la RTX 4080 SUPER. Per gli altri modelli il valore compare con la prima misura. Il monitor riceve i tempi e il conteggio dei token direttamente da llama-server. Il segnale avanza durante caricamento e generazione.

La chat aggiorna automaticamente l'elenco di sottocartelle e file del progetto selezionato e lo include nel contesto di ogni messaggio. Il selettore dei file permette di aggiungere anche il contenuto dei file di testo. Con **GitHub**, l'app usa GitHub CLI per accedere tramite il browser e mostra i repository accessibili all'account, compresi quelli privati. La preview HTML permette di preparare bozze, allegati e file da una cartella locale. L'app desktop esegue l'inferenza e accede a GitHub e Blender MCP.

Con Blender MCP collegato, Prism legge la scena a ogni invio e la inoltra come contesto a qualsiasi modello eseguibile dalla chat. È possibile usare il socket dell'add-on locale sulla porta 9876 o un endpoint MCP Streamable HTTP su loopback. Per applicare una modifica, l'utente apre lo script Python proposto dal modello e lo invia a Blender con il pulsante di esecuzione.

## Distribuzione futura su GitHub

1. Pubblicare artefatti per piattaforma. Windows x64 può avere un runtime CPU di base e un runtime CUDA facoltativo. La build macOS per Apple Silicon può portare il runtime Metal. La UI e il contratto della chat rimangono condivisi.
2. Separare le versioni dell’app e dei runtime con un manifest per piattaforma che riporti versione, dimensioni e SHA-256. Il pacchetto completo può includere il runtime nelle risorse Tauri. Un pacchetto più piccolo può installarlo al primo avvio, verificando l’archivio prima di attivarlo e conservando la versione già funzionante in caso di errore.
3. Riutilizzare il catalogo locale dopo il download dei modelli. Il flusso di prima configurazione può scegliere la libreria, mostrare spazio e licenza, riprendere i download interrotti e aggiungere i pesi verificati al catalogo. App e modelli possono essere aggiornati separatamente.
4. Verificare su CI Windows e macOS con un piccolo modello dedicato al test. Aggiungere prove su macchine reali per CUDA e Metal e la firma/notarizzazione per gli artefatti di distribuzione.
