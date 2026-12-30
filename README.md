# NorelecBot

Bot HTTP standalone (`curl_cffi`) per `https://norelecbot.norelec.it/`.

Documentazione collegata:
- **[STRATEGIES.md](STRATEGIES.md)**: descrizione tecnica completa di tutte le strategie di gioco, formule di routing, logistica, stamina, gestione waypoint e logiche anti-`@djjeck` / Kio.
- **[API_FLOW.md](API_FLOW.md)**: riepilogo degli endpoint REST utilizzati dal client.

---

## Requisiti

- **Python** `>= 3.10`
- **[uv](https://docs.astral.sh/uv/)** (gestione ambiente virtuale e dipendenze)
- **`tmux`** (opzionale, richiesto solo per `./run_tmux.sh`)
- **`playwright`** (opzionale, non incluso in `pyproject.toml`, richiesto solo da `recorder.py` per registrare traffico browser)

---

## Installazione e configurazione

```bash
uv sync
cp .env.example .env
chmod 600 .env
# Inserisci GAME_USERNAME e GAME_PASSWORD in .env
```

### Variabili d'ambiente (`.env`)

Tutte le impostazioni configurabili tramite `.env` (i flag da riga di comando hanno sempre la precedenza dove applicabile):

| Variabile | Default | Descrizione |
|---|---|---|
| `GAME_URL` | `https://norelecbot.norelec.it/` | URL base del server (usato da `bot.main` e `recorder.py`). |
| `GAME_USERNAME` | — | Username di login (sovrascrivibile con `-u`). |
| `GAME_PASSWORD` | — | Password di login (sovrascrivibile con `-p`). |
| `BOT_TARGETS` | `yellow,kio` | Target di conquista se `-t` e l'argomento posizionale non sono passati. Valori: `white`, `yellow`, `red`, `kio`, `all`. |
| `REOPTIMIZE_WAYPOINTS` | `false` | Se `1`, `true` o `yes`, attiva la riottimizzazione dei waypoint (equivalente a `--reoptimize-waypoints`). |
| `PRIORITIZE_DJJECK` | `false` | Se `1`, `true` o `yes`, attiva la priorità assoluta sui pianeti `red` (equivalente a `--prioritize-djjeck`). |
| `CAMP_KIO` | `false` | Se `1`, `true` o `yes`, dedica 1 waypoint su Kio, dà priorità ad abbatterla se `hp > 1` (con ricarica/riparazione e riattacco), le fa una razzia mirata sopra il `75%` anche durante il tour e con `-t kio` conquista prima i suoi pianeti `gray lv > 0` (equivalente a `--camp-kio`). |
| `KIO_LOOT_THRESHOLD_RATIO` | `0.75` | Frazione della soglia di riparazione (`hull - 1`) oltre la quale `--camp-kio` saccheggia Kio a `1 HP` (`0.75` = ~`4.500` palle). |
| `KIO_LOOT_MAX_HITS` | `3` | Numero massimo di colpi per ogni razzia su Kio a `1 HP` (`3` colpi riducono di ~`58%` il carico limitando a `3` le notifiche di sconfitta nel gruppo). |
| `KIO_HUNT_MAX_SECS` | `120` | Con `--camp-kio`, Kio a `> 1 HP` viene inseguita solo se raggiungibile entro N secondi (diretto o via waypoint); altrimenti il bot continua a conquistare e la attacca quando è vicina (sempre inseguita se non restano altri bersagli). |
| `DOWNGRADE_PLANETS` | `false` | Se `1`, `true` o `yes`, attiva la modalità downgrade di tutti i propri pianeti (ed eventuali target `-t`) a livello `0` (equivalente a `--downgrade-planets`). |
| `HELP_KIO` | `false` | Se `1`, `true` o `yes`, attiva il supporto a Kio: potenzia i suoi grigi (no capitale) a livello `5`, abbassa propri e nemici vicini a livello `0`, dà priorità all'anello vicino a Kio e parcheggia nei santuari (equivalente a `--help-kio`). |
| `MAX_CLAIM_PLANETS` | `0` | Se `> 0`, abilita la conquista dei pianeti `white` solo quando possiedi al massimo `N` pianeti (`0` = soglia automatica basata su `claim_cost <= stiva`, ~`37` pianeti con stiva `120k`). |
| `MAX_WAYPOINTS` | `16` | Numero massimo di waypoint custom calcolati oltre al waypoint di default (capitale). |
| `WAYPOINT_SYMBOL` | `★` | Prefisso applicato ai nomi dei pianeti impostati come waypoint (usato anche da `rename_planets.py`). |
| `AMMO_MIN_RATIO` | `0.5` | Soglia minima di riempimento stiva (`0.5` = 50% di `hold`) sotto cui la simulazione inserisce un checkpoint di ricarica grey ball (salvo target `gray` auto-sufficienti). |
| `HULL_MIN_RATIO` | `0.9` | Rapporto `hp / hull` sotto cui il bot ripara automaticamente a inizio ciclo. |
| `TERRAFORM_COLORS` | `white` | Colori (separati da virgola) da terraformare a livello 5 dopo la conquista; qualsiasi pianeta conquistato con `level < 5` viene comunque portato a livello 5. |
| `EST_BALLS_PER_CONQUEST` | `6000` | Consumo stimato di grey ball per ogni conquista non-`white` durante la pianificazione dei checkpoint di rifornimento. |
| `UPGRADE_MY_PLANETS` | `1` | Se diverso da `0`/`false`/`no`, a fine giro potenzia a livello 5 i propri pianeti ancora sotto livello 5. |
| `KEEP_KIO_LV0_TRAP` | `1` | Se diverso da `0`/`false`/`no`, quando Kio possiede `>= 2` pianeti conquista prima quelli `lv > 0` per mantenere il suo pianeta `lv=0` come capitale provvisoria (e azzera gratis `MFNB #134` quando si ripara su tale trappola). |

> **Nota autenticazione**: il token JWT ottenuto al login viene salvato localmente in `.token-<username>`, uno per account (`chmod 600`), e riutilizzato finché manca più di 1 ora alla scadenza (rinnovato automaticamente su `401`).

---

## Comandi disponibili

### 1. Avvio consigliato in background (`./run_tmux.sh`)

```bash
chmod +x run_tmux.sh
./run_tmux.sh [OPZIONI_BOT...]
```

Cosa fa lo script:
1. Verifica la presenza di `uv`, `tmux` e del file `.env` (a meno che non venga passato `-u` nei parametri).
2. Esegue `uv sync --quiet` per allineare le dipendenze.
3. Se esiste già una sessione `tmux` chiamata `norelecbot`, si riattacca a quella sessione invece di avviarne una seconda.
4. Altrimenti crea la sessione `norelecbot` in background, inoltra tutti i parametri passati a `uv run python -u -m bot.main ...`, salva l'output su `bot.log` (`tee -i -a bot.log`) e apre la vista interattiva.

Gestione sessione `tmux`:
- **Staccarti lasciando il bot attivo**: `Ctrl+B` poi `D`
- **Riattaccarti al log in diretta**: `tmux attach -t norelecbot`
- **Fermare il bot in sicurezza** (attende la fine dell'azione corrente): `Ctrl+C` dentro `tmux`; un secondo `Ctrl+C` lo ferma subito
- **Arresto forzato immediato**: `tmux kill-session -t norelecbot`

### 2. Avvio diretto (`bot.main` / `norelecbot`)

```bash
# Tramite modulo Python
uv run python -u -m bot.main [OPZIONI...]

# Tramite entry-point definito in pyproject.toml
uv run norelecbot [OPZIONI...]
```

### 3. Utility di rinomina pianeti (`rename_planets.py`)

Rinomina i pianeti propri (senza mai toccare la capitale) con coordinate polari dal centro `<DIR>-<DIST> <COMUNE>` usando i soli nomi dei comuni campani (senza provincia, max 32 caratteri), anteponendo `★ ` ai nodi waypoint e aggiungendo numeri romani (`II`, `III`, ...) solo in caso di collisioni.

```bash
uv run python rename_planets.py [OPZIONI...]
```

| Flag | Comportamento |
|---|---|
| *(nessuno)* | Aggiorna solo i pianeti senza nome valido del formato attuale o con prefisso `★` disallineato rispetto ai waypoint attivi. |
| `--dry-run` | Modalità anteprima: stampa tutte le modifiche calcolate (`[DRY-RUN] id: 'vecchio' -> 'nuovo'`) senza inviare `PUT`. |
| `--rebalance` | Riassegna anche i pianeti già validi che portano un suffisso romano (`II`, `III`, `IV`, ...) scegliendo parole libere non numerate. |
| `--all` | Riassegna da zero tutti i pianeti propri (esclusa sempre la capitale). |

*(Nota: `rename_planets.py` utilizza l'host `https://norelecbot.norelec.it` e legge le credenziali tramite `Auth()` da `.env`.)*

### 4. Utility di cattura traffico (`recorder.py`)

Strumento di sviluppo per ispezionare eventuali nuove chiamate API dal browser web:

```bash
uv run --with playwright python recorder.py
```

Apre Chromium con profilo persistente `./browser_profile`, tenta il login automatico con `GAME_USERNAME`/`GAME_PASSWORD` e salva richieste/risposte `fetch`/`xhr` in `captured_traffic.json`.

---

## Flag e opzioni CLI del bot (`bot.main`)

| Flag / Argomento | Valori / Tipo | Default | Funzionamento |
|---|---|---|---|
| `targets_pos` | `white,yellow,red,kio,all` | *(opzionale)* | Scorciatoia posizionale per `-t` (es. `./run_tmux.sh yellow,red`). Ignorato se è presente `-t/--targets`. |
| `-t`, `--targets` | Lista separata da virgole | `BOT_TARGETS` oppure `yellow,kio` | Seleziona quali categorie di pianeti conquistare. `all` espande a `white,yellow,red,kio`. |
| `-u`, `--username` | Stringa | `GAME_USERNAME` in `.env` | Sovrascrive lo username di gioco. |
| `-p`, `--password` | Stringa | `GAME_PASSWORD` in `.env` | Sovrascrive la password di gioco. |
| `--setup-waypoints` | Flag booleano | `False` | Prima di avviare il ciclo di conquista, calcola i waypoint ottimali mancanti, costruisce un tour e visita/salva tutti i waypoint finché non vengono raggiunti o si satura il limite (a meno di `--reoptimize-waypoints`). |
| `--reoptimize-waypoints` | Flag booleano | `REOPTIMIZE_WAYPOINTS` / `False` | Ricalcola la griglia ideale di waypoint (1 default + fino a `MAX_WAYPOINTS` custom) riutilizzando i waypoint salvati entro peso `<= 75`, poi sostituisce gradualmente quelli obsoleti mentre il bot viaggia, passa entro `90s` o a fine giro. Con `--camp-kio`, riserva `1` slot su Kio e ottimizza i restanti `15`. |
| `--prioritize-djjeck` | Flag booleano | `PRIORITIZE_DJJECK` / `False` | Aggiunge automaticamente `red` ai target attivi e dà precedenza assoluta a **tutti** i pianeti rossi finché ce ne sono di conquistabili; sospende inoltre l'intercettazione anticipata di Kio lungo il tour. |
| `--camp-kio` | Flag booleano | `CAMP_KIO` / `False` | Dedica 1 waypoint sentinella fisso su Kio (mai sostituito da `--reoptimize-waypoints` e mai usato per salti verso altri target). Se Kio è viva (`hp > 1`, es. `6000 HP`), le dà priorità assoluta ricaricando palle grigie e riattaccandola dopo eventuali sconfitte finché non torna a `1 HP`; mentre è a `1 HP`, il contatore interno traccia l'accumulo e appena supera il `75%` (`KIO_LOOT_THRESHOLD_RATIO`) — anche mentre sono attive altre conquiste — esegue `KIO_LOOT_MAX_HITS` (`3`) colpi mirati gratis. Con `-t kio` (fuori da `priority_mode`) conquista inoltre prima i pianeti `gray` `lv > 0` di Kio per eliminarne le basi di cura rapide. |
| `--downgrade-planets` | Flag booleano | `DOWNGRADE_PLANETS` / `False` | Visita in ordine `plan_tour` tutti i pianeti posseduti sopra livello `0` e li terraforma fino al livello minimo (`0`) lungo l'asse più corto (`<= 8` o `>= 90` in batch fino a `50` step), disabilitando `UPGRADE_MY_PLANETS`. Se `-t` / `BOT_TARGETS` non sono specificati, imposta target vuoti (`[]`, nessuna conquista); se passati esplicitamente (es. `-t red`), conquista anche quelli lasciandoli a livello `0` e poi abbassa i propri pianeti. |
| `--help-kio` | Flag booleano | `HELP_KIO` / `False` | Aiuta Kio e la attira sui propri pianeti: esclude Kio da qualsiasi attacco/cattura disattivando anche `--camp-kio`, potenzia a livello `5` i suoi pianeti `gray` non-capitale (`len(kio) >= 2`, `with_bio=False`), preserva la tua capitale (inattaccabile da Kio, per mantenere la fonte grigia) e abbassa a livello `0` prima i propri pianeti più vicini a Kio (e poi gli altri), conquista prima i `red`/`yellow` vicini a Kio e, con `-t white`, rivendica sempre **il pianeta bianco più vicino a Kio** portandolo a livello `0`, poi parcheggia al santuario in attesa. Senza `-t` / `BOT_TARGETS` parte con target vuoti (`[]`). |
| `--max-claim-planets N` | Intero | `MAX_CLAIM_PLANETS` / `0` | Limita la conquista dei pianeti liberi (`white`): se `N > 0`, esclude i `white` finché possiedi `> N` pianeti (oltre al blocco automatico quando `claim_cost > hold`, cioè ~`37` pianeti con stiva `120k`). Utile con `-t white` + `--help-kio`/`--downgrade-planets`. |

---

## Esempi rapidi d'uso

```bash
# 1. Modalità predefinita: conquista gialli + pianeti di Kio, intercetta Kio quando conveniente
./run_tmux.sh

# 2. Combo completa anti-10 (gialli), anti-djjeck (rossi) e presidio fisso su Kio + waypoint ottimali
./run_tmux.sh -t yellow,red,kio --camp-kio --reoptimize-waypoints

# 3. Svuota prioritariamente tutti i pianeti di @djjeck (red) mantenendo comunque il presidio su Kio
./run_tmux.sh -t yellow,red,kio --camp-kio --prioritize-djjeck

# 4. Prepara subito tutti i 16 waypoint mancanti prima di iniziare le conquiste
./run_tmux.sh -t yellow,red,kio --camp-kio --setup-waypoints --reoptimize-waypoints

# 5. Espansione totale inclusi i pianeti bianchi liberi (con checkpoint rifornimento automatici)
./run_tmux.sh -t all

# 6. Avvio diretto senza .env passando credenziali da CLI
uv run python -u -m bot.main -u MioUtente -p MiaPassword -t yellow,kio

# 7. Porta tutti i propri pianeti al livello minimo possibile (0) senza conquistare altri target
./run_tmux.sh --downgrade-planets

# 8. Aiuta Kio a espandersi (potenzia i suoi grigi, indebolisce propri e nemici vicini a lv 0, poi parcheggia al santuario)
./run_tmux.sh --help-kio

# 9. Risetta waypoint, conquista red/yellow attirando Kio sui propri pianeti a lv 0, conquista white sotto i 37 pianeti a lv 0
./run_tmux.sh -t white,yellow,red --help-kio --downgrade-planets --reoptimize-waypoints --setup-waypoints --max-claim-planets 37
```

---

## Panoramica delle strategie (sintesi)

1. **Priorità conquiste**: in condizioni normali il bot pianifica il giro ottimo (`Nearest Neighbor + 2-opt`) considerando sia il volo diretto sia i salti istantanei (`jump`) dai waypoint salvati.
2. **Attacchi e conquiste senza cariche**: sia gli attacchi tra navi (`attack-ship`) sia le conquiste pianeti (`conquer`) sono gratuiti (`0` cariche stamina, `0` batteria) e avvengono senza attese tra una conquista e l'altra; eventuali navi difensive di `@djjeck` (`owner_id == 2`) trovate in orbita fanno saltare subito il pianeta per 30 minuti evitando scontri inutili.
3. **Gestione Kio H24 (`KEEP_KIO_LV0_TRAP`, `--camp-kio`)**: conquista i pianeti di Kio di qualsiasi colore H24, non blocca permanentemente la sua capitale provvisoria sull'ultimo pianeta, mantiene una zona cuscinetto esca vicino a Kio quando ci sono almeno 6 bersagli, intercetta gratis `MFNB #134` quando conveniente e — con `--camp-kio` — le riserva 1 waypoint dedicato (intoccabile da riottimizzazione e navigazione ordinaria), dà priorità ad abbatterla se `> 1 HP` ricaricando grey ball sulle fonti e riattaccandola finché necessario, a `1 HP` ne traccia le palle per rubarle `3` colpi (~`58%`) sopra il `75%` anche durante il tour, e con `-t kio` toglie prima i suoi pianeti `gray lv > 0` preservando l'eventuale trappola `gray lv = 0`.
4. **Controllo `@djjeck` a isteresi**: se `red` è attivo e `@djjeck` supera i `33` pianeti, attiva la modalità prioritaria finché non scende a `<= 29` (sotto la soglia critica `37`), lasciando a Kio i pianeti rossi più vicini a lei e catturando al volo i rossi incontrati lungo la rotta.

Per tutti i dettagli algoritmici, le soglie numeriche e le formule complete consulta **[STRATEGIES.md](STRATEGIES.md)**.
