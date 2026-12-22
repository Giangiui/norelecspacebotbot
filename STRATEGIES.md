# Strategie e Meccaniche Interne di NorelecBot

Questo documento descrive nel dettaglio tutte le logiche implementate in `bot/main.py`, `bot/actions.py` e `bot/names.py`.

---

## 1. Classificazione dei pianeti e filtri di ammissibilità

Ad ogni iterazione di `cycle()` il bot legge `/api/galaxy/ownership`, `/api/galaxy/sanctuaries` e `/api/galaxy/graph` e classifica ogni nodo pianeta (`n["p"]` vero, esclusi santuari) in 4 categorie (`classify`):

| Categoria | Regola di classificazione | Note |
|---|---|---|
| `white` | `owner is None` | Pianeti liberi (claim invece di conquer). Esclusi automaticamente se in pausa `skip_whites_until` (30 min dopo claim fallito per costo) o se `estimated_claim_cost() > hold`. |
| `kio` | `owner == -3` | Tutti i pianeti di Kio, di **qualsiasi colore** (attivo H24, nessuna limitazione oraria o sul solo grigio). |
| `red` | `owner > 0` con `(owner_id - 1) % 12 + 1 == 2` | Pianeti rossi secondo la palette deterministica lato client (corrisponde a `@djjeck`, `owner_id == 2`). |
| `yellow` | `owner > 0` con `(owner_id - 1) % 12 + 1 == 4` | Pianeti gialli secondo la palette del client (es. `owner_id == 4, 16, 28...`). |

I propri pianeti (`owner == player_id`) con `ball_color == "gray"` diventano automaticamente le **sorgenti di rifornimento (`sources`)**.

### Filtri applicati prima della pianificazione del tour
Un candidato viene escluso se:
1. È in `game.skip` (permanente nella sessione) oppure `now < game.skip_until[cand]` (pausa temporanea, tipicamente 30 min / 1 ora).
2. Il proprietario è in `game.allied_owners | game.unattackable_owners()` (giocatori con `novice_protected=True` o nella stessa `faction_id` del bot, oltre a eventuali alleanze rilevate a runtime su errori `"faction"`/`"ally"`/`"cannot be conquered"`).
3. È un santuario (`is_sanctuary=True` → aggiunto a `game.skip`).
4. È una capitale (`is_capital=True`):
   - Per giocatori normali → aggiunto a `game.skip` permanentemente.
   - Per **Kio** (`owner == -3`) → saltato **solo sul momento**, mai aggiunto a `game.skip`: l'ultimo pianeta di Kio diventa temporaneamente capitale ma torna subito conquistabile appena Kio conquista un secondo pianeta.
5. C'è una nave ferma sul nodo (`next_hop_node_id is None`), **con l'eccezione delle navi di Kio (`owner_id == -3`) sui pianeti di Kio**, che il bot può abbattere gratuitamente prima di conquistare.

---

## 2. Calcolo dei tempi, ottimizzazione tour (TSP) e Jump

### Peso degli archi e stima tempi (`dist`, `est_travel_secs`)
- **Peso server-side dell'arco (`dist`)**: usa la lookup table empirica `DISTANCE_CDF_KNOTS` sulla distanza euclidea interpolata linearmente e invertita su `NormalDist(35.0, 25.0 / 3.0)` troncata fra `10` e `60` minuti (`max(1, round(mins * 60 / 30))`).
- **Tempo di volo base**:
  $$\text{secs} = \text{weight} \times \frac{7.5}{\text{engine\_speed}}$$
- **Penalità di rischio guasti (`with_hop_risk=True`)**: per ogni hop lungo il percorso considera l'`8%` di probabilità evento da `+600s` mitigata dalla velocità motori:
  $$\text{hop\_risk} = 0.08 \times \max(0.15,\; 1 - 0.05 \times \text{spd}) \times 600$$
  (a motore livello 6 corrisponde a `+33.6s` medi per hop).

### Pianificazione percorso (`plan_tour`)
1. Costruisce con Dijkstra cachato (`path_costs`) le distanze dal nodo corrente e da tutti i bersagli e waypoint salvati.
2. **Fase 1 — Nearest Neighbor (`NN`)**: seleziona iterativamente il prossimo nodo che minimizza il tempo con rischio hop, confrontando il volo diretto con un eventuale salto istantaneo su un waypoint salvato (`jump`). Il jump viene preferito se risparmia almeno **`45s`** a cooldown pronto (`25s` se bisogna attendere il cooldown del jump).
3. **Fase 2 — Raffinamento `2-opt`**: migliora l'ordine di visita (`2` passate se `n_targets > 80`, `4` passate altrimenti) simulando passo per passo l'evoluzione reale del cooldown jump (`jump_cooldown_secs = 300s`) e richiedendo un risparmio netto di almeno **`90s`** (`60s` se in cooldown) per attivare un jump nella sequenza.

### Navigazione attiva e Jump in `go()`
Prima di lanciare `/move`:
- Se `energy >= 200` ed esistono `saved_wps`, cerca il waypoint che minimizza `wait_cd + wp_secs` con risparmio minimo di `45s` (`jump` pronto) o `25s` (in cooldown).
- **Se la nave è già in volo** (`next_hop_node_id` presente): devia fermandosi su `stop_node` e salta subito verso il waypoint solo se `rem_stop + best_total_secs + 30 < direct_secs`.
- Dopo ogni `/jump`, se il waypoint raggiunto è un nostro pianeta e `hp < hull`, esegue subito `repair()`; se ha `ball_color == "gray"` e la stiva non è piena, carica le palle grigie con `load_gray_if_any()`.

---

## 3. Strategia Waypoint e `--reoptimize-waypoints`

### Selezione matematica (`compute_target_waypoints`)
Calcola una copertura ottimale composta dai waypoint di default (capitale) + fino a **`MAX_WAYPOINTS` (`16`)** waypoint custom:
1. **Modalità standard**: mantiene fissi **tutti** i waypoint già salvati e riempie solo gli eventuali slot liberi.
2. **Modalità `--reoptimize-waypoints`**: mantiene fissi solo i waypoint di default più l'eventuale waypoint sentinella dedicato a Kio (`fixed_custom` quando `--camp-kio` è attivo, occupando 1 dei `16` slot custom e ottimizzando i restanti `15`), e calcola da zero la griglia globale ottimale tramite:
   - Inizializzazione *greedy farthest-first* su tutti i nodi pianeta;
   - Fino a `2` passate di scambio locale minimizzando $\sum \text{dist}_{\min} + 0.3 \times \max(\text{dist}_{\min})$;
   - **Sostituzione conservativa**: se uno slot calcolato dista in peso Dijkstra `<= 75` da un waypoint custom già esistente (non altrimenti assegnato), riusa il waypoint esistente evitando spostamenti inutili;
   - Cache su memoria e su disco in `.wp_cache.json` indicizzata per dimensione grafo, archi, default e parametri.

### Salvataggio e rotazione automatica (`maybe_save_waypoint`)
Ogni volta che la nave si trova su un nodo appartenente a `desired_wps` e non ancora presente in `saved_wps`:
- Prova `save_waypoint()` e appone la stella `★` al nome del pianeta (`sync_waypoint_star`).
- Se raggiunge il limite di slot:
  - Senza `--reoptimize-waypoints`: imposta `waypoint_limit_reached = True` e smette di salvare nuovi waypoint (fatta eccezione per l'eventuale nodo protetto da `--camp-kio`, che può sostituire `1` waypoint non protetto più ridondante per garantirsi lo slot).
  - Con `--reoptimize-waypoints`: cerca i waypoint salvati **obsoleti** (non presenti in `desired_wps`, esclusi default e `protected_wps`), sceglie la vittima che ha la distanza minima verso gli altri waypoint salvati (massima ridondanza), la elimina con `DELETE /api/waypoints/{id}`, le toglie la stella `★` dal nome e salva il nuovo waypoint.

### Momenti in cui il bot imposta i waypoint mancanti (`reoptimize_wps=True`)
1. **Setup iniziale (`--setup-waypoints`)**: prima di iniziare il loop delle conquiste, visita e salva tutti i waypoint mancanti in ordine `plan_tour`.
2. **Al volo prima di partire (`<= 90s`)**: fuori da `priority_mode`, se un `needed_wps` dista `<= 90s` dalla posizione attuale, devia per salvarlo subito.
3. **Di passaggio lungo la rotta**: se per il prossimo target non conviene un `jump`, controlla `shortest_path_nodes(here, t)`: se uno dei nodi intermedi è in `needed_wps`, si ferma a salvarlo (e lo conquista se è un target valido) prima di proseguire.
4. **Durante l'attesa della stamina (`stamina_wait > 60s`)** o **a fine giro (`not tour_nodes`)**: sfrutta i tempi morti per andare a impostare il waypoint ottimale successivo.

---

## 4. Logistica Palle Grigie e Checkpoint (`build_checkpoints`, `pick_best_source`)

Prima di partire verso il primo target del tour, il bot simula la sequenza `tour` trattenendo traccia della stiva stimata `sim_gray`:
- **Per i `white`**: usa la formula progressiva server `estimated_claim_cost(offset=claimed)` basata su `CLAIM_BALL_COST` e `CLAIM_COST_GROWTH`; richiede `sim_gray >= step_cost`.
- **Per gli altri target**: usa `EST_BALLS_PER_CONQUEST` (default `6000`) e fissa la soglia minima a $\max(\text{hold} \times \text{AMMO\_MIN\_RATIO},\; 2 \times \text{est\_step\_cost})$.
- **Auto-ricarica su target grigi (`can_self_refill`)**: se il pianeta bersaglio non è `white`, ha `ball_color == "gray"` e in stiva ci sono almeno `2 * est_step_cost` palle, **non** forza il rifornimento preventivo perché ricaricherà direttamente dal pianeta conquistato.
- Se serve un checkpoint (`plan[0][0] == "refill"`), `pick_best_source()` sceglie la sorgente grigia propria che minimizza il tempo totale `detour(here -> src, anche via jump) + volo(src -> next_target)`. Se quella sorgente ha inventario `0`, prova la migliore sorgente alternativa non vuota.
- Prima di caricare da un pianeta (`load_gray`), chiama `discard_non_gray_balls()` per distruggere eventuali loot di altri colori che bloccherebbero spazio in stiva.
- Durante la ricarica stamina (`stamina_wait > 60s`), se la stiva è sotto `85%` (`gray_qty < hold * 0.85`), il bot può sfruttare l'attesa per rifornirsi.

---

## 5. Stamina, Energia, Combattimenti Navi e Riparazioni

### Differenza fra attacchi tra navi e conquiste
- **Attacchi nave → nave (`/api/ships/{id}/attack-ship`)**: **gratuiti** (`0` cariche stamina, `0` batteria).
- **Conquiste (`/api/planets/{pid}/conquer`)**: consumano carica stamina (`ATTACK_CHARGES_MAX = 3`, 1 carica ogni `ATTACK_CHARGE_SECS = 1200s`) e frazione batteria (`ATTACK_ENERGY_BATTERY_FRACTION = 0.5`).

`attack_wait_secs()` calcola il massimo tra:
- l'attesa finché non è disponibile almeno 1 carica (`attack_recharged_at - (MAX - 1) * CHARGE_SECS - now`);
- il tempo stimato di ricarica batteria fino a `battery_capacity * ATTACK_ENERGY_BATTERY_FRACTION` usando `(generator_production - energy_consumption_idle)`.

### Sequenza di combattimento e conquista (`conquer`, `clear_kio_mfnb`, `_fight_blocking_ship`)
1. Su pianeti `kio`: `clear_kio_mfnb(pid)` verifica `detected_ships(pid)` e abbatte eventuali navi `MFNB` / `owner_id == -3` con `hp > 1` **senza attendere la stamina**, riparando prima/dopo se `hp < hull` o subisce danni.
2. In `conquer(pid)`:
   - **Pre-controllo difensori prima della stamina**: se `detected_ships(pid)` mostra già una nave del proprietario del pianeta o di `@djjeck` (`owner_id == 2`), la gestisce subito **senza aspettare i 20 minuti di stamina**:
     - se la nave appartiene a `@djjeck` (`owner_id == 2` o username `djjeck`), **non** la attacca e mette il pianeta in pausa per 30 minuti (`skip_until`);
     - altrimenti la attacca gratuitamente (`_fight_blocking_ship`).
   - Attende `wait_attack_ready()` e invia `POST /conquer`.
   - Gestisce automaticamente risposte `4xx`:
     - `"defender ship"` / `"blocks conquest"` → esegue scansione difensori (fino a 2 retry da 5s se non ancora rilevata, altrimenti skip 30 min) e applica la stessa regola sopra;
     - `"cooldown"` / `"stamina"` / `"charge"` / `"energy"` / `"battery"` → attende `wait_attack_ready()` (o 20s) e ritenta;
     - `"damaged"` → chiama `repair()` e ritenta;
     - `"faction"` / `"ally"` / `"cannot be conquered"` → aggiunge `owner_id` a `allied_owners` e salta il pianeta per 1 ora.
3. Riparazione scafo (`repair`): eseguita a inizio ciclo se `hp < hull * HULL_MIN_RATIO` (`0.9`) e al termine di una conquista/combattimento se `hp < hull`.

---

## 6. Strategia Anti-`@djjeck` (`red`)

Il bot dispone di **tre livelli** di gestione per `@djjeck` (`owner_id == 2`, colore `red`):

1. **Modalità forzata (`--prioritize-djjeck`)**:
   - Aggiunge automaticamente `red` a `enabled` indipendentemente dai target richiesti;
   - Finché esistono bersagli rossi validi, sostituisce l'intero tour con i soli `red_targets` e disattiva l'intercettazione anticipata di Kio a stamina pronta.
2. **Controllo dinamico a isteresi (senza `--prioritize-djjeck`, quando `"red"` è nei target e `@djjeck` è attaccabile)**:
   - Se `@djjeck` possiede **`> 33` pianeti**, attiva `game.djjeck_purge = True` (obiettivo riportarlo `<= 29`, sotto la soglia di espansione/costo `37`).
   - **Sinergia con Kio durante `djjeck_purge`**: se le navi di Kio sono localizzate, i pianeti rossi su cui Kio sta già volando oppure entro peso Dijkstra `<= 125` da Kio vengono temporaneamente esclusi da `far_reds` (*"li attacca Kio gratis"*), così il bot attacca i rossi lontani mentre Kio erode quelli vicini.
   - Appena `@djjeck` scende a **`<= 29` pianeti**, disattiva `djjeck_purge` e attiva `game.djjeck_cleanup = True`, che raccoglie ancora eventuali suoi pianeti vicini entro `180s` prima di tornare al giro standard.
3. **Cattura al volo lungo la rotta**:
   - Se `"red"` è attivo e il bot sta andando verso un target non-`red` senza usare un `jump`, controlla `shortest_path_nodes(cur, t)`: se il cammino minimo passa su un pianeta `red` conquistabile, si ferma e lo conquista al volo (`conquer_on_route`).

---

## 7. Strategia verso Kio (`MFNB #134`)

### Cuscinetto esca (`Kio`)
Quando `"kio"` è nei target, ci sono almeno `6` bersagli validi e il bot **non** è in `priority_mode` (`--prioritize-djjeck`, `djjeck_purge` o `djjeck_cleanup`), i pianeti non-Kio entro peso Dijkstra `<= 125` da Kio vengono temporaneamente lasciati come **esca** (`far_targets`). In questo modo Kio resta in zona ad attaccare pianeti vicini anziché disperdersi lontano sulla mappa, e i pianeti appena presi da Kio diventano subito nostri bersagli.

### Predizione bersagli (`predict_kio_next_target`, `predict_kio_chain`)
Simula fino a 5 mosse future di Kio usando:
- esclusione automatica di santuari, capitali, pianeti di Kio, bianchi se `kio_count >= 20`, e proprietari non attaccabili da Kio (`kio_unattackable_owners()`: novizi + alleati nella stessa fazione di `-3`, es. `[REGNP]`);
- inclusione di navi avversarie ferme (non alleate di Kio e fuori dai santuari);
- velocità motori Kio (`7.5 / 6.0` secondi/peso) + sosta stimata `45s` per pianeta.

### Presidio fisso, abbattimento prioritario e razzia stiva (`--camp-kio` / `CAMP_KIO`)
Quando `--camp-kio` è attivo (anche se `kio` non è in `-t` oppure durante `--prioritize-djjeck` / `djjeck_purge`):
- **Selezione e protezione di 1 waypoint sentinella (`pick_kio_camp_waypoint`)**: sceglie `1` nodo dedicato su Kio secondo priorità deterministica — (1) pianeta Kio `lv=0`, (2) capitale provvisoria di Kio, (3) primo pianeta di Kio disponibile, (4) nodo attuale/destinazione di `MFNB #134` (preferendo a parità un nodo già salvato per evitare rotazioni inutili). Lo blocca in `fixed_custom` / `protected_wps` occupando `1` dei `16` slot custom: `--reoptimize-waypoints` non lo sposta né lo rimpiazza mai (ottimizzando gli altri `15`), e se non è ancora salvato il bot lo visita e lo salva subito (anche in `--setup-waypoints`).
- **Isolamento dalla navigazione ordinaria (`nav_wps = saved_wps - protected_wps`)**: tutte le pianificazioni e i viaggi non-Kio (`plan_tour`, `build_checkpoints`, `near_wps`, `needed_wps`, rifornimenti grey ball, terraform, catture al volo e `go(t)`) ricevono `nav_wps`, quindi **non usano mai** il waypoint sentinella di Kio come scorciatoia.
- **Priorità assoluta se viva (`hp > 1`, es. `6000 HP` — `hunt_kio_6000`)**: se `MFNB #134` ha `hp > 1` (compresa un'eventuale Kio ferita sotto metà vita, inseguita con `track_wounded=True`), `--camp-kio` interrompe subito anche `wait_attack_ready()` (`w > 10s`) e le dà la precedenza prima delle conquiste: verifica prima scorte/HP (richiedendo almeno `min(hold * 0.5, max(hull * 2, 12000))` grey ball se deve viaggiare verso Kio piena per coprire una eventuale riparazione `2x` su nodo nemico), altrimenti passa sulla miglior sorgente grigia (`pick_best_source` / `plan_tour` — camminando senza `/jump` se ridotta a `1 HP` poiché il server vieta i salti a `1 HP` — caricando e riparando al `1x` della colonia), poi usa tutto `saved_wps` per raggiungerla e riattaccarla fino a ridurla a `1 HP` (azzerando il contatore palle).
- **Contatore interno delle palle e razzia mirata >75% / 3 colpi a `1 HP` nei cooldown (`update_kio_ball_counter`, `raid_kio_loot`)**: il bot calcola la produzione grigia dei pianeti grigi/capitale di Kio (`_kio_gray_income_rate` con `production_efficiency`) e mantiene in memoria e in `.kio_balls_cache.json` una stima continua delle palle accumulate a `1 HP`. Nei **20 minuti di cooldown stamina** (`stamina_wait > 60` sia a inizio ciclo sia ogni `<= 20s` dentro `wait_attack_ready()`), se Kio è ferma a `1 HP` e supera il **`75%`** del costo di riparazione (`hull - 1` = `~4.500` palle, `KIO_LOOT_THRESHOLD_RATIO`), la raggiunge con `saved_wps`, assicura spazio in stiva (`ensure_loot_space`) ed esegue **`KIO_LOOT_MAX_HITS` (`3`)** attacchi gratis (`loot = qty // 4` per colpo, cioè `~57.8%` asportato scendendo intorno a `~1.960` palle) aggiornando poi la stima residua a `3 * last_loot`. Questo riduce le notifiche di sconfitta da `~25` a `3` per raid (~`4` msg/ora invece di `~29`) mantenendo oltre `8` minuti di margine sotto `5.999`.

### Intercettazione gratuita opportunistica e trappola capitale `lv=0` (`KEEP_KIO_LV0_TRAP=1`)
Il bot verifica se una nave di Kio è **attiva** (`is_kio_active_threat`: né relitto `hp <= 1`, né in ritirata `hp < hull / 2`), fuori dai santuari e non temporaneamente ignorata (`kio_ignored_target`):

- **Preservazione della trappola `lv=0`**: se `KEEP_KIO_LV0_TRAP` è attivo (default `1`) e Kio possiede `>= 2` pianeti di cui almeno uno a `level > 0` e uno a `level == 0`, il bot esclude dai bersagli (`cycle` e `conquer_on_route`) i pianeti Kio `lv=0` per conquistare sempre prima i `lv 1..5` e lasciare il pianeta `lv=0` (`1` grey ball/sec = ~100 min di riparazione a `1 HP`) come capitale provvisoria di Kio.
- **Reset gratuito sulla trappola `lv=0`**: se `MFNB #134` è parcheggiata su un pianeta Kio `lv=0` appena riparata (`hp >= hull / 2`) ed è raggiungibile in fretta (`<= 180s` diretto o `<= 175s` via jump), il bot la riporta subito a `1 HP` gratis (0 stamina) anche con cariche pronte (e fino a 2 colpi aggiuntivi se rilascia loot `>= 400`), resettando altri ~100 min di produzione.
- **Durante la navigazione di conquista**: `watch_kio=False` in `go(t)` → **non interrompe mai** un viaggio verso un pianeta da conquistare.
- **Con cariche pronte (`stamina_wait <= 60`, `tour_nodes` presente, fuori da `djjeck_purge`)**:
  - Priorità assoluta alle conquiste; oltre al reset della trappola `lv=0`, intercetta `MFNB #134` gratis solo se Kio è diretta o ferma **su un nostro pianeta (`my_nodes`)** e raggiungibile rapidamente entro **`90s` diretto** o **`75s` via jump** (`my_eta <= kio_rem + 30` se in volo, `my_eta <= 35` se ferma), **senza imboscate multi-hop** (`allow_ambush=False`).
- **In cooldown stamina (`stamina_wait > 60`) o senza altri target pianeta (`not tour_nodes`)**:
  - Se `--camp-kio` **non** è attivo, amplia il raggio a qualsiasi nodo attivo non-santuario entro **`200s` diretto** o **`150s` via jump** (`allow_any_target=True`, `allow_ambush=True`); con `--camp-kio`, l'abbattimento prioritario `> 1 HP` (`hunt_kio_6000`) scatta già a inizio ciclo e il cooldown `> 60s` viene usato per le razzie sulla stiva a `1 HP`.

**Condizioni di rientro immediato (`wait_arrival` / `intercept_kio`)**:
- Kio va fuori combattimento (`hp <= 1` o `hp < hull / 2`);
- Kio cambia destinazione (`next_hop_node_id` / `current_node_id` diverso dal nodo tracciato) → rivaluta o torna al giro;
- Kio resta ferma sullo stesso nodo tracciato oltre `75s` → esce per evitare attese infinite.

---

## 8. Post-conquista, Terraforming, Bio e Rinomina

1. **Carico automatico grey ball**: subito dopo ogni conquista andata a buon fine, se il pianeta ha `ball_color == "gray"`, carica le palle disponibili (`load_gray_if_any`).
2. **Terraforming e Biologia (`terraform`, `downgrade_planet`, `buy_missing_bio`)**:
   - In modalità ordinaria viene eseguito dopo claim/conquiste se `kind in TERRAFORM_COLORS` oppure `level < 5`.
   - Porta `atmosphere` e `temperature` verso `50` in batch fino a `10` step alla volta, calcolando con esattezza quanti step mancano al prossimo cambio di livello (`(rem_a + rem_t) - 20 * max(0, 4 - lvl)`) così da fermarsi immediatamente a comprare le specie mancanti (`grass`, `plants`, `trees`, `herbivores`, `carnivores`) a ogni passaggio di livello (se manca energia attende `60s` per errori transitori o abortisce subito su errori permanenti come `capital`/`defender`/`sanctuary`/`protected`; con `with_bio=False` salta l'acquisto bio).
   - Se `UPGRADE_MY_PLANETS` è attivo (default `1`) e non sono attivi `--downgrade-planets` o `--help-kio`, nei tempi morti di cooldown stamina (`> 60s`) o quando non ci sono nemici, porta a livello 5 i propri pianeti ancora `< 5` (con pausa 15 min se incompleto).
   - Con **`--downgrade-planets` (`DOWNGRADE_PLANETS`)**: disabilita `UPGRADE_MY_PLANETS`; se non sono specificati `-t`/`BOT_TARGETS`, lascia `targets = []` evitando qualsiasi conquista e visita in ordine `plan_tour` (con `2-opt` a finestra locale per `n > 80`) tutti i pianeti posseduti sopra livello `0`. Per ciascuno chiama `downgrade_planet(pid, target_level=0)`: calcola la distanza più breve da un'estremità (`atmosphere` o `temperature <= 8` oppure `>= 90`) ed invia batch fino a `50` step (rispettando `energy // step_cost`), portando l'intero impero — inclusi eventuali nuovi target `-t` appena conquistati — a livello `0`.
   - Con **`--help-kio` (`HELP_KIO`)**: trasforma il bot in alleato operativo di Kio (`MFNB #134`) attirandola sui propri pianeti:
     1. Rimuove `kio` dai target attivi, disattiva `--camp-kio` (nessun attacco, intercettazione o razzia contro `-3`) e disattiva l'esclusione esca dei `red` vicini a Kio in `djjeck_purge`.
     2. Quando Kio possiede almeno `2` pianeti, potenzia fino a livello `5` (`with_bio=False`, resa `6` grey/s) i suoi pianeti `gray` non-capitale sprovvisti di navi difensive (`energy >= 20`).
     3. Abbassa a livello `0` con `downgrade_planet` i propri pianeti non-capitale (`level > 0`), lasciando intatta la propria capitale (invulnerabile a Kio, così mantiene produzione grigia `6/s` per pagare i claim `white`) e dando **priorità ai `30` più vicini a Kio** per liberarle subito un anello di bersagli a guarnigione minima (`1000 HP`, `ATK=1`, `DEF=1`), ed evita di sprecare energia/ascension sabotando pianeti nemici i cui colori sono già inclusi nei `-t` attivi.
     4. Senza `-t`/`BOT_TARGETS` parte con `targets = []`; con `-t` esplicito (es. `-t white,yellow,red`) dà priorità ai `15` bersagli non-bianchi più vicini a Kio trasformando prima `red` (concorrenti) e `yellow` (`[REGNP]`, normalmente immuni a Kio) in **tuoi** pianeti a livello `0`. Quando restano solo `white` (con soglia opzionale `--max-claim-planets N` o `claim_cost <= hold`), sceglie automaticamente **il `white` più vicino a Kio** (`kio_ref`), lo rivendica senza attendere la stamina e lo porta subito a `level = 0` così Kio lo conquista in pochissimi salti.
     5. Quando ha esaurito gli interventi possibili (o ha `energy < 20`), parcheggia nel santuario più vicino (`sanctuaries`) per non ostacolare Kio né ingaggiarla con la propria nave da `6000 HP`.
3. **Aggiornamento dinamico mappa**: dopo ogni `claim` su un `white`, o quando `sync_galaxy_version()` rileva un cambio di versione del grafo, svuota le cache (`reload_galaxy`); se compaiono nuovi pianeti nei target (`known_targets`), logga il ricalcolo del percorso.
4. **Rinomina pianeti (`names.py`, `actions.py`)**:
   - Non modifica **mai** la capitale (`is_capital=True`).
   - Allinea i prefissi `★` (o `WAYPOINT_SYMBOL`) quando salva o elimina un waypoint (`sync_waypoint_star`).
   - I nuovi pianeti conquistati o rivendicati ricevono automaticamente un nome unico del tipo `[REDACTED]#189 <INSULTO>` (o `★ [REDACTED]#189 <INSULTO>` se waypoint), rispettando il limite server di `32` caratteri e numerando in romano (`II`, `III`, ...) se tutti gli insulti base risultano già usati in galassia.
   - *(Nota: la rinomina dinamica delle astronavi tramite `rename_ship()` / `SHIP_NAMES` è attualmente disabilitata di default tramite `self.enable_ship_rename = False` in `Game`.)*
