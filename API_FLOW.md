# API_FLOW – norelecbot.norelec.it

Base: `https://norelecbot.norelec.it` · JSON · da `captured_traffic.json` (378 richieste, 0 errori HTTP).

## 1. Login e sessione
- `POST /api/auth/login` body `{"username","password"}` → `{"token": <JWT HS256>, "player": {id, username, ascension, ...}}`.
- Nessun cookie né CSRF: tutte le chiamate usano `Authorization: Bearer <token>` + `Content-Type: application/json`.
- JWT: `sub`=player id, `exp` ≈ 30 giorni. Rinnovo = nuovo login.
- `GET /api/auth/me` → profilo del giocatore corrente.

## 2. Endpoint catturati
### GET
| Endpoint | Risposta (campi utili) |
|---|---|
| `/api/config/game-constants` | costanti (`CLAIM_BALL_COST`, ecc.) |
| `/api/ships/?owner_id=<player_id>` | `{"ships":[...]}` stato completo nave |
| `/api/ships/{id}` | `hull, hp, hold, energy, current_node_id, destination_node_id, next_hop_node_id, arrival_epoch_seconds, final_arrival_epoch_seconds, jump_cooldown_until, repair_cost, current_node{}` |
| `/api/ships/{id}/inventory` | `{"items":[{item_id, name, type:"balls_gray", quantity}]}` (cargo hold) |
| `/api/ships/{id}/path/{node}` | `{"path":[...]}` |
| `/api/ships/{id}/detected-ships`, `/api/ships/visible` | navi rilevate (polling UI) |
| `/api/planets/{id}` | `ball_color` (gray/yellow/white/...), `owner_id`, `owner{}`, `is_free`, `is_capital`, `is_sanctuary`, `ball_capacity`, `production_rate`, `node{name}` |
| `/api/planets/{id}/inventory` | palle disponibili sul pianeta (`quantity`, `item_id`) |
| `/api/galaxy/graph` | `nodes[{id,name,x,y,p,c}]`, `edges[[a,b]]` |
| `/api/galaxy/ownership` | `owners:[[node_id, owner_id]]` (id negativi = santuari) |
| `/api/galaxy/sanctuaries`, `/version`, `/appearance` | metadati mappa |
| `/api/waypoints`, `/api/players/<player_id>/notifications` | waypoint, notifiche (arrivo, report conquista) |

### POST
| Endpoint | Payload | Risposta |
|---|---|---|
| `/api/ships/{id}/move` | `{"destination_node_id": N}` | `{path, hops, eta_seconds, total_eta_seconds, arrival_epoch_seconds, final_arrival_epoch_seconds}` |
| `/api/planets/{pid}/conquer` | `{"ship_id": <ship_id>}` | `{success, new_owner_id, rounds, ship_damage_taken, message}` |
| `/api/ships/{id}/repair` | nessun body (`null`) | `{hp, hull, cost}` (cura hull) |
| `/api/planets/{pid}/load-item` | `{"ship_id": <ship_id>, "item_id": 12, "quantity": Q}` | `{quantity_moved, planet_qty_after, ship_qty_after}` (= planet → deposit → gray ball → max → confirm load) |
| `/api/players/<player_id>/notifications/mark-read` | – | `{marked_read}` |

## 3. Dipendenze dinamiche
- `destination_node_id` (move) / `{pid}` (conquer, load-item) = node id da `galaxy/graph` + `planets/{id}.ball_color` + `ownership`.
- `ship_id` da `ships/?owner_id`.
- `quantity` di load-item = `min(planets/{pid}/inventory.quantity, hold − ship gray qty)` (max).
- Conquer valido solo dopo arrivo: `current_node_id == destination` e `arrival_epoch_seconds == 0` (tempo di viaggio = `final_arrival_epoch_seconds`).
- Pianeti target = `ball_color ∈ {yellow, white}`; pianeti sorgente palle = tuoi (`owner_id == player_id`) con `ball_color == gray` e inventory > 0.

## 4. Anti-cheat / firme
Nessun `hash`/`signature`/`checksum`/nonce nei payload; nessun header custom oltre al Bearer. Ispezionati i JS (`ballgame-svelte.js`, `stage/*.js`): solo logica UI (la lista colori `gray, red, yellow, ... white, black` è definita lì). Non serve reimplementare algoritmi.

## 5. Limiti noti
- Il messaggio d'errore esatto per cooldown/risorse insufficienti non è stato catturato (nessun 4xx); il bot gestisce 4xx generici leggendo `detail`/`message` e riprova.
- "Cooldown" probabile: `jump_cooldown_until`/viaggio; il bot attende `final_arrival_epoch_seconds` e ritenta conquer.
