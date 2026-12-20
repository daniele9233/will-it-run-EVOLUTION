# Kikkoderiso Prism v0.5.1

![Prism v0.5.1](../assets/prism-v0.5.1.svg)

Questa versione riunisce la chat locale ridimensionabile, l'importazione di skill per progetto, Studio 3D e il supporto nativo per Muse Glimmer 1.5 30B. Prism rileva l'inferenza CUDA tramite il proprio runtime e carica i modelli dalla libreria locale.

## Avvio Windows

L'asset `KikkoderisoPrism.exe` è la build desktop portatile x64. Su un'installazione portatile esistente si sostituisce l'eseguibile nella stessa directory. La libreria dei modelli, il runtime e il profilo utente continuano a essere rilevati dalle rispettive posizioni. Su un PC nuovo servono WebView2, un runtime di inferenza compatibile e almeno un modello. Memoria, strumenti dell'agente e Studio 3D usano il sidecar Python del progetto. I passaggi per l'ambiente di sviluppo sono nel [README](../README.md).

Per riprodurre il profilo Muse su NVIDIA, estrai i due archivi Windows CUDA 13.5 di [llama.cpp b13494](https://github.com/ggml-org/llama.cpp/releases/tag/b13494), inclusi i file CUDA di supporto, nella directory `runtime/` accanto all'eseguibile. In `models/Muse-Glimmer-1.5-30B/` vanno il GGUF principale, il draft facoltativo e il proiettore per la visione. Conserva almeno 15 GiB liberi sul disco oltre allo spazio dei file scaricati.

Se i pesi si trovano già in due librerie, puoi collegarle con `model-libraries.json` accanto all'eseguibile. Usa i campi `primary` per la libreria principale e `additional` per quella aggiuntiva. Entrambi accettano percorsi assoluti o relativi alla cartella dell'eseguibile. Chat e Modelli leggono entrambe le cartelle quando è attiva la libreria principale. I download hanno come destinazione predefinita la libreria principale.

## Profili Muse

| Profilo | Quantizzazione | Uso |
| --- | --- | --- |
| AtomicChat Uncensored | IQ3_S + draft Q3_K_S | Profilo scelto sulla RTX 4080 SUPER da 16 GiB. Circa 12,52 GB per il GGUF e 1,21 GB per il draft. |
| Unsloth standard | UD-IQ3_M + draft Q3_K_S | Alternativa standard. Circa 13,35 GB per il GGUF. |
| Meta standard | INT4 Q4_K | Variante verificata. Circa 15,69 GB per il GGUF. |

Fonti dei pesi [AtomicChat](https://huggingface.co/AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF), [Unsloth](https://huggingface.co/unsloth/Muse-Glimmer-1.5-30B-GGUF) e [Meta](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF). I pesi si scaricano separatamente dalla release.

Prism carica `Muse-Glimmer-1.5-30B-Uncensored-IQ3_S.gguf` con `dflash-Muse-Glimmer-1.5-30B-Uncensored-IQ3_S.gguf` quando entrambi sono nella stessa cartella. Per il profilo standard sostituisci il suffisso con `UD-IQ3_M` in entrambi i nomi. I file con prefisso `dflash-` sono componenti del runtime e non compaiono nel selettore Chat.

Per riprodurre il draft locale, usa il draft Muse DFlash Q4_K_M distribuito da Unsloth come input di `llama-quantize` con i parametri seguenti. Usa come nome di output quello che corrisponde al GGUF principale.

```powershell
& .\runtime\llama-quantize.exe --allow-requantize .\draft-original.gguf .\models\Muse-Glimmer-1.5-30B\dflash-Muse-Glimmer-1.5-30B-Uncensored-IQ3_S.gguf Q3_K_S
```

Il draft provato pesa 1.205.489.024 byte. Il relativo SHA-256 è `49781722eff21cf23063859dc56aa0b995f8626e847d651cd08058d793730bc2`.

Per la visione aggiungi il proiettore Muse compatibile, verificato in locale come `mmproj-Muse-Glimmer-1.5-30B-INT4.gguf`. Muse riceve immagini in Chat. Per i video Prism invia fino a tre fotogrammi e non trasmette l'audio. Nel profilo verificato il testo usa DFlash e le richieste visive usano il proiettore. Il valore predefinito per il ragionamento nel template Muse è `medium`.

### Misure già raccolte

Con contesto a 16K, Muse Uncensored IQ3_S con DFlash ha raggiunto **93,8–99,7 tok/s** in brevi prove di coding con un picco complessivo di circa **13,9 GiB di VRAM**. Unsloth UD-IQ3_M con DFlash ha raggiunto **82,9–99,8 tok/s** in coding e **64–76,3 tok/s** nelle prove testuali. Meta INT4 Q4_K ha raggiunto circa **20,6–23,2 tok/s** in coding nei test locali.

Le velocità si riferiscono alla decodifica misurata nella configurazione di prova. Il confronto con Qwen4 35B A3B Q3_K_XXS è stato interrotto e non ha prodotto una misura a contesto equivalente per entrambi i modelli. Il contesto di riferimento per Muse su 16 GiB è 16K.

## Chat e progetti

Trascina il bordo superiore o inferiore per regolare l'altezza della finestra. La cronologia scorre nel pannello centrale e i controlli di scrittura rimangono in basso. Nella selezione del contesto puoi aprire una cartella locale o scegliere un repository GitHub. L'importazione in chat di un repository pubblico contenente `SKILL.md` aggiunge le skill al progetto. Il loop usa la directory del progetto per gli strumenti e mostra avanzamento, errori del runtime e approvazioni in Chat.

## Studio 3D

Studio 3D usa FreeCAD per la geometria parametrica, Blender per materiale, illuminazione e render, e può usare un modello di visione per camera e revisione. Il profilo facciata produce e convalida un piano strutturato, comprese le quote delle aperture e la profondità delle nicchie. L'esempio Acqua Paola ha prodotto geometria e render automatici su Windows con OptiX. La corrispondenza dei rilievi e dell'inquadratura richiede ancora rifinitura. Gli engine 3D richiedono le rispettive installazioni locali.

Vedi [changelog](../CHANGELOG.md), [architettura](ARCHITECTURE.md), [API](API_REFERENCE.md) e [handoff Studio 3D](../HANDOFF_PRISM_3D.md). L'asset desktop di questa release è Windows x64.
