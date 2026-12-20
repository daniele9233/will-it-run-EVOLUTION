# Changelog

## v0.6.0 · 20 dicembre 2026

- **Studio 3D automatizzato (Milestone 1–4)**. Nuova sezione dedicata con viewport Three.js real-time a streaming binario zero-Base64 (`core_binary`), controlli minimali per utenti non esperti, pannello contestuale `Regia 3D` activity-gated e vista `PBR Live / Clay / Wireframe / Final / Split`.
- **Pipeline 3D multi-motore**. Bridge Blender 5.3 dual-mode (`mcp-for-blender` live + headless con validatore AST), CAD parametrico 0-VRAM con `SolidCraft` (CLI + MCP), runtime AI isolati (`uv`) con Disk-Safety Gate 15 GiB e consenso licenze (`MapAnything` Apache-2.0, `Hunyuan3D-2.1` 2-Stage opzionale), Auto-Rigging `UniRig` + fallback cross-platform Blender 5.3 con `THREE.SkeletonHelper` e animazioni NLA (`TPose` / `Idle_Breath`).
- **Memoria `Sistema D+` & Vision Critic**. Collegamento del progetto 3D con la memoria persistente, revisione visiva limitata a 2 passaggi con scaricamento automatico del VLM e export `.glb` / `.blend` / `.fbx` / `.step` / `.stl`.
- **Model Auto-Tune & Bob 3D**. Ricerca automatica della configurazione runtime ottimale (GPU layers, KV-cache, Flash Attention, draft DFlash, anti-spill) salvata in SQLite (6 rotte `/v1/autotune/*` deduplicate in `prism_core/routes.py`), integrazione `Bob` CLI come tool agentici (`bob_spec`, `bob_eval`) e badge versione `AppVersion`.
- **Documentazione & API allineate**. Aggiornamento completo di `README.md`, `docs/ARCHITECTURE.md`, `docs/API_REFERENCE.md`, `docs/MEMORY_ENGINE.md` e `STUDIO3D_SKILL.md` su tutte le 15 sezioni UI, i 38 comandi IPC Tauri e i 103 endpoint HTTP del sidecar.

[Note di rilascio v0.6.0 e architettura Studio 3D](docs/RELEASE_v0.6.0.md).

## v0.5.1 · 19 dicembre 2026

- **Muse Glimmer 1.5 30B**. Aggiunti i profili Uncensored IQ3_S e standard Unsloth IQ3_M nel catalogo. Il runtime riconosce il draft DFlash abbinato e avvia il proiettore visivo quando servono immagini o fotogrammi.
- **Chat**. La finestra si può ridimensionare in verticale da 420 px. Cronologia e area di scrittura gestiscono lo spazio in modo indipendente. I tok/s durante la generazione arrivano dal runtime. Gli errori HTTP mostrano anche il dettaglio restituito dal server.
- **Progetti e skill**. La chat usa il workspace selezionato e può importare un repository pubblico di skill da GitHub. Le operazioni dell'agente pubblicano aggiornamenti e richieste di approvazione da Chat.
- **Interfaccia**. Rimossi Freefall, ECC e i comandi separati per Agent ON, Blender, Sculta e Blender headless dalla chat. Studio 3D mantiene il proprio accesso.
- **Studio 3D**. Supporto a piani parametrici, geometria B-Rep con FreeCAD e render Blender Cycles AgX. La skill di facciata convalida i piani da immagini. Il flusso può stimare la camera e mantenere una traccia degli artefatti.
- **Benchmark**. I benchmark nativi conservano le misure effettive e scaricano il modello al termine, anche in caso di errore o cancellazione.

[Note di rilascio, configurazione Muse e limiti delle misure](docs/RELEASE_v0.5.1.md).
