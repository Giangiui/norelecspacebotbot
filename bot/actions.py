"""Azioni di gioco mappate da API_FLOW.md."""
import logging
import os
import random
import time

from .client import ApiError, Client
from .names import (
    CAMPANIA_COMUNI,
    KIO_INSULTS,
    SHIP_NAMES,
    compute_rename_plan,
    format_insult_name,
    insult_roman_level,
    next_insult_name,
    strip_waypoint_symbol,
)

WP_SYM = os.getenv("WAYPOINT_SYMBOL", "★").strip() or "★"

log = logging.getLogger("bot.actions")
GRAY_TYPE = "balls_gray"


class Game:
    def __init__(self, client: Client, ship_id=None):
        self.c = client
        self.me = client.get("/api/auth/me")
        self.player_id = self.me["id"]
        ships = client.get("/api/ships/", params={"owner_id": self.player_id})["ships"]
        self.ship_id = ship_id or ships[0]["id"]
        self._graph = None
        self._planets = {}
        self._sanctuaries = None
        self._constants = None
        self._galaxy_version = None
        self._adj_cache = None
        self._dijkstra_cache = {}
        self.owned_count = 0
        self.known_targets = set()
        self.known_kio_planets = set()
        self.known_my_planets = set()
        self.kio_ignored_target = {}
        self.known_kio_ship_ids = {33}
        self.kio_ball_tracker = {}
        self.stamina_wait_hook = None
        self.djjeck_purge = False
        self.djjeck_cleanup = False
        self.allied_owners = set()
        self.skip = set()
        self.skip_until = {}
        self.skip_whites_until = 0
        self.waypoint_limit_reached = False
        self.jump_cooldown_secs = 300  # rilevato dal server: 300s (5 min) dopo POST /jump
        self.enable_ship_rename = False
        self._synced_wp_sig = None

    # ---------- letture ----------
    def _players_list(self):
        """Lista giocatori dal server (/api/players/)."""
        try:
            return self.c.get("/api/players/", params={"limit": 1000}).get("players", [])
        except ApiError:
            return []

    def _excluded_owners_for(self, actor_id, players=None):
        """Restituisce gli owner_id non attaccabili da `actor_id` (protezione novizi o stessa fazione)."""
        pls = self._players_list() if players is None else players
        actor_fac = next((p.get("faction_id") for p in pls if p.get("id") == actor_id), None)
        out = set()
        for p in pls:
            pid = p.get("id")
            if pid is None or pid == actor_id:
                continue
            if p.get("novice_protected") or (actor_fac is not None and p.get("faction_id") == actor_fac):
                out.add(pid)
        return out

    def unattackable_owners(self):
        """Restituisce gli owner_id non attaccabili (protezione novizi o stessa fazione)."""
        return self._excluded_owners_for(self.player_id)

    def kio_unattackable_owners(self):
        """Restituisce gli owner_id esclusi dai bersagli di Kio (novizi o alleati REGNP)."""
        return self._excluded_owners_for(-3)

    def ship(self):
        """Stato nave (hull, hp, posizione, arrivi, repair_cost...)."""
        return self.c.get(f"/api/ships/{self.ship_id}")

    def ship_gray(self):
        items = self.c.get(f"/api/ships/{self.ship_id}/inventory")["items"]
        return sum(i["quantity"] for i in items if i["type"] == GRAY_TYPE)

    def ship_used_hold(self):
        """Spazio totale occupato in stiva (tutti gli oggetti, non solo grey ball)."""
        items = self.c.get(f"/api/ships/{self.ship_id}/inventory")["items"]
        return sum(i["quantity"] for i in items)

    def graph(self):
        if not self._graph:
            g = self.c.get("/api/galaxy/graph")
            self._graph = {n["id"]: n for n in g["nodes"]}
            self._edges = g["edges"]
        return self._graph

    def edges(self):
        self.graph()
        return self._edges

    def constants(self):
        if not self._constants:
            self._constants = self.c.get("/api/config/game-constants")
        return self._constants

    def estimated_claim_cost(self, offset=0):
        """Formula esatta del gioco: round(CLAIM_BALL_COST * CLAIM_COST_GROWTH**max(0, n-1))."""
        k = self.constants()
        base = k.get("CLAIM_BALL_COST", 3600)
        growth = k.get("CLAIM_COST_GROWTH", 1.1)
        return int(round(base * (growth ** max(0, self.owned_count + offset - 1))))

    def my_planets(self):
        """I miei pianeti (lista 'My planets'): ball_color, name, is_capital..."""
        lst = self.c.get('/api/planets/', params={'owner_id': self.player_id, 'limit': 1000})['planets']
        self.owned_count = len(lst)
        return {p['node_id']: p for p in lst}

    def ownership(self):
        return {n: o for n, o in self.c.get("/api/galaxy/ownership")["owners"]}

    def sanctuaries(self):
        if self._sanctuaries is None:
            self._sanctuaries = set(self.c.get("/api/galaxy/sanctuaries").get("sanctuaries", []))
        return self._sanctuaries

    def detected_ships(self, node_id=None):
        """Navi nemiche rilevate (opzionalmente filtrate sul nodo corrente)."""
        items = self.c.get(f"/api/ships/{self.ship_id}/detected-ships").get("ships", [])
        ships = [x["ship"] for x in items if "ship" in x]
        return [
            s for s in ships
            if s.get("owner_id") != self.player_id
            and (node_id is None or s.get("current_node_id") == node_id)
        ]

    def visible_ships(self):
        """Tutte le navi visibili sulla mappa (esclusa la propria)."""
        ships = self.c.get("/api/ships/visible").get("ships", [])
        return [s for s in ships if s.get("id") != self.ship_id and s.get("owner_id") != self.player_id]

    def load_map_planets(self):
        """Precarica tutti i pianeti della mappa in una sola chiamata (/api/planets/map)."""
        for p in self.c.get("/api/planets/map").get("planets", []):
            self._planets[p["node_id"]] = p

    def planet(self, pid, refresh=False):
        if not self._planets:
            self.load_map_planets()
        if refresh or pid not in self._planets:
            self._planets[pid] = self.c.get(f"/api/planets/{pid}")
        return self._planets[pid]

    def planet_inventory_gray(self, pid):
        items = self.c.get(f"/api/planets/{pid}/inventory")["items"]
        return sum(i["quantity"] for i in items if i["type"] == GRAY_TYPE)

    # ---------- azioni ----------
    def waypoints(self):
        """Lista dei waypoint salvati (GET /api/waypoints)."""
        return self.c.get("/api/waypoints")

    def save_waypoint(self):
        """Salva il nodo corrente della nave come waypoint."""
        r = self.c.post(f"/api/ships/{self.ship_id}/save-waypoint", {})
        log.info("Waypoint salvato: nodo %s (%s)", r.get("node_id"), r.get("node_name", ""))
        return r

    def delete_waypoint(self, wp_id):
        return self.c.request("DELETE", f"/api/waypoints/{wp_id}")

    def jump(self, node_id):
        """Teletrasporto istantaneo su un waypoint salvato."""
        r = self.c.post(f"/api/ships/{self.ship_id}/jump", {"node_id": node_id})
        cd = max(0, int((r.get("jump_cooldown_until") or 0) - time.time()))
        if cd > 0:
            self.jump_cooldown_secs = cd
        log.info("JUMP istantaneo -> nodo %s (energia=%s, cooldown=%ss / %.1f min)",
                 node_id, r.get("energy_cost"), cd, cd / 60)
        return r

    def move(self, node_id):
        """Muove la nave. Ritorna il dict con ETA."""
        return self.c.post(f"/api/ships/{self.ship_id}/move", {"destination_node_id": node_id})

    def kio_recent_conquests(self, max_age_secs=900):
        """Estrae dalle notifiche recenti i node_id dei pianeti appena conquistati da Kio."""
        import re
        now = time.time()
        g = self.graph()
        by_name = {n.get("name", "").strip(): nid for nid, n in g.items() if n.get("name")}
        found = []
        try:
            notifs = self.c.get(f"/api/players/{self.player_id}/notifications").get("notifications", [])
        except ApiError:
            return found
        for n in notifs[:20]:
            if now - n.get("created_at", 0) > max_age_secs:
                continue
            txt = n.get("text", "")
            if "conquered by kio" in txt.lower():
                m = re.search(r'"([^"]+)"', txt)
                if m and m.group(1) in by_name:
                    found.append(by_name[m.group(1)])
        return found

    def kio_ships(self):
        """Traccia tutte le navi di Kio globalmente via /api/ships/{id} (anche fuori raggio radar)."""
        for sh in self.visible_ships():
            if sh.get("owner_id") == -3 or "mfnb" in (sh.get("name") or "").lower():
                if sh.get("id"):
                    self.known_kio_ship_ids.add(sh["id"])
        out = []
        for sid in list(self.known_kio_ship_ids):
            try:
                sh = self.c.get(f"/api/ships/{sid}")
                if sh.get("owner_id") == -3 or "mfnb" in (sh.get("name") or "").lower():
                    out.append(sh)
            except ApiError:
                pass
        return out

    def is_kio_active_threat(self, sh, allow_wounded=False):
        """True se la nave di Kio è attiva (non relitto <=1 HP; se `allow_wounded=False` esclude ritirate sotto metà vita)."""
        hp = sh.get("hp")
        hull = sh.get("hull")
        if hp is not None and hp <= 1:
            return False
        if not allow_wounded and hp is not None and hull and hp < hull / 2:
            return False
        return True

    def wait_arrival(self, watch_kio=False, track_ship_id=None, track_node=None, track_wounded=False):
        """Attende la fine del viaggio; durante un'intercettazione interrompe se Kio cambia rotta o va KO."""
        del watch_kio  # mantenuto solo per compatibilità firma
        last_end = 0
        logged_dest = None
        kio_landed_at = None
        while True:
            s = self.ship()
            end = max(s.get("final_arrival_epoch_seconds") or 0, s.get("arrival_epoch_seconds") or 0)
            if last_end and end > last_end + 15:
                try:
                    notifs = self.c.get(f"/api/players/{self.player_id}/notifications").get("notifications", [])
                    for n in notifs[:5]:
                        if "delay" in n.get("text", "").lower() or "fault" in n.get("text", "").lower():
                            log.warning("Ritardo viaggio (+%.0fs): %s", end - last_end, n["text"])
                            break
                except ApiError:
                    pass
            if end > last_end:
                last_end = end
            if end <= time.time() + 0.15 or s["current_node_id"] == s["destination_node_id"]:
                return s
            if track_ship_id is not None:
                try:
                    sh = self.c.get(f"/api/ships/{track_ship_id}")
                except ApiError:
                    sh = next((x for x in self.visible_ships() if x.get("id") == track_ship_id), None)
                if sh:
                    if not self.is_kio_active_threat(sh, allow_wounded=track_wounded):
                        log.info("Nave Kio #%s ora fuori combattimento (hp=%s/%s): torno alle conquiste!",
                                 track_ship_id, sh.get("hp"), sh.get("hull"))
                        return s
                    new_n = sh.get("next_hop_node_id") or sh.get("current_node_id")
                    if new_n and new_n != track_node:
                        log.warning("Nave Kio #%s ha cambiato rotta (%s -> %s): reindirizzo subito!",
                                    track_ship_id, track_node, new_n)
                        return s
                    if sh.get("next_hop_node_id") is None and sh.get("current_node_id") == track_node:
                        if kio_landed_at is None:
                            kio_landed_at = time.time()
                        elif time.time() - kio_landed_at >= 75:
                            log.info("Nave Kio #%s ferma su %s oltre 75s (in attesa/casa): torno al giro!",
                                     track_ship_id, track_node)
                            return s
                    else:
                        kio_landed_at = None
            wait = max(0.2, end - time.time() + 0.2)
            dest = s["destination_node_id"]
            if logged_dest != dest:
                log.info("In viaggio verso %s (~%.0fs)", dest, wait)
                logged_dest = dest
            step_max = 15 if track_ship_id is not None else 120
            time.sleep(min(wait, step_max))

    def rename_ship(self, name=None):
        """Rinomina nave disabilitata."""
        if not self.enable_ship_rename:
            return None
        try:
            cur_name = (self.ship().get("name") or "").strip()
            pool = [n[:32] for n in SHIP_NAMES if n[:32] != cur_name] or SHIP_NAMES
            new_name = (name or random.choice(pool))[:32]
            self.c.put(f"/api/ships/{self.ship_id}", {"name": new_name})
            log.info("Nave rinominata in %r", new_name)
            return new_name
        except ApiError as e:
            log.warning("Rinomina nave fallita: %s", e.message)
            return None

    def attack_ship(self, target_ship_id, stance="aggressive"):
        """Attacca una navicella nemica sul nodo."""
        r = self.c.post(
            f"/api/ships/{self.ship_id}/attack-ship",
            {"target_ship_id": target_ship_id, "stance": stance},
        )
        log.info(
            "Attacco nave %s -> %s (round=%s, dmg_fatto=%s, dmg_subito=%s)",
            target_ship_id,
            "VITTORIA" if r.get("attacker_wins") else "SCONFITTA",
            r.get("fight_rounds"),
            r.get("dmg_to_target"),
            r.get("dmg_to_attacker"),
        )
        return r

    def attack_wait_secs(self, ship=None):
        """Secondi mancanti per avere almeno 1 carica stamina e la frazione di batteria richiesta."""
        s = ship or self.ship()
        try:
            k = self.constants()
        except ApiError:
            k = {}
        max_charges = max(1, int(k.get("ATTACK_CHARGES_MAX", 3)))
        charge_secs = max(1, int(k.get("ATTACK_CHARGE_SECS", 1200)))
        energy_frac = float(k.get("ATTACK_ENERGY_BATTERY_FRACTION", 0.5))
        threshold = (max_charges - 1) * charge_secs
        stamina_wait = max(0.0, ((s.get("attack_recharged_at") or 0) - threshold) - time.time())
        cap = s.get("battery_capacity") or 1200
        e = s.get("energy") or 0
        need_energy = cap * energy_frac
        energy_wait = 0.0
        if e < need_energy:
            net = max(1, (s.get("generator_production") or 60) - (s.get("energy_consumption_idle") or 30))
            energy_wait = max(5.0, ((need_energy - e) / net) * 15.0)
        return max(stamina_wait, energy_wait)

    def wait_attack_ready(self):
        """Attende finché la nave non ha almeno 1 carica stamina e energia sufficiente; False se interrotta da hook."""
        logged = False
        while True:
            w = self.attack_wait_secs()
            if w <= 0:
                return True
            if self.stamina_wait_hook and w > 10 and self.stamina_wait_hook():
                return False
            if not logged:
                log.info("Attendo ricarica stamina/batteria per attacco (~%.0fs)...", w)
                logged = True
            time.sleep(min(w + 0.5, 20.0 if self.stamina_wait_hook else 60.0))

    def clear_kio_mfnb(self, pid, max_rounds=8):
        """Solo per pianeti Kio: abbatte eventuali navi 'MFNB' (con hp > 1) gratuitamente senza attendere stamina."""
        for _ in range(max_rounds):
            detected = self.detected_ships(pid)
            mfnbs = [
                sh for sh in detected
                if ("mfnb" in (sh.get("name") or "").lower() or sh.get("owner_id") == -3)
                and (sh.get("hp") or 0) > 1
            ]
            if not mfnbs:
                return True
            s_now = self.ship()
            if s_now["hp"] < s_now["hull"]:
                if not self.repair():
                    log.error("Palle insufficienti per curarsi prima dell'attacco su %s: salto", pid)
                    self.skip_until[pid] = time.time() + 1800
                    return False
            target = mfnbs[0]
            log.info("Kio %s: trovata %r (id=%s, hp=%s), attacco gratis!",
                     pid, target.get("name"), target["id"], target.get("hp"))
            try:
                res = self.attack_ship(target["id"])
            except ApiError as ae:
                if "damaged" in ae.message.lower():
                    log.info("Nave danneggiata (%s): riparo e riattacco!", ae.message)
                    if not self.repair():
                        self.skip_until[pid] = time.time() + 1800
                        return False
                    continue
                log.warning("Impossibile attaccare %s su %s (%s): salto per 30 min",
                            target.get("name"), pid, ae.message)
                self.skip_until[pid] = time.time() + 1800
                return False
            if not res.get("attacker_wins") or res.get("dmg_to_attacker", 0) > 0:
                if not self.repair():
                    log.error("Palle insufficienti per curarsi dopo MFNB su %s: salto per 30 min", pid)
                    self.skip_until[pid] = time.time() + 1800
                    return False
            if res.get("attacker_wins"):
                log.info("MFNB %s sconfitta su %s (relitto 1 HP), procedo!", target.get("name"), pid)
                return True
        return not any(
            ("mfnb" in (sh.get("name") or "").lower() or sh.get("owner_id") == -3)
            and (sh.get("hp") or 0) > 1
            for sh in self.detected_ships(pid)
        )

    def _fight_blocking_ship(self, target, pid):
        """Gestisce una nave difensiva su `pid` (attacco nave ora gratuito); ritorna False se va saltato."""
        t_owner = ((target.get("owner") or {}).get("username") or "").lower()
        if target.get("owner_id") == 2 or t_owner == "djjeck":
            log.warning("Nave %s su %s appartiene a djjeck: evito l'attacco e salto", target["id"], pid)
            self.skip_until[pid] = time.time() + 1800
            return False
        s_now = self.ship()
        if s_now["hp"] < s_now["hull"]:
            if not self.repair():
                log.error("Impossibile riparare prima di attaccare %s su %s: salto per 30 min", target["id"], pid)
                self.skip_until[pid] = time.time() + 1800
                return False
        try:
            res = self.attack_ship(target["id"])
        except ApiError as ae:
            log.warning("Nave %s su %s non attaccabile (%s): salto il pianeta per 30 min",
                        target["id"], pid, ae.message)
            self.skip_until[pid] = time.time() + 1800
            return False
        if not res.get("attacker_wins") or res.get("dmg_to_attacker", 0) > 0:
            if not self.repair():
                log.error("Impossibile riparare dopo combattimento su %s: salto per 30 min", pid)
                self.skip_until[pid] = time.time() + 1800
                return False
        return True

    def conquer(self, pid, retries=12):
        """Conquista un pianeta; abbatte gratis eventuali navi difensive prima di attendere stamina."""
        undetected = 0
        p_owner = self.planet(pid).get("owner_id")
        for i in range(retries):
            # Se una nave del proprietario (o djjeck) è già visibile in orbita, gestiscila subito senza aspettare stamina
            pre_def = [
                sh for sh in self.detected_ships(pid)
                if (sh.get("hp") or 0) > 1 and sh.get("owner_id") in (p_owner, 2)
            ]
            if pre_def:
                if not self._fight_blocking_ship(pre_def[0], pid):
                    return None
                continue
            if not self.wait_attack_ready():
                log.info("Attesa stamina su %s interrotta per priorità esterna", pid)
                return None
            try:
                r = self.c.post(f"/api/planets/{pid}/conquer", {"ship_id": self.ship_id})
                log.info("Conquista %s: %s (danni %s, round %s)", pid, r.get("message"),
                         r.get("ship_damage_taken"), r.get("rounds"))
                return r
            except ApiError as e:
                msg = e.message.lower()
                if "defender ship" in msg or "blocks conquest" in msg:
                    log.info("Pianeta %s difeso (%s): cerco navicella...", pid, e.message)
                    enemies = [sh for sh in self.detected_ships(pid) if (sh.get("hp") or 0) > 1]
                    if not enemies:
                        undetected += 1
                        if undetected >= 2:
                            log.warning("Navicella su %s non rilevabile: salto il pianeta per 30 min", pid)
                            self.skip_until[pid] = time.time() + 1800
                            return None
                        log.warning("Nessuna navicella rilevata su %s, riprovo tra 5s", pid)
                        time.sleep(5)
                        continue
                    undetected = 0
                    if not self._fight_blocking_ship(enemies[0], pid):
                        return None
                    continue
                if any(w in msg for w in ("cooldown", "wait", "ready", "stamina", "charge", "energy", "battery")):
                    w = self.attack_wait_secs()
                    log.info("Attacco/conquista in ricarica (%s): attendo %.0fs", e.message, max(20.0, w))
                    if w > 0:
                        if not self.wait_attack_ready():
                            log.info("Attesa stamina su %s interrotta per priorità esterna", pid)
                            return None
                    else:
                        time.sleep(20)
                    continue
                if "damaged" in msg:
                    log.info("Nave danneggiata (%s): riparo e riprovo conquista!", e.message)
                    if not self.repair():
                        self.skip_until[pid] = time.time() + 1800
                        return None
                    continue
                if "faction" in msg or "ally" in msg or "cannot be conquered" in msg:
                    oid = self.planet(pid).get("owner_id")
                    if oid:
                        self.allied_owners.add(oid)
                        log.warning("Giocatore owner_id=%s nella tua fazione (%s): escludo tutti i suoi pianeti!",
                                    oid, e.message)
                    self.skip_until[pid] = time.time() + 3600
                    return None
                log.error("Conquista fallita su %s: %s", pid, e)
                self.skip_until[pid] = time.time() + 1800
                return None
        log.warning("Troppi tentativi su %s: salto il pianeta per 30 min", pid)
        self.skip_until[pid] = time.time() + 1800
        return None

    def repair(self):
        """Cura l'hull (se serve). Ritorna True se riparato o già al massimo, False se fallisce."""
        try:
            r = self.c.post(f"/api/ships/{self.ship_id}/repair")
            log.info("Repair: hull=%s costo=%s", r.get("hull"), r.get("cost"))
            return True
        except ApiError as e:
            if "full" in e.message.lower():
                log.info("Hull già al massimo")
                return True
            log.error("Repair fallito: %s", e)
            return False

    def discard_non_gray_balls(self):
        """Distrugge eventuali palle non grigie in stiva (es. loot) per liberare spazio."""
        items = self.c.get(f"/api/ships/{self.ship_id}/inventory")["items"]
        removed = 0
        for it in items:
            t = it.get("type") or ""
            qty = it.get("quantity") or 0
            if t.startswith("balls_") and t != GRAY_TYPE and qty > 0:
                self.c.post(f"/api/ships/{self.ship_id}/destroy-item",
                            {"instance_id": it["id"], "quantity": qty})
                log.info("Distrutte %s %s dalla stiva", qty, it.get("name", t))
                removed += qty
        return removed

    def ensure_loot_space(self, min_free=4000, min_gray_keep=60000):
        """Libera almeno `min_free` slot stiva per loot (prima palle non grigie, poi eventuale surplus grigio)."""
        hold = self.ship().get("hold") or 0
        try:
            items = self.c.get(f"/api/ships/{self.ship_id}/inventory")["items"]
        except ApiError:
            return hold
        used = sum(i.get("quantity", 0) for i in items)
        free = max(0, hold - used)
        if free >= min_free:
            return free
        removed = self.discard_non_gray_balls()
        free += removed
        if free >= min_free:
            return free
        gray_it = next((i for i in items if i.get("type") == GRAY_TYPE and (i.get("quantity") or 0) > min_gray_keep), None)
        if gray_it and gray_it.get("id") is not None:
            drop_qty = min(gray_it["quantity"] - min_gray_keep, min_free - free)
            if drop_qty > 0:
                try:
                    self.c.post(f"/api/ships/{self.ship_id}/destroy-item",
                                {"instance_id": gray_it["id"], "quantity": drop_qty})
                    log.info("Libero %s spazio stiva (%s -> %s) per svuotare Kio", drop_qty, free, free + drop_qty)
                    free += drop_qty
                except ApiError:
                    pass
        return free

    def load_gray(self, pid):
        """Carica al massimo le grey ball dal pianeta (proprio) alla nave."""
        self.discard_non_gray_balls()
        s = self.ship()
        used = self.ship_used_hold()
        avail = self.planet_inventory_gray(pid)
        qty = min(avail, max(0, s["hold"] - used))
        if qty <= 0:
            return 0
        items = self.c.get(f"/api/planets/{pid}/inventory")["items"]
        item_id = next(i["item_id"] for i in items if i["type"] == GRAY_TYPE)
        r = self.c.post(f"/api/planets/{pid}/load-item",
                        {"ship_id": self.ship_id, "item_id": item_id, "quantity": qty})
        log.info("Caricate %s grey ball da %s (nave: %s)", r["quantity_moved"], pid, r["ship_qty_after"])
        return r["quantity_moved"]

    # ---------- claim / rinomina / terraform ----------
    def used_names(self):
        """(basi_usate, nomi_completi_usati) da 'My planets', cache e grafo galassia."""
        bases, fulls = set(), set()
        try:
            for p in self.c.get('/api/planets/', params={'owner_id': self.player_id, 'limit': 1000})['planets']:
                raw = (p.get('name') or '').strip().upper()
                if raw:
                    bases.add(norm_name(raw))
                    fulls.add(raw)
        except ApiError as e:
            log.warning('Lista pianeti non disponibile: %s', e)
        try:
            for n in self.graph().values():
                raw = (n.get('name') or '').strip().upper()
                if raw:
                    fulls.add(raw)
        except ApiError:
            pass
        for p in self._planets.values():
            raw = (p.get('name') or '').strip().upper()
            if raw:
                bases.add(norm_name(raw))
                fulls.add(raw)
        return bases, fulls

    def pick_name(self, pid=None):
        """Sceglie un insulto per [REDACTED]#189, numerando in romano (II, III, ...) se esauriti (★ se waypoint)."""
        _, fulls = self.used_names()
        wp_nodes = set()
        if pid is not None:
            try:
                wp_nodes = {w["node_id"] for w in self.waypoints()}
            except ApiError:
                pass
        return next_insult_name(
            fulls,
            is_wp=(pid is not None and pid in wp_nodes),
            wp_sym=WP_SYM,
        )

    def claim(self, pid, name=None):
        """Rivendica un pianeta LIBERO dandogli un nome insulto."""
        name = name or self.pick_name(pid=pid)
        r = self.c.post(f'/api/planets/{pid}/claim', {'ship_id': self.ship_id, 'name': name})
        log.info('Claim %s come %s', pid, name)
        self._planets.pop(pid, None)
        if self._graph and pid in self._graph:
            self._graph[pid]["name"] = name
        return r

    def rename(self, pid, name=None):
        """Rinomina un pianeta già posseduto (PUT /api/planets/{id}), senza mai toccare la capitale."""
        p = self.planet(pid)
        if p and p.get("is_capital"):
            log.info("Pianeta %s (%s) è la capitale: salto rinomina", pid, p.get("name", ""))
            return p
        name = name or self.pick_name(pid=pid)
        r = self.c.put(f'/api/planets/{pid}', {'name': name})
        log.info('Rinomina %s in %s', pid, name)
        self._planets.pop(pid, None)
        if self._graph and pid in self._graph:
            self._graph[pid]["name"] = name
        return r

    def sync_waypoint_star(self, pid, is_wp):
        """Aggiorna il prefisso ★ (e il formato insulto se serve) su un pianeta proprio, esclusa la capitale."""
        try:
            p = self.planet(pid, refresh=True)
        except ApiError:
            return None
        if not p or p.get("owner_id") != self.player_id or p.get("is_capital"):
            return None
        old = (p.get("name") or "").strip()
        clean = strip_waypoint_symbol(old, WP_SYM)
        lvl = insult_roman_level(clean)
        if lvl in (1, 2):
            target = format_insult_name(clean, wp_sym=WP_SYM if is_wp else "")
        else:
            _, fulls = self.used_names()
            target = next_insult_name(fulls, is_wp=is_wp, wp_sym=WP_SYM)
        if target == old:
            return p
        try:
            return self.rename(pid, target)
        except ApiError as e:
            log.warning("Sync ★ su %s fallita: %s", pid, e.message)
            return None

    def sync_planet_names(self, rebalance=True, force_all=False):
        """Allinea i pianeti propri (esclusa la capitale) con il rinominatore a insulti [REDACTED]#189."""
        mine = self.my_planets()
        wp_nodes = {w["node_id"] for w in self.waypoints()}
        graph_names = [(n.get("name") or "").strip() for n in self.graph().values() if n.get("name")]
        todo, plan = compute_rename_plan(
            mine,
            wp_nodes,
            graph_names=graph_names,
            wp_sym=WP_SYM,
            rebalance=rebalance,
            force_all=force_all,
        )
        updated = 0
        if todo:
            log.info("Sync nomi pianeti (%d da aggiornare, waypoint=%d)", len(todo), len(wp_nodes))
        for p in todo:
            pid = p["node_id"]
            old = (p.get("name") or "").strip()
            new_name = plan[pid]
            if new_name == old:
                continue
            try:
                self.rename(pid, new_name)
                updated += 1
            except ApiError as e:
                log.warning("Rinomina sync %s (%r -> %r) fallita: %s", pid, old, new_name, e.message)
        self._synced_wp_sig = tuple(sorted(wp_nodes))
        return updated

    def terraform_step(self, pid, attribute, increase, steps=1):
        return self.c.post(f'/api/planets/{pid}/terraform',
                           {'ship_id': self.ship_id, 'attribute': attribute,
                            'increase': increase, 'steps': steps})

    def buy_bio(self, pid, bio_type):
        return self.c.post(f'/api/planets/{pid}/buy-bio', {'ship_id': self.ship_id, 'bio_type': bio_type})

    def buy_missing_bio(self, pid):
        p = self.planet(pid, refresh=True)
        lvl = p['level']
        for bio, field in BIO_FIELDS.items():
            missing = max(0, lvl - p[field])
            while missing > 0:
                try:
                    self.buy_bio(pid, bio)
                    missing -= 1
                except ApiError as e:
                    if 'energy' in e.message.lower():
                        log.info('Energia insufficiente per bio (%s): attendo 25s ricarica', e.message)
                        time.sleep(25)
                    else:
                        raise

    def terraform(self, pid, max_level=5, max_steps=120, with_bio=True):
        """Porta atmosfera e temperatura a 50 usando batch fino al prossimo livello e (se richiesto) compra le bio."""
        p = self.planet(pid, refresh=True)
        atm, tmp, lvl = p['atmosphere'], p['temperature'], p['level']
        for _ in range(max_steps):
            if lvl >= max_level and abs(atm - 50) <= 1 and abs(tmp - 50) <= 1:
                if with_bio:
                    self.buy_missing_bio(pid)
                log.info('Pianeta %s terraformed', pid)
                return True
            rem_a, rem_t = abs(atm - 50), abs(tmp - 50)
            attr, val = ('atmosphere', atm) if rem_a >= rem_t else ('temperature', tmp)
            if val == 50:
                attr, val = ('temperature', tmp) if attr == 'atmosphere' else ('atmosphere', atm)
            # Calcola quanti step mancano al prossimo cambio livello per comprare le bio in tempo
            to_next_lvl = max(1, (rem_a + rem_t) - 20 * max(0, 4 - lvl))
            batch = min(10, abs(val - 50), to_next_lvl)
            try:
                r = self.terraform_step(pid, attr, increase=val < 50, steps=batch)
            except ApiError as e:
                msg = e.message.lower()
                if any(w in msg for w in ('capital', 'defender', 'protect', 'faction', 'sanctuary', 'novice')):
                    log.warning('Terraform %s non consentito: %s', pid, e.message)
                    return False
                log.warning('Terraform: %s — pausa 60s', e.message)
                time.sleep(60)
                p = self.planet(pid, refresh=True)
                atm, tmp, lvl = p['atmosphere'], p['temperature'], p['level']
                continue
            if r:
                if attr == 'atmosphere':
                    atm = r.get('new_value', atm)
                    p['atmosphere'] = atm
                else:
                    tmp = r.get('new_value', tmp)
                    p['temperature'] = tmp
                old_l, new_l = r.get('old_level', lvl), r.get('new_level', lvl)
                lvl = new_l
                p['level'] = new_l
                self._planets[pid] = p
                if new_l > old_l:
                    log.info('Terraform %s: livello %s -> %s (atm=%s, temp=%s)', pid, old_l, new_l, atm, tmp)
                    if with_bio:
                        self.buy_missing_bio(pid)
        return False

    def downgrade_planet(self, pid, target_level=0, max_iters=16):
        """Porta un pianeta al livello target (default 0: minimo possibile) lungo l'asse più corto."""
        p = self.planet(pid, refresh=True)
        ship = self.ship()
        tf_bonus = max(1, int(ship.get("effective_terraform") or 6))
        step_cost = max(1, 6 - (tf_bonus - 1))
        lo = 8 + 10 * target_level
        hi = 90 - 10 * target_level
        for _ in range(max_iters):
            lvl = p.get("level") or 0
            if lvl <= target_level:
                self._planets[pid] = p
                return True
            atm = p.get("atmosphere", 50)
            tmp = p.get("temperature", 50)
            cands = []
            if atm > lo:
                cands.append((atm - lo, "atmosphere", False))
            if atm < hi:
                cands.append((hi - atm, "atmosphere", True))
            if tmp > lo:
                cands.append((tmp - lo, "temperature", False))
            if tmp < hi:
                cands.append((hi - tmp, "temperature", True))
            if not cands:
                self._planets[pid] = p
                return True
            steps_needed, attr, inc = min(cands, key=lambda x: x[0])
            s_now = self.ship()
            avail = max(0, (s_now.get("energy") or 0) // step_cost)
            if avail < 1:
                log.info("Energia insufficiente per downgrade %s: attendo 15s", pid)
                time.sleep(15)
                continue
            batch = max(1, min(steps_needed, avail, 50))
            try:
                r = self.terraform_step(pid, attr, increase=inc, steps=batch)
            except ApiError as e:
                if "energy" in e.message.lower():
                    log.info("Downgrade %s (%s): attendo 15s ricarica energia", pid, e.message)
                    time.sleep(15)
                    p = self.planet(pid, refresh=True)
                    continue
                log.warning("Downgrade %s fallito: %s", pid, e.message)
                return False
            if r:
                val = r.get("new_value")
                if val is not None:
                    p[attr] = val
                old_l, new_l = r.get("old_level", lvl), r.get("new_level", lvl)
                p["level"] = new_l
                self._planets[pid] = p
                if new_l <= target_level:
                    log.info("Downgrade %s: livello %s -> %s (%s=%s)", pid, old_l, new_l, attr, p.get(attr))
                    return True
        return (self.planet(pid, refresh=True).get("level") or 0) <= target_level

    def reload_galaxy(self):
        """La mappa si espande dopo le conquiste bianche: ricarica grafo/proprietà."""
        self._graph = None
        self._sanctuaries = None
        self._planets = {}
        self._adj_cache = None
        self._dijkstra_cache = {}

    def sync_galaxy_version(self):
        """Controlla se la versione della galassia è cambiata; se sì ricarica il grafo."""
        v = self.c.get("/api/galaxy/version").get("version")
        if self._galaxy_version and v != self._galaxy_version:
            log.info("Mappa aggiornata (%s -> %s): ricarico grafo", self._galaxy_version, v)
            self.reload_galaxy()
        self._galaxy_version = v

    def load_gray_if_any(self, pid):
        """Se il pianeta (ora mio) ha grey ball, caricale."""
        try:
            if self.planet_inventory_gray(pid) > 0:
                return self.load_gray(pid)
        except (ApiError, StopIteration) as e:
            log.info('Nessuna grey ball caricabile da %s (%s)', pid, e)
        return 0


def norm_name(n):
    import re
    s = re.sub(r'\[[^\]]*\]', '', (n or '').strip())
    s = re.sub(r'^[\W_]+', '', s.strip())
    return s.split('(')[0].strip().upper()


BIO_FIELDS = {'grass': 'grass', 'plant': 'plants', 'tree': 'trees',
              'herbivore': 'herbivores', 'carnivore': 'carnivores'}
