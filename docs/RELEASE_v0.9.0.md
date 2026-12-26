# Kikkoderiso Prism v0.9.0

![Prism v0.9.0](../assets/prism-v0.9.0.svg)

Con questa versione ogni chat con un modello locale è un agente completo: cerca sul web, apre app e siti, lavora sui file, ricorda ciò che ha fatto e ti fa domande quando la scelta è tua. I permessi si danno una volta sola, per un solo comando o una sola cartella. E Prism sceglie da solo la finestra di contesto più grande che resta veloce.

## Installazione su Windows

1. Apri `KikkoderisoPrism_0.9.0_x64-setup.exe`. Se vuoi, prima confronta il codice in `SHA256SUMS.txt`.
2. Non servono diritti di amministratore. L'installer non è firmato, quindi Windows SmartScreen avvisa: **Ulteriori informazioni › Esegui comunque**.
3. Su un PC nuovo resta da scaricare solo un modello, dalla pagina **Modelli**.

**Se usi già Prism** installala sopra la versione precedente: chat, memoria, chiavi, modelli e impostazioni restano.

## Novità principali

### Un agente in ogni chat

- **Strumenti sempre presenti.** Non serve più scegliere una cartella. I file di una chat finiscono in una cartella sua, che compare solo quando contiene qualcosa. Serve una finestra di almeno 12K.
- **Web.** Cerca e legge pagine e PDF, senza account e senza browser. La prima volta chiede il permesso. Non raggiunge mai questo PC o la rete di casa.
- **App e documenti.** Apre programmi, siti, cartelle e file sul tuo schermo.
- **Ricorda il lavoro.** Al messaggio dopo ha ancora davanti file letti, comandi e risultati, anche dopo aver riaperto l'app.
- **Regole del progetto.** Legge `AGENTS.md` o `CLAUDE.md`, anche nelle sottocartelle.
- **Output lunghi.** Quello che non entra nella finestra resta consultabile per 7 giorni.

### Permessi che si ricordano

| Quando Prism chiede | Che cosa puoi rispondere |
| --- | --- |
| Un comando | Solo questa volta · **Sempre: npm test …** · Tutto in questa chat · No |
| Una cartella fuori dal progetto | Solo per questa richiesta · **Sempre in questa cartella** · Tutto in questa chat · No |
| Il web | Solo per questa richiesta · **Consenti sempre il web** · No |

Un «sempre» vale per quel progetto e solo per quella cosa. Si rivede e si toglie da **Impostazioni › Permessi ricordati**. Eliminare file, riscrivere la storia di git e toccare credenziali chiede ogni volta.

### File fuori dal progetto

«Nei miei Documenti c'è…» ora funziona: Prism chiede per quella cartella. Se scrivi tu il percorso esatto, per leggerlo non chiede. Le modifiche si possono annullare come le altre. I dati di Prism e, in scrittura, le cartelle di sistema restano chiusi.

### Domande a scelta

Quando una decisione spetta a te il modello mostra da due a cinque risposte da cliccare. Puoi scriverne un'altra o premere **Decidi tu**.

### Guide del progetto

Il modello vede nome e descrizione di ogni `SKILL.md` e apre da solo quella che serve.

### Finestra di contesto automatica e più velocità

- **Automatica** è la nuova impostazione di partenza: la finestra più grande che lascia tutto il modello sulla scheda video, fino a 128K. Chi aveva scelto una misura la ritrova.
- I modelli con `-mtp` nel nome usano l'accelerazione MTP quando c'è spazio.

| Dentro l'app, RTX 4080 SUPER 16 GB | v0.8.0 | v0.9.0 |
| --- | --- | --- |
| Qwen3.8-27B, impostazione di partenza | 128K, 11 tok/s | 58K, 80–88 tok/s |
| Qwen3.8-27B a 32K | 45 tok/s | 83 tok/s |
| Qwen3.8-27B a 64K | 26 tok/s | 45 tok/s |

Risposte brevi, finestra quasi vuota, una o due prove per riga.

### Correzioni

- Uno script Python, un comando di sola lettura o il comando dei test potevano raggiungere file fuori dal progetto senza chiedere. Ora chiedono il permesso.
- Un PDF, un Word o un Excel poteva essere creato senza che nessuno lo chiedesse, se un ricordo del progetto ne nominava uno.
- La barra della finestra di contesto sommava i token di tutti i passi. Ora mostra quanto è pieno adesso.

L'elenco completo è nel [changelog](../CHANGELOG.md).

## Verifiche

- **Test automatici:** 988 Python, 213 dell'interfaccia e 44 Rust superati; TypeScript ed ESLint senza errori.
- **Permessi, file, guide e domande con Qwen3.8-27B:** sette lavori riusciti su sette in 60 secondi, con tre richieste di permesso in tutto e nessuna domanda inutile. Una prova.
- **Stesso lavoro in sette messaggi, prima e dopo:** da 72 a 56 secondi e da 16.082 a 10.634 token letti. Una prova prima e due dopo.
- **Finestra vera, con dati separati:** permesso ricordato, rifiuto rispettato, domanda con una e con più risposte, risposta scritta a mano, elenco dei permessi, ricerca sul web, chiusura e riapertura con il lavoro ancora noto.

## Limiti noti

- Un «sempre» per un comando del progetto, come `npm test`, si fida di ciò che il progetto scrive in quel comando, anche se poi cambia.
- Wikipedia, Stack Overflow e altri siti rifiutano i programmi: Prism lo dice e propone un'altra fonte.
- MTP si riconosce solo dal nome del file. La finestra automatica non è mai stata provata con schede AMD o Intel, né su un Mac.
- Una finestra scelta a mano, se è troppo grande per la scheda, può ancora rallentare molto.
- L'installer non è firmato.
- La versione per macOS è predisposta ma non è mai stata provata su un Mac.

Per i dettagli tecnici: [architettura](ARCHITECTURE.md), [API](API_REFERENCE.md), [memoria](MEMORY_ENGINE.md), [chat](../CHAT_ARCHITECTURE.md).
