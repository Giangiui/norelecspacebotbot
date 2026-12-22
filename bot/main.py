"""Loop principale: conquista pianeti gialli/bianchi, ricarica grey ball, ripara hull.

Avvio:  python3 -m bot.main
"""
import argparse
import heapq
import json
import logging
import math
import os
import signal
import sys
import time
from pathlib import Path
from statistics import NormalDist

from dotenv import load_dotenv

from .actions import Game
from .auth import Auth
from .client import ApiError, Client

_WP_CACHE_FILE = Path(__file__).resolve().parent.parent / ".wp_cache.json"
_KIO_BALLS_CACHE_FILE = Path(__file__).resolve().parent.parent / ".kio_balls_cache.json"
KIO_LOOT_THRESHOLD_RATIO = float(os.getenv("KIO_LOOT_THRESHOLD_RATIO", "0.75"))
KIO_LOOT_MAX_HITS = int(os.getenv("KIO_LOOT_MAX_HITS", "3"))

load_dotenv()
TARGET_COLORS = {"yellow", "white"}
TERRAFORM_COLORS = set(os.getenv("TERRAFORM_COLORS", "white").split(","))  # white = pianeti liberi (mappa)
AMMO_MIN_RATIO = float(os.getenv("AMMO_MIN_RATIO", "0.5"))   # ricarica sotto il 50% dell'hold
HULL_MIN_RATIO = float(os.getenv("HULL_MIN_RATIO", "0.9"))   # cura sotto il 90% di hull
log = logging.getLogger("bot")
stop = False


def _sig(*_):
    global stop
    stop = True
    log.info("Arresto richiesto (Ctrl+C): termino dopo l'azione corrente")


DISTANCE_CDF_KNOTS = (
    (2.7, 0.00), (17.3, 0.05), (23.8, 0.10), (29.7, 0.15), (34.9, 0.20),
    (40.0, 0.25), (44.1, 0.30), (47.7, 0.35), (51.5, 0.40), (55.6, 0.45),
    (59.9, 0.50), (63.6, 0.55), (67.6, 0.60), (72.2, 0.65), (77.3, 0.70),
    (83.5, 0.75), (89.6, 0.80), (97.5, 0.85), (107.6, 0.90), (123.8, 0.95),
    (261.9, 1.00),
)
_BELL = NormalDist(35.0, 25.0 / 3.0)
_BELL_LO_CDF = _BELL.cdf(10.0)
_BELL_HI_CDF = _BELL.cdf(60.0)


def dist(g, a, b):
    """Peso esatto server-side dell'arco (galaxy_layout.edge_weight via DISTANCE_CDF_KNOTS)."""
    euclid = math.hypot(g[a]["x"] - g[b]["x"], g[a]["y"] - g[b]["y"])
    if euclid <= DISTANCE_CDF_KNOTS[0][0]:
        p = 0.0
    elif euclid >= DISTANCE_CDF_KNOTS[-1][0]:
        p = 1.0
    else:
        p = 1.0
        for (d0, p0), (d1, p1) in zip(DISTANCE_CDF_KNOTS, DISTANCE_CDF_KNOTS[1:]):
            if euclid <= d1:
                p = p0 + (p1 - p0) * (euclid - d0) / (d1 - d0)
                break
    mins = _BELL.inv_cdf(_BELL_LO_CDF + p * (_BELL_HI_CDF - _BELL_LO_CDF))
    return float(max(1, round(mins * 60.0 / 30.0)))


def _get_adj(game):
    """Costruisce una sola volta la lista di adiacenza pesata `adj[u] = [(v, peso), ...]`."""
    adj = getattr(game, "_adj_cache", None)
    if adj is None:
        g = game.graph()
        adj = {}
        for a, b in game.edges():
            w = dist(g, a, b)
            adj.setdefault(a, []).append((b, w))
            adj.setdefault(b, []).append((a, w))
        game._adj_cache = adj
    return adj


def path_costs(game, src):
    """Dijkstra cachato sul grafo di navigazione: costo = lunghezza lungo gli archi."""
    cache = getattr(game, "_dijkstra_cache", None)
    if cache is not None and src in cache:
        return cache[src]
    adj = _get_adj(game)
    heappush = heapq.heappush
    heappop = heapq.heappop
    best, heap = {src: (0.0, 0)}, [(0.0, 0, src)]
    while heap:
        d, h, n = heappop(heap)
        if best[n][0] < d:
            continue
        nh = h + 1
        for m, ew in adj.get(n, ()):
            nd = d + ew
            old = best.get(m)
            if old is None or nd < old[0] or (nd == old[0] and nh < old[1]):
                best[m] = (nd, nh)
                heappush(heap, (nd, nh, m))
    if cache is not None:
        cache[src] = best
    return best


MAX_CUSTOM_WAYPOINTS = int(os.getenv("MAX_WAYPOINTS", "16"))


def _load_wp_disk_cache(key_list):
    try:
        if _WP_CACHE_FILE.exists():
            data = json.loads(_WP_CACHE_FILE.read_text())
            if data.get("key") == key_list and isinstance(data.get("selected"), list):
                return list(data["selected"])
    except Exception:
        pass
    return None


def _save_wp_disk_cache(key_list, selected):
    try:
        _WP_CACHE_FILE.write_text(json.dumps({"key": key_list, "selected": list(selected)}))
    except Exception:
        pass


def _load_kio_balls_cache():
    try:
        if _KIO_BALLS_CACHE_FILE.exists():
            data = json.loads(_KIO_BALLS_CACHE_FILE.read_text())
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_kio_balls_cache(tracker):
    try:
        _KIO_BALLS_CACHE_FILE.write_text(json.dumps(tracker))
    except Exception:
        pass


def _col_min(rows, n_p):
    if not rows:
        return [1e18] * n_p
    if len(rows) == 1:
        return list(rows[0])
    return list(map(min, *rows))


def compute_target_waypoints(game, max_custom=MAX_CUSTOM_WAYPOINTS, reoptimize=False, fixed_custom=()):
    """Calcola i waypoint ottimali (default + max_custom custom) con cache memoria/disco."""
    g = game.graph()
    edges = game.edges()
    wps = game.waypoints()
    default_ids = [w["node_id"] for w in wps if w.get("is_default")]
    fixed_cust = tuple(dict.fromkeys(w for w in (fixed_custom or ()) if w not in default_ids))
    saved_custom_ids = tuple(sorted(w["node_id"] for w in wps if not w.get("is_default")))
    base_key = (
        len(g), len(edges), tuple(default_ids), max_custom, reoptimize,
        () if reoptimize else saved_custom_ids, fixed_cust,
    )
    full_key = (base_key, saved_custom_ids if reoptimize else ())
    if getattr(game, "_wp_cache_key", None) == full_key and getattr(game, "_wp_cache_val", None):
        return list(game._wp_cache_val)

    if reoptimize:
        fixed = list(default_ids) + list(fixed_cust)
    else:
        custom_saved = [w["node_id"] for w in wps if not w.get("is_default") and w["node_id"] not in fixed_cust]
        fixed = list(dict.fromkeys(list(default_ids) + list(fixed_cust) + custom_saved))
    max_total = len(default_ids) + max_custom
    if len(fixed) >= max_total:
        return fixed[:max_total]

    disk_key = [len(g), len(edges), list(default_ids), max_custom, bool(reoptimize),
                [] if reoptimize else list(saved_custom_ids)]
    if fixed_cust:
        disk_key.append(list(fixed_cust))
    if getattr(game, "_wp_base_cache_key", None) == base_key and getattr(game, "_wp_base_cache_val", None):
        base_selected = list(game._wp_base_cache_val)
    elif hasattr(game, "c") and (cached := _load_wp_disk_cache(disk_key)) is not None:
        base_selected = cached
        game._wp_base_cache_key = base_key
        game._wp_base_cache_val = list(base_selected)
    else:
        planet_ids = [nid for nid, n in g.items() if n.get("p")]
        idx = {nid: i for i, nid in enumerate(planet_ids)}
        n_p = len(planet_ids)
        all_d = {u: path_costs(game, u) for u in planet_ids}
        mat = [[all_d[u].get(v, (1e18, 0))[0] for v in planet_ids] for u in planet_ids]

        sel_idx = [idx[w] for w in fixed if w in idx]
        n_fixed = len(sel_idx)
        sel_set = set(sel_idx)
        best_to_sel = _col_min([mat[s] for s in sel_idx], n_p)
        while len(sel_idx) < max_total and len(sel_idx) < n_p:
            nxt = max((j for j in range(n_p) if j not in sel_set), key=best_to_sel.__getitem__)
            sel_idx.append(nxt)
            sel_set.add(nxt)
            best_to_sel = list(map(min, best_to_sel, mat[nxt]))

        # Raffinamento locale veloce (max 2 passate) con lookup C-level
        for _ in range(2):
            changed = False
            for slot in range(n_fixed, len(sel_idx)):
                others = [sel_idx[k] for k in range(len(sel_idx)) if k != slot]
                base = _col_min([mat[s] for s in others], n_p)
                max_j = max(range(n_p), key=base.__getitem__)
                base_max = base[max_j]
                cur_w = sel_idx[slot]
                cur_row = mat[cur_w]
                if cur_row[max_j] >= base_max:
                    best_s = sum(map(min, base, cur_row)) + 0.3 * base_max
                else:
                    vals0 = list(map(min, base, cur_row))
                    best_s = sum(vals0) + 0.3 * max(vals0)
                best_w = cur_w
                for cand in range(n_p):
                    if cand in sel_set:
                        continue
                    row = mat[cand]
                    if row[max_j] >= base_max:
                        ts = sum(map(min, base, row)) + 0.3 * base_max
                    else:
                        vals = list(map(min, base, row))
                        ts = sum(vals) + 0.3 * max(vals)
                    if ts + 1e-6 < best_s:
                        best_s, best_w = ts, cand
                if best_w != cur_w:
                    sel_set.remove(cur_w)
                    sel_set.add(best_w)
                    sel_idx[slot] = best_w
                    changed = True
            if not changed:
                break

        base_selected = [planet_ids[i] for i in sel_idx]
        game._wp_base_cache_key = base_key
        game._wp_base_cache_val = list(base_selected)
        if hasattr(game, "c"):
            _save_wp_disk_cache(disk_key, base_selected)

    selected = list(base_selected)
    n_fixed_sel = len([w for w in fixed if w in g])
    if reoptimize:
        saved_custom = [w["node_id"] for w in wps if not w.get("is_default")]
        unused_saved = [sw for sw in saved_custom if sw not in selected and sw in g]
        for pos in range(n_fixed_sel, len(selected)):
            w = selected[pos]
            if w in saved_custom or not unused_saved:
                continue
            wd = path_costs(game, w)
            nearest_sw = min(unused_saved, key=lambda sw: wd.get(sw, (1e18, 0))[0])
            if wd.get(nearest_sw, (1e18, 0))[0] <= 75:
                selected[pos] = nearest_sw
                unused_saved.remove(nearest_sw)
    game._wp_cache_key = full_key
    game._wp_cache_val = list(selected)
    return selected


def maybe_save_waypoint(game, desired_wps, saved_wps, reoptimize=False, protected_wps=()):
    """Se la nave è su un waypoint pianificato non ancora salvato, lo salva (cancellando 1 obsoleto se pieno)."""
    protected = set(protected_wps or ())
    here = game.ship()["current_node_id"]
    if game.waypoint_limit_reached and not reoptimize and here not in protected:
        return
    if here in desired_wps and here not in saved_wps:
        try:
            wps = game.waypoints()
            server_saved = {w["node_id"] for w in wps}
            if here in server_saved:
                if here not in protected:
                    saved_wps.add(here)
                return
            custom_wps = [w for w in wps if not w.get("is_default")]
            if len(custom_wps) >= MAX_CUSTOM_WAYPOINTS:
                obsolete = [
                    w for w in custom_wps
                    if w["node_id"] not in set(desired_wps) and w["node_id"] not in protected
                ]
                if not obsolete and here in protected:
                    obsolete = [w for w in custom_wps if w["node_id"] not in protected]
                if not obsolete:
                    if here not in protected:
                        game.waypoint_limit_reached = True
                    return
                victim = min(
                    obsolete,
                    key=lambda w: min(
                        (path_costs(game, w["node_id"]).get(o, (1e18, 0))[0]
                         for o in server_saved if o != w["node_id"]),
                        default=1e18,
                    ),
                )
                game.delete_waypoint(victim["id"])
                saved_wps.discard(victim["node_id"])
                log.info("Sostituzione waypoint: rimosso obsoleto %s (%s)",
                         victim["node_id"], victim.get("node_name", ""))
                game.sync_waypoint_star(victim["node_id"], is_wp=False)
            game.save_waypoint()
            if here not in protected:
                saved_wps.add(here)
            if here not in protected:
                game.waypoint_limit_reached = False
            game.sync_waypoint_star(here, is_wp=True)
        except ApiError as e:
            msg = e.message.lower()
            if any(w in msg for w in ("limit", "max", "full", "already")):
                log.warning("Save waypoint %s: %s (limite raggiunto)", here, e.message)
                if "already" not in msg:
                    game.waypoint_limit_reached = True
            else:
                log.warning("Save waypoint %s fallito: %s", here, e.message)


def est_travel_secs(cost, ship, with_hop_risk=False):
    """Tempo esatto in secondi da peso server (weight * 7.5 / engine_speed) + penalità guasti per hop (8% * 600s mitigato)."""
    spd = max(1, ship.get("engine_speed") or 6)
    if isinstance(cost, tuple):
        w, hops = cost
    else:
        w, hops = cost, 0
    if w >= 1e17:
        return 1e18
    secs = w * (7.5 / spd)
    if with_hop_risk and hops > 0:
        # Ogni hop ha 8% rischio evento; guasto motore +600s mitigato da engine_speed (5%/livello, cap 85%)
        hop_risk = 0.08 * max(0.15, 1.0 - 0.05 * spd) * 600.0
        secs += hops * hop_risk
    return secs


def go(game, node, saved_wps=None, desired_wps=None, reoptimize=False, watch_kio=False,
       track_ship_id=None, track_node=None, protected_wps=(), track_wounded=False):
    s = game.ship()
    here = s["current_node_id"]
    if here != node and saved_wps and s.get("energy", 0) >= 200 and (s.get("hp") or 0) > 1:
        direct_pair = path_costs(game, here).get(node, (1e18, 0))
        direct_secs = est_travel_secs(direct_pair, s, with_hop_risk=True)
        wait_cd = max(0.0, (s.get("jump_cooldown_until") or 0) - time.time())
        best_wp, best_total_secs = None, direct_secs
        for wp in saved_wps:
            wp_secs = est_travel_secs(path_costs(game, wp).get(node, (1e18, 0)), s, with_hop_risk=True)
            cand_secs = wait_cd + wp_secs
            # Se il jump è pronto, richiede un risparmio minimo (45s) per non bruciare il cooldown su tratte brevi;
            # se è in cooldown, aspetta solo se risparmia almeno 25s netti rispetto a viaggiare subito.
            min_gain = 45.0 if wait_cd == 0 else 25.0
            if cand_secs + min_gain < best_total_secs:
                best_wp, best_total_secs = wp, cand_secs
        if best_wp is not None and best_wp != here:
            stop_node = s.get("next_hop_node_id")
            can_jump_now = True
            if stop_node is not None:
                rem_stop = max(0.0, (s.get("arrival_epoch_seconds") or 0) - time.time())
                if rem_stop + best_total_secs + 30 < direct_secs:
                    log.info("Nave in viaggio: devio per fermarmi su %s (~%.0fs) e poi usare jump -> %s",
                             stop_node, rem_stop, best_wp)
                    if s.get("destination_node_id") != stop_node:
                        game.move(stop_node)
                    s = game.wait_arrival(watch_kio=False)
                    here = s["current_node_id"]
                    wait_cd = max(0.0, (s.get("jump_cooldown_until") or 0) - time.time())
                else:
                    can_jump_now = False
            if can_jump_now and here != node and best_wp != here:
                if wait_cd > 0:
                    log.info("Attendo cooldown jump %.0fs per risparmiare ~%.0fs rispetto al viaggio diretto (%.0fs)",
                             wait_cd, direct_secs - best_total_secs, direct_secs)
                    time.sleep(wait_cd + 0.2)
                try:
                    log.info("Scorciatoia Waypoint: jump %s -> %s (tempo ~%.0fs vs diretto ~%.0fs)",
                             here, best_wp, best_total_secs, direct_secs)
                    game.jump(best_wp)
                    s = game.ship()
                    here = s["current_node_id"]
                    p_wp = game.planet(here)
                    if p_wp.get("owner_id") == game.player_id:
                        if s["hp"] < s["hull"]:
                            game.repair()
                        if p_wp.get("ball_color") == "gray" and game.ship_gray() < s["hold"]:
                            game.load_gray_if_any(here)
                except ApiError as e:
                    log.warning("Jump verso %s fallito (%s), proseguo via move", best_wp, e.message)
    if here != node or s.get("next_hop_node_id") is not None:
        if s.get("destination_node_id") != node:
            r = game.move(node)
            log.info("Move -> %s (hops %s, ETA %ss)", node, r["hops"], r["total_eta_seconds"])
        arr = game.wait_arrival(watch_kio=watch_kio, track_ship_id=track_ship_id,
                                track_node=track_node if track_node is not None else node,
                                track_wounded=track_wounded)
        if arr.get("current_node_id") != node or arr.get("next_hop_node_id") is not None:
            return False
    if desired_wps and saved_wps is not None:
        maybe_save_waypoint(game, desired_wps, saved_wps, reoptimize=reoptimize, protected_wps=protected_wps)
    return True


def my_best_eta(game, ship, here, target_node, saved_wps):
    """Stima il miglior tempo in secondi (diretto o via waypoint, incluso rischio hop) per raggiungere target_node."""
    direct_s = est_travel_secs(path_costs(game, here).get(target_node, (1e18, 0)), ship, with_hop_risk=True)
    if not saved_wps or ship.get("energy", 0) < 200 or ship.get("next_hop_node_id") is not None:
        return direct_s, None
    wait_cd = max(0.0, (ship.get("jump_cooldown_until") or 0) - time.time())
    best_s, best_wp = direct_s, None
    for wp in saved_wps:
        cand = wait_cd + est_travel_secs(path_costs(game, wp).get(target_node, (1e18, 0)), ship, with_hop_risk=True)
        if cand + (45.0 if wait_cd == 0 else 25.0) < best_s:
            best_s, best_wp = cand, wp
    return best_s, best_wp


def predict_kio_next_target(game, from_node, exclude_nodes=None, kio_count_offset=0, excluded_owners=None):
    """Prevede il prossimo bersaglio di Kio da `from_node` (bersaglio valido più vicino)."""
    excl = set(exclude_nodes or ())
    excl_own = set(excluded_owners or ())
    own = game.ownership()
    kio_count = sum(1 for o in own.values() if o == KIO_OWNER_ID) + kio_count_offset
    pc = path_costs(game, from_node)
    candidates = set()
    for nid, owner in own.items():
        if nid in excl or owner == KIO_OWNER_ID or owner in excl_own:
            continue
        if owner is None and kio_count >= 20:
            continue
        p = game.planet(nid)
        if p.get("is_capital") or p.get("is_sanctuary"):
            continue
        candidates.add(nid)
    for sh in game.visible_ships():
        if sh.get("next_hop_node_id") is not None:
            continue
        oid = sh.get("owner_id")
        if oid in (None, KIO_OWNER_ID) or oid in excl_own:
            continue
        cn = sh.get("current_node_id")
        if cn and cn not in excl and not game.planet(cn).get("is_sanctuary"):
            candidates.add(cn)
    if not candidates:
        return None, 1e18
    best = min(candidates, key=lambda n: pc.get(n, (1e18, 0))[0])
    return best, pc.get(best, (1e18, 0))[0]


def predict_kio_chain(game, first_node, first_rem, max_steps=5, excluded_owners=None):
    """Simula i prossimi `max_steps` bersagli di Kio dopo `first_node` con ETA cumulata (motori lv 6, sosta ~45s)."""
    chain = []
    excl = {first_node}
    cur = first_node
    t = max(0.0, first_rem) + 45.0
    if excluded_owners is None:
        excluded_owners = game.kio_unattackable_owners()
    for i in range(max_steps):
        nxt, d_w = predict_kio_next_target(
            game, cur, exclude_nodes=excl, kio_count_offset=i, excluded_owners=excluded_owners
        )
        if not nxt or d_w >= 1e17:
            break
        t += d_w * (7.5 / 6.0)
        chain.append((nxt, t))
        t += 45.0
        excl.add(nxt)
        cur = nxt
    return chain


def shortest_path_nodes(game, start, goal):
    """Restituisce la lista dei nodi del cammino minimo da `start` a `goal`."""
    if start == goal:
        return [start]
    adj = _get_adj(game)
    dists = {start: 0.0}
    prev = {}
    pq = [(0.0, start)]
    while pq:
        d, u = heapq.heappop(pq)
        if u == goal:
            break
        if d > dists.get(u, 1e18):
            continue
        for v, ew in adj.get(u, ()):
            nd = d + ew
            if nd < dists.get(v, 1e18):
                dists[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd, v))
    if goal not in prev:
        return []
    path = [goal]
    cur = goal
    while cur != start:
        cur = prev[cur]
        path.append(cur)
    path.reverse()
    return path


def _kio_lv0_trap_nodes(game, kio_ids):
    """Se Kio ha >=2 pianeti con almeno un lv>0 e uno lv==0, preserva quelli lv==0 come trappola capitale."""
    if len(kio_ids) < 2 or os.getenv("KEEP_KIO_LV0_TRAP", "1").lower() in ("0", "false", "no"):
        return set()
    lv0 = {nid for nid in kio_ids if (game.planet(nid).get("level") or 0) == 0}
    if lv0 and len(lv0) < len(kio_ids):
        return lv0
    return set()


def conquer_on_route(game, pid, enabled, downgrade=False):
    """Conquista un pianeta di passaggio durante un'intercettazione se valido e sicuro."""
    if not enabled or pid in game.skip or time.time() < game.skip_until.get(pid, 0):
        return False
    p = game.planet(pid)
    if p.get("owner_id") == game.player_id or p.get("is_capital") or p.get("is_sanctuary"):
        return False
    owner = p.get("owner_id")
    if owner is None:
        return False
    ci = owner_color_index(game, owner)
    kind = "kio" if owner == KIO_OWNER_ID else ("red" if ci == RED_INDEX else ("yellow" if ci == YELLOW_INDEX else ""))
    if not kind or kind not in enabled:
        return False
    if kind == "kio":
        kio_ids = [nid for nid, o in game.ownership().items() if o == KIO_OWNER_ID]
        if pid in _kio_lv0_trap_nodes(game, kio_ids):
            return False
    for sh in game.visible_ships():
        if sh.get("next_hop_node_id") is None and sh.get("current_node_id") == pid:
            if kind != "kio" or sh.get("owner_id") != KIO_OWNER_ID:
                return False
    log.info("Opportunità lungo la rotta: conquisto %s (%s)!", pid, kind)
    if kind == "kio" and not game.clear_kio_mfnb(pid):
        return False
    ok = bool(game.conquer(pid))
    if ok:
        try:
            game.rename(pid)
        except ApiError:
            pass
        p_now = game.planet(pid, refresh=True)
        if p_now.get("ball_color") == "gray":
            game.load_gray_if_any(pid)
        if downgrade:
            if (p_now.get("level") or 0) > 0:
                game.downgrade_planet(pid, target_level=0)
        elif (p_now.get("level") or 0) < 5:
            game.terraform(pid, max_level=5)
    s_after = game.ship()
    if s_after["hp"] < s_after["hull"]:
        game.repair()
    return ok


def _is_kio_target_ignored(game, ship_id, node):
    entry = game.kio_ignored_target.get(ship_id)
    if not entry:
        return False
    ign_node, until = entry
    if time.time() >= until:
        game.kio_ignored_target.pop(ship_id, None)
        return False
    return ign_node == node


def _pick_kio_intercept_plan(game, ship, here, saved_wps, my_nodes, sancts, *,
                             allow_any_target=False, allow_ambush=None, max_direct_s=90.0,
                             max_wp_s=75.0, kio_excl=None, trap_nodes=None, max_after_kio_s=None):
    """Restituisce (ship_kio, target_node, is_ambush, kio_rem, my_eta, kio_eta) se intercettabile velocemente."""
    if allow_ambush is None:
        allow_ambush = allow_any_target
    grace_s = 30.0 if max_after_kio_s is None else max_after_kio_s
    trap_set = set(trap_nodes or ())
    candidates = [
        sh for sh in game.kio_ships()
        if game.is_kio_active_threat(sh)
        and (sh.get("next_hop_node_id") or sh.get("current_node_id")) not in sancts
        and not _is_kio_target_ignored(game, sh.get("id"), sh.get("next_hop_node_id") or sh.get("current_node_id"))
    ]
    if not candidates:
        return None
    pc = path_costs(game, here)
    candidates.sort(key=lambda sh: pc.get(sh.get("next_hop_node_id") or sh.get("current_node_id"), (1e18, 0))[0])

    for sh in candidates:
        node = sh.get("next_hop_node_id") or sh.get("current_node_id")
        if node is None or node in sancts:
            continue
        my_eta, _ = my_best_eta(game, ship, here, node, saved_wps)
        fast_here = can_reach_kio_fast(
            game, ship, here, node, saved_wps, max_direct_s=max_direct_s, max_wp_s=max_wp_s
        )
        if sh.get("next_hop_node_id"):
            kio_rem = max(0.0, (sh.get("arrival_epoch_seconds") or 0) - time.time())
            if (allow_any_target or node in my_nodes) and fast_here and my_eta <= kio_rem + grace_s:
                return (sh, node, False, kio_rem, my_eta, kio_rem)
            if allow_ambush and kio_rem <= 180 and (my_eta > kio_rem + 30 or (not allow_any_target and node not in my_nodes)):
                if kio_excl is None:
                    kio_excl = game.kio_unattackable_owners()
                for cand_n, cand_kio_eta in predict_kio_chain(game, node, kio_rem, max_steps=5, excluded_owners=kio_excl):
                    if cand_n in sancts or (not allow_any_target and cand_n not in my_nodes):
                        continue
                    if not can_reach_kio_fast(
                        game, ship, here, cand_n, saved_wps, max_direct_s=max_direct_s, max_wp_s=max_wp_s
                    ):
                        continue
                    c_my_eta, _ = my_best_eta(game, ship, here, cand_n, saved_wps)
                    if c_my_eta <= cand_kio_eta + 25:
                        return (sh, cand_n, True, kio_rem, c_my_eta, cand_kio_eta)
        else:
            if node in trap_set and can_reach_kio_fast(
                game, ship, here, node, saved_wps,
                max_direct_s=max(max_direct_s, 180.0), max_wp_s=max(max_wp_s, 175.0),
            ):
                return (sh, node, False, 0.0, my_eta, 0.0)
            if (allow_any_target or node in my_nodes) and fast_here and (allow_any_target or my_eta <= 35):
                return (sh, node, False, 0.0, my_eta, 0.0)
    return None


def intercept_kio(game, saved_wps, enabled=None, allow_any_target=False, allow_ambush=None,
                  max_direct_s=90.0, max_wp_s=75.0, max_chase=4, trap_nodes=None,
                  max_after_kio_s=None, desired_wps=None, protected_wps=()):
    """Intercetta gratis MFNB #134 solo quando è raggiungibile in fretta o c'è un jump vicino."""
    del enabled
    sancts = game.sanctuaries()
    kio_excl = game.kio_unattackable_owners()
    for step in range(max_chase):
        my_nodes = {n for n, o in game.ownership().items() if o == game.player_id}
        s_now = game.ship()
        here = s_now["current_node_id"]
        plan = _pick_kio_intercept_plan(
            game, s_now, here, saved_wps, my_nodes, sancts,
            allow_any_target=allow_any_target, allow_ambush=allow_ambush,
            max_direct_s=max_direct_s, max_wp_s=max_wp_s,
            kio_excl=kio_excl, trap_nodes=trap_nodes, max_after_kio_s=max_after_kio_s,
        )
        if not plan:
            return True
        target_sh, node, is_ambush, kio_rem, my_eta, kio_eta = plan
        track_id = target_sh["id"]
        if is_ambush:
            if node == here:
                wait_a = min(max(5.0, kio_eta - 5.0), 35.0)
                log.info("In posizione su %s per imboscata gratis a Kio (~%.0fs): attendo %.0fs",
                         node, kio_eta, wait_a)
                time.sleep(wait_a)
                continue
            log.info("Imboscata veloce a Kio su %s (noi ~%.0fs vs Kio ~%.0fs)", node, my_eta, kio_eta)
            go(game, node, saved_wps, desired_wps=None, reoptimize=False,
               track_ship_id=track_id, track_node=target_sh.get("next_hop_node_id"))
            continue

        stato = f"in volo -> {node} ({kio_rem:.0f}s vs noi ~{my_eta:.0f}s)" if target_sh.get("next_hop_node_id") else f"ferma su {node} (noi ~{my_eta:.0f}s)"
        log.info("Intercetto gratis %s (%s, step %d/%d) -> nodo %s",
                 target_sh.get("name") or track_id, stato, step + 1, max_chase, node)
        arrived = go(game, node, saved_wps, desired_wps=desired_wps, reoptimize=False,
                     track_ship_id=track_id, protected_wps=protected_wps)
        if not arrived:
            continue
        max_wait_land = 150.0 if allow_any_target else 90.0
        land_deadline = time.time() + max_wait_land
        while time.time() < land_deadline:
            try:
                sh_now = game.c.get(f"/api/ships/{track_id}")
            except ApiError:
                vis_now = [sh for sh in game.visible_ships() if sh.get("id") == track_id]
                sh_now = vis_now[0] if vis_now else None
            if not sh_now or not game.is_kio_active_threat(sh_now):
                break
            if sh_now.get("current_node_id") == node and sh_now.get("next_hop_node_id") is None:
                break
            if sh_now.get("next_hop_node_id") != node:
                break
            rem = max(0, int((sh_now.get("arrival_epoch_seconds") or 0) - time.time()))
            if rem > max_wait_land:
                break
            wait_s = 3 if rem == 0 else min(rem + 2, 15)
            log.info("Arrivato in anticipo su %s: attendo %ss l'atterraggio di MFNB #%s", node, wait_s, track_id)
            time.sleep(wait_s)

        enemies = [
            sh for sh in game.detected_ships(node)
            if ("mfnb" in (sh.get("name") or "").lower() or sh.get("owner_id") == KIO_OWNER_ID)
            and (sh.get("hp") or 0) > 1
        ]
        if enemies:
            ok = game.clear_kio_mfnb(node)
            if ok:
                for _ in range(2):
                    try:
                        lres = game.attack_ship(enemies[0]["id"])
                        if sum(x.get("quantity", 0) for x in (lres.get("loot") or [])) < 400:
                            break
                    except ApiError:
                        break
            s_after = game.ship()
            if s_after["hp"] < s_after["hull"]:
                game.repair()
            if ok:
                log.info("MFNB #%s sconfitta su %s! Torno subito alle conquiste pianeti", track_id, node)
                return True
            return False
        log.info("MFNB #%s non presente/già a 1 HP su %s: torno al giro", track_id, node)
        return True
    return True


RED_INDEX = 2      # palette mappa: zs[1] = '#e23a3a' (rosso, es. djjeck owner_id=2)
YELLOW_INDEX = 4   # palette mappa: zs[3] = '#e8d22e' (giallo); i pianeti liberi sono bianchi (gaia '#ffffff')
KIO_OWNER_ID = -3  # NPC Kio (owner_id=-3, qualsiasi colore sulla mappa)
ALL_COLORS = ("white", "yellow", "red", "kio")


def owner_color_index(game, owner_id, own=None):
    """Colore come lo disegna la mappa del client: il client conosce solo il color_index
    dei MIEI pianeti (carica solo ?owner_id=<me>), quindi gli altri giocatori usano il
    colore di ripiego per id: palette[(id-1)%12] -> id 4, 16, 28... = giallo."""
    if owner_id == game.player_id:
        return game.me.get('color_index') or ((owner_id - 1) % 12) + 1
    return ((owner_id - 1) % 12) + 1


def classify(game):
    """({'white': [...], 'yellow': [...], 'red': [...], 'kio': [...]}, sorgenti_gray)."""
    own = game.ownership()
    sancts = game.sanctuaries()
    g = game.graph()
    mine = game.my_planets()
    by_color = {c: [] for c in ALL_COLORS}
    sources = []
    for nid, n in g.items():
        if not n.get('p') or nid in sancts:
            continue
        owner = own.get(nid)
        if owner == game.player_id:
            if mine.get(nid, {}).get('ball_color') == 'gray':
                sources.append(nid)
        elif owner is None:
            by_color["white"].append(nid)
        elif owner == KIO_OWNER_ID:
            by_color["kio"].append(nid)
        elif owner > 0:
            ci = owner_color_index(game, owner, own)
            if ci == YELLOW_INDEX:
                by_color["yellow"].append(nid)
            elif ci == RED_INDEX:
                by_color["red"].append(nid)
    return by_color, sources


def plan_tour(game, here, targets, saved_wps=None, ship=None):
    """Pianifica il percorso più breve (in tempo stimato, includendo i jump sui waypoint)."""
    if not targets:
        return [], 0.0, {}
    target_list = list(targets)
    n_t = len(target_list)
    here_idx = n_t
    nodes_list = target_list + [here]
    all_costs = {u: path_costs(game, u) for u in set(nodes_list)}
    ship = ship or {"engine_speed": 6, "jump_cooldown_until": 0}
    wait_cd = max(0.0, (ship.get("jump_cooldown_until") or 0) - time.time())
    spd = max(1, ship.get("engine_speed") or 6)
    hop_risk = 0.08 * max(0.15, 1.0 - 0.05 * spd) * 600.0
    scale = 7.5 / spd
    jump_cd = game.jump_cooldown_secs

    wp_best = [1e18] * n_t
    wp_best_hop = [1e18] * n_t
    if saved_wps:
        wp_d = {w: path_costs(game, w) for w in saved_wps}
        for j, v in enumerate(target_list):
            best_s, best_sh = 1e18, 1e18
            for w in saved_wps:
                pair = wp_d[w].get(v)
                if pair is not None:
                    base_s = pair[0] * scale
                    if base_s < best_s:
                        best_s = base_s
                    risk_s = base_s + pair[1] * hop_risk
                    if risk_s < best_sh:
                        best_sh = risk_s
            wp_best[j] = best_s
            wp_best_hop[j] = best_sh

    dir_mat = []
    nn_mat = []
    for u in nodes_list:
        uc = all_costs[u]
        d_row = []
        n_row = []
        for v in target_list:
            pair = uc.get(v)
            if pair is None:
                d_row.append(1e18)
                n_row.append(1e18)
            else:
                ds = pair[0] * scale
                d_row.append(ds)
                n_row.append(ds + pair[1] * hop_risk)
        dir_mat.append(d_row)
        nn_mat.append(n_row)

    # 1) Nearest Neighbor
    rem = list(range(n_t))
    tour_idx = []
    cur = here_idx
    while rem:
        row = nn_mat[cur]
        cd = wait_cd if cur == here_idx else jump_cd
        min_gain = 45.0 if cd == 0.0 else 25.0
        nxt = min(rem, key=lambda j: (cd + wp_best_hop[j]) if (cd + wp_best_hop[j] + min_gain < row[j]) else row[j])
        tour_idx.append(nxt)
        rem.remove(nxt)
        cur = nxt

    def eval_from(seq, i0, t0_val, cd0_val, i_end=None):
        t = t0_val
        cd = cd0_val
        u = here_idx if i0 == 0 else seq[i0 - 1]
        end_k = n_t if i_end is None else min(n_t, i_end)
        for k in range(i0, end_k):
            v = seq[k]
            ds = dir_mat[u][v]
            ws = wp_best[v]
            mg = 90.0 if cd == 0.0 else 60.0
            if ws < 1e17 and cd + ws + mg < ds:
                t += cd + ws
                cd = jump_cd - ws if jump_cd > ws else 0.0
            else:
                t += ds
                cd = cd - ds if cd > ds else 0.0
            u = v
        return t

    # 2) 2-opt con riuso del prefisso e matrice tempi precalcolata (finestra locale per n > 80)
    local_win = n_t > 80
    i_limit = min(n_t - 1, 60) if local_win else max(0, n_t - 1)
    max_passes = 2 if local_win else 4
    for _ in range(max_passes):
        improved = False
        for i in range(i_limit):
            pt, pcd = 0.0, wait_cd
            pu = here_idx
            for k in range(i):
                pv = tour_idx[k]
                ds = dir_mat[pu][pv]
                ws = wp_best[pv]
                mg = 90.0 if pcd == 0.0 else 60.0
                if ws < 1e17 and pcd + ws + mg < ds:
                    pt += pcd + ws
                    pcd = jump_cd - ws if jump_cd > ws else 0.0
                else:
                    pt += ds
                    pcd = pcd - ds if pcd > ds else 0.0
                pu = pv
            j_end = min(n_t, i + 25) if local_win else n_t
            eval_end = min(n_t, j_end + 15) if local_win else n_t
            seg_best = eval_from(tour_idx, i, pt, pcd, eval_end)
            for j in range(i + 1, j_end):
                cand = tour_idx[:i] + tour_idx[i:j + 1][::-1] + tour_idx[j + 1:]
                ct = eval_from(cand, i, pt, pcd, eval_end)
                if ct + 1e-6 < seg_best:
                    tour_idx, seg_best = cand, ct
                    improved = True
                    break
        if not improved:
            break
    best_tot = eval_from(tour_idx, 0, 0.0, wait_cd)

    return [target_list[i] for i in tour_idx], best_tot, all_costs


def pick_best_source(game, here, next_target, sources, all_costs, saved_wps=None, ship=None):
    """Trova la fonte di grey ball che minimizza il tempo totale (inclusi eventuali jump sui waypoint)."""
    best = None
    here_costs = all_costs.get(here) or path_costs(game, here)
    ship = ship or {"engine_speed": 6, "jump_cooldown_until": 0}
    wait_cd = max(0.0, (ship.get("jump_cooldown_until") or 0) - time.time())
    for src in sources:
        d1 = here_costs.get(src, (1e18, 0))[0]
        if d1 >= 1e18:
            continue
        t1 = est_travel_secs(d1, ship)
        if saved_wps:
            wp_d1 = min((path_costs(game, w).get(src, (1e18, 0))[0] for w in saved_wps), default=1e18)
            t1_wp = wait_cd + est_travel_secs(wp_d1, ship)
            if t1_wp + 60.0 < t1:
                t1 = t1_wp
        d2 = path_costs(game, src).get(next_target, (1e18, 0))[0]
        t2 = est_travel_secs(d2, ship)
        tot = t1 + t2
        if best is None or tot < best[0]:
            best = (tot, src)
    return best


def build_checkpoints(game, here, tour, by_color, sources, all_costs, gray_qty, hold, est_step_cost,
                      saved_wps=None, ship=None):
    """Simula il tour e inserisce i checkpoint ottimali di ricarica grey ball."""
    plan = []
    cur = here
    sim_gray = gray_qty
    claimed = 0
    for idx, pid in enumerate(tour):
        is_white = pid in by_color["white"]
        is_gray = game.planet(pid).get("ball_color") == "gray"
        if is_white:
            step_cost = game.estimated_claim_cost(offset=claimed)
            min_needed = step_cost
            claimed += 1
        else:
            step_cost = est_step_cost
            min_needed = max(hold * AMMO_MIN_RATIO, est_step_cost * 2)

        # Ricarica prima di 'pid' se non bastano le ball (a meno che 'pid' stesso dia gray dopo conquista)
        can_self_refill = (not is_white) and is_gray and sim_gray >= est_step_cost * 2
        if sim_gray < min_needed and not can_self_refill and sources and step_cost <= hold:
            best = pick_best_source(game, cur, pid, sources, all_costs,
                                    saved_wps=saved_wps if idx == 0 else None,
                                    ship=ship if idx == 0 else None)
            if best:
                plan.append(("refill", best[1], best[0]))
                sim_gray = hold
                cur = best[1]

        plan.append(("visit", pid, step_cost, is_white, is_gray))
        sim_gray = max(0, sim_gray - step_cost)
        if not is_white and is_gray:
            sim_gray = hold
        cur = pid
    return plan


def can_reach_kio_fast(game, ship, here, target_node, saved_wps, max_direct_s=90.0, max_wp_s=75.0):
    """True se `target_node` è raggiungibile rapidamente (diretto o tramite jump su un waypoint vicino)."""
    direct_s = est_travel_secs(path_costs(game, here).get(target_node, (1e18, 0))[0], ship)
    if direct_s <= max_direct_s:
        return True
    if saved_wps and ship.get("energy", 0) >= 200 and ship.get("next_hop_node_id") is None:
        wait_cd = max(0.0, (ship.get("jump_cooldown_until") or 0) - time.time())
        if wait_cd <= max_wp_s:
            for wp in saved_wps:
                wp_s = wait_cd + est_travel_secs(path_costs(game, wp).get(target_node, (1e18, 0))[0], ship)
                if wp_s <= max_wp_s:
                    return True
    return False


def has_fast_kio_intercept(game, ship, here, saved_wps, my_nodes, sanctuaries, *, allow_any_target=False,
                           allow_ambush=None, max_direct_s=90.0, max_wp_s=75.0, trap_nodes=None,
                           max_after_kio_s=None):
    """True se esiste un'astronave attiva di Kio intercettabile velocemente (senza perdere priorità conquiste)."""
    return _pick_kio_intercept_plan(
        game, ship, here, saved_wps, my_nodes, sanctuaries,
        allow_any_target=allow_any_target, allow_ambush=allow_ambush,
        max_direct_s=max_direct_s, max_wp_s=max_wp_s,
        trap_nodes=trap_nodes, max_after_kio_s=max_after_kio_s,
    ) is not None


def pick_kio_camp_waypoint(game, kio_ids=None, saved_wps=None):
    """Sceglie 1 nodo sentinella fisso vicino/su Kio per presidio (--camp-kio)."""
    if kio_ids is None:
        kio_ids = [nid for nid, o in game.ownership().items() if o == KIO_OWNER_ID]
    g = game.graph()
    sancts = game.sanctuaries()
    saved = set(saved_wps or ())
    kio_valid = [nid for nid in sorted(kio_ids) if nid in g and nid not in sancts]
    lv0 = [nid for nid in kio_valid if (game.planet(nid).get("level") or 0) == 0]
    caps = [nid for nid in kio_valid if game.planet(nid).get("is_capital")]
    for group in (lv0, caps, kio_valid):
        for nid in group:
            if nid in saved:
                return nid
        if group:
            return group[0]
    for sh in game.kio_ships():
        n = sh.get("next_hop_node_id") or sh.get("current_node_id")
        if n in g and n not in sancts:
            return n
    return None


def _kio_gray_income_rate(game):
    """Stima palle grigie/sec generate dai pianeti grigi/capitale posseduti da Kio."""
    own = game.ownership()
    kio_ids = [nid for nid, o in own.items() if o == KIO_OWNER_ID]
    if not kio_ids:
        return 0.0
    eff = 1.0 if len(kio_ids) <= 20 else (20.0 / len(kio_ids)) ** 0.5
    rate = 0.0
    for nid in kio_ids:
        p = game.planet(nid)
        if p.get("ball_color") == "gray" or p.get("is_capital"):
            base = p.get("production_rate") or ((p.get("level") or 0) + 1)
            rate += float(base) * eff
    return rate


def update_kio_ball_counter(game, now=None):
    """Aggiorna il contatore interno delle palle grigie accumulate da Kio a 1 HP."""
    now = time.time() if now is None else float(now)
    tracker = game.kio_ball_tracker
    use_disk = isinstance(getattr(game, "c", None), Client)
    if not tracker and use_disk:
        tracker.update(_load_kio_balls_cache())
    rate = _kio_gray_income_rate(game)
    saved_snap = getattr(game, "_kio_disk_balls_snap", None)
    if saved_snap is None:
        saved_snap = {}
        game._kio_disk_balls_snap = saved_snap
    should_flush = False
    for sh in game.kio_ships():
        sid = sh.get("id")
        if not sid:
            continue
        key = str(sid)
        hp = sh.get("hp")
        hull = sh.get("hull") or 6000
        repair_cost = max(1, hull - 1)
        entry = tracker.get(key)
        if entry is None:
            if hp is not None and hp > 1:
                balls = 0.0
            else:
                dep = sh.get("departure_epoch_seconds") or 0
                elapsed = (now - dep) if (dep > 0 and now >= dep) else 0.0
                if dep > 0 and elapsed < 14400:
                    balls = min(repair_cost * 0.85, max(0.0, elapsed - 60.0) * rate)
                elif rate > 0:
                    balls = repair_cost * 0.76
                else:
                    balls = 0.0
            tracker[key] = {"balls": float(balls), "last_ts": now, "last_hp": int(hp or 0)}
            should_flush = True
            saved_snap[key] = float(balls)
            continue

        prev_hp = entry.get("last_hp", 0)
        dt = max(0.0, now - float(entry.get("last_ts", now)))
        balls = float(entry.get("balls", 0.0))
        if hp is not None and hp > 1:
            balls = max(0.0, balls - repair_cost) if prev_hp <= 1 else 0.0
        else:
            balls = 0.0 if prev_hp > 1 else min(float(repair_cost * 2), balls + dt * rate)
        entry["balls"] = balls
        entry["last_ts"] = now
        if hp is not None:
            hp_int = int(hp)
            if hp_int != prev_hp:
                should_flush = True
            entry["last_hp"] = hp_int
        if abs(balls - saved_snap.get(key, -9999.0)) >= 30.0:
            should_flush = True
            saved_snap[key] = balls
    if should_flush and use_disk:
        _save_kio_balls_cache(tracker)
    return tracker


def _pick_kio_loot_plan(game, ship, here, saved_wps, sancts, *, threshold_ratio=None,
                        max_direct_s=240.0, max_wp_s=260.0):
    """Restituisce (ship_kio, node, est_balls, repair_cost) se Kio è a 1 HP sopra la soglia ed è raggiungibile."""
    ratio = KIO_LOOT_THRESHOLD_RATIO if threshold_ratio is None else threshold_ratio
    tracker = update_kio_ball_counter(game)
    candidates = []
    for sh in game.kio_ships():
        hp = sh.get("hp")
        if hp is None or hp > 1 or sh.get("next_hop_node_id") is not None:
            continue
        node = sh.get("current_node_id")
        if node is None or node in sancts:
            continue
        hull = sh.get("hull") or 6000
        repair_cost = max(1, hull - 1)
        est_balls = float((tracker.get(str(sh.get("id"))) or {}).get("balls", 0.0))
        if est_balls <= repair_cost * ratio:
            continue
        if not can_reach_kio_fast(
            game, ship, here, node, saved_wps, max_direct_s=max_direct_s, max_wp_s=max_wp_s
        ):
            continue
        my_eta, _ = my_best_eta(game, ship, here, node, saved_wps)
        candidates.append((my_eta, sh, node, est_balls, repair_cost))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    _, sh, node, est_balls, repair_cost = candidates[0]
    return (sh, node, est_balls, repair_cost)


def has_kio_loot_raid(game, ship, here, saved_wps, sancts, *, threshold_ratio=None,
                      max_direct_s=240.0, max_wp_s=260.0):
    """True se conviene andare a svuotare la stiva di Kio a 1 HP durante il cooldown."""
    return _pick_kio_loot_plan(
        game, ship, here, saved_wps, sancts,
        threshold_ratio=threshold_ratio, max_direct_s=max_direct_s, max_wp_s=max_wp_s,
    ) is not None


def raid_kio_loot(game, saved_wps, *, desired_wps=None, protected_wps=(), threshold_ratio=None, max_hits=None):
    """Durante il cooldown stamina raggiunge Kio a 1 HP (>75% palle) ed esegue pochi colpi mirati (default 3)."""
    ratio = KIO_LOOT_THRESHOLD_RATIO if threshold_ratio is None else threshold_ratio
    hits_cap = KIO_LOOT_MAX_HITS if max_hits is None else max(1, int(max_hits))
    sancts = game.sanctuaries()
    s_now = game.ship()
    here = s_now["current_node_id"]
    plan = _pick_kio_loot_plan(game, s_now, here, saved_wps, sancts, threshold_ratio=ratio)
    if not plan:
        return False
    target_sh, node, est_balls, repair_cost = plan
    sid = target_sh["id"]
    log.info("Razzia Kio (--camp-kio): stima %.0f/%d palle (>%.0f%%) su nodo %s — vado a svuotarle la stiva!",
             est_balls, repair_cost, ratio * 100.0, node)
    if not go(game, node, saved_wps, desired_wps=desired_wps, reoptimize=False,
              track_ship_id=None, protected_wps=protected_wps):
        return False

    mfnbs = [
        sh for sh in game.detected_ships(node)
        if sh.get("id") == sid or "mfnb" in (sh.get("name") or "").lower() or sh.get("owner_id") == KIO_OWNER_ID
    ]
    if not mfnbs:
        log.info("Razzia Kio: %s non rilevata su nodo %s", target_sh.get("name") or sid, node)
        entry = game.kio_ball_tracker.setdefault(str(sid), {"balls": 0.0, "last_ts": time.time(), "last_hp": 1})
        entry["balls"] = 0.0
        entry["last_ts"] = time.time()
        if isinstance(getattr(game, "c", None), Client):
            _save_kio_balls_cache(game.kio_ball_tracker)
        return False

    target = mfnbs[0]
    if (target.get("hp") or 0) > 1:
        # Rispetta 'non scattare quando va a 6000 HP': ha già speso le palle per ripararsi
        log.info("Razzia Kio: %s già riparata (hp=%s) su %s — azzero contatore senza duello",
                 target.get("name") or target["id"], target.get("hp"), node)
        entry = game.kio_ball_tracker.setdefault(str(target["id"]), {"balls": 0.0, "last_ts": time.time(), "last_hp": int(target["hp"])})
        entry["balls"] = 0.0
        entry["last_ts"] = time.time()
        entry["last_hp"] = int(target["hp"])
        if isinstance(getattr(game, "c", None), Client):
            _save_kio_balls_cache(game.kio_ball_tracker)
        return False

    game.ensure_loot_space(min_free=max(3500, min(int(est_balls * 0.65) + 300, 6000)))
    total_looted = 0
    last_loot = 0
    hits_done = 0
    drained = False
    for _ in range(hits_cap):
        try:
            res = game.attack_ship(target["id"])
        except ApiError as e:
            log.warning("Razzia Kio interrotta (%s)", e.message)
            break
        hits_done += 1
        if not res.get("attacker_wins"):
            break
        loot_qty = sum(x.get("quantity", 0) for x in (res.get("loot") or []))
        total_looted += loot_qty
        last_loot = loot_qty
        if loot_qty == 0:
            drained = True
            break

    s_after = game.ship()
    if s_after["hp"] < s_after["hull"]:
        game.repair()

    rem_est = 0.0 if drained else float(last_loot * 3)
    tid_key = str(target["id"])
    entry = game.kio_ball_tracker.setdefault(tid_key, {"balls": 0.0, "last_ts": time.time(), "last_hp": 1})
    entry["balls"] = rem_est
    entry["last_ts"] = time.time()
    entry["last_hp"] = 1
    if hasattr(game, "_kio_disk_balls_snap"):
        game._kio_disk_balls_snap[tid_key] = rem_est
    if isinstance(getattr(game, "c", None), Client):
        _save_kio_balls_cache(game.kio_ball_tracker)
    log.info("Razzia Kio completata su %s (%d colpi): rubate %d palle totali (stima residua ~%.0f)!",
             node, hits_done, total_looted, rem_est)
    return True


def _kio_alive_targets(game, sancts):
    """Navi di Kio vive (hp > 1) fuori dai santuari e non ignorate."""
    out = []
    for sh in game.kio_ships():
        hp = sh.get("hp")
        if hp is None or hp <= 1:
            continue
        node = sh.get("next_hop_node_id") or sh.get("current_node_id")
        if node is None or node in sancts:
            continue
        if _is_kio_target_ignored(game, sh.get("id"), node):
            continue
        out.append((sh, node))
    return out


def has_priority_kio_hunt(game, sancts):
    """True se Kio ha almeno una nave attiva >1 HP (es. 6000 HP) da abbattere prioritariamente."""
    return bool(_kio_alive_targets(game, sancts))


def hunt_kio_6000(game, saved_wps, nav_wps, sources, *, desired_wps=None, protected_wps=(), max_attempts=4):
    """Dà priorità massima ad abbattere Kio (>1 HP), ricaricando/riparando sulle fonti e riattaccando finché serve."""
    sancts = game.sanctuaries()
    for _ in range(max_attempts):
        targets = _kio_alive_targets(game, sancts)
        if not targets:
            return True
        s_now = game.ship()
        here = s_now["current_node_id"]
        pc = path_costs(game, here)
        targets.sort(key=lambda item: pc.get(item[1], (1e18, 0))[0])
        target_sh, node = targets[0]
        sid = target_sh["id"]

        if s_now["hp"] < s_now["hull"]:
            game.repair()
            s_now = game.ship()
        gray_now = game.ship_gray()
        target_hp = target_sh.get("hp") or s_now["hull"]
        min_fight_gray = (
            min(s_now["hold"] * 0.5, max(s_now["hull"] * 2, 12000))
            if target_hp >= s_now["hull"] * 0.5
            else s_now["hull"]
        )
        need_refill = (s_now["hp"] < s_now["hull"]) or (gray_now < min_fight_gray and here != node)
        if need_refill:
            non_empty = [src for src in (sources or ()) if game.planet_inventory_gray(src) > 0]
            if non_empty:
                src_wps = nav_wps if (s_now.get("hp") or 0) > 1 else None
                tour_src, _, _ = plan_tour(game, here, non_empty, saved_wps=src_wps, ship=s_now)
                src = tour_src[0]
                log.info("Caccia prioritaria Kio (hp=%s): vado a ricaricare/riparare @ %s (gray=%s, hp=%s/%s)",
                         target_hp, src, gray_now, s_now["hp"], s_now["hull"])
                if go(game, src, src_wps, desired_wps=None, reoptimize=False):
                    game.load_gray(src)
                    if game.ship()["hp"] < game.ship()["hull"]:
                        game.repair()
                        game.load_gray(src)
                s_now = game.ship()
                if s_now["hp"] <= 1 or (s_now["hp"] < s_now["hull"] and not game.repair()):
                    log.warning("Impossibile riparare per continuare caccia a Kio (fonti insufficienti)")
                    return False
                continue
            if s_now["hp"] <= 1 or not game.repair():
                log.warning("Nessuna fonte grey per riparare e riattaccare Kio")
                return False

        log.info("Caccia prioritaria Kio %s (hp=%s/%s) -> nodo %s!",
                 target_sh.get("name") or sid, target_sh.get("hp"), target_sh.get("hull"), node)
        arrived = go(game, node, saved_wps, desired_wps=desired_wps, reoptimize=False,
                     track_ship_id=sid, protected_wps=protected_wps, track_wounded=True)
        if not arrived:
            continue

        land_deadline = time.time() + 150.0
        while time.time() < land_deadline:
            try:
                sh_now = game.c.get(f"/api/ships/{sid}")
            except ApiError:
                vis_now = [sh for sh in game.visible_ships() if sh.get("id") == sid]
                sh_now = vis_now[0] if vis_now else None
            if not sh_now or not game.is_kio_active_threat(sh_now, allow_wounded=True):
                break
            if sh_now.get("current_node_id") == node and sh_now.get("next_hop_node_id") is None:
                break
            if sh_now.get("next_hop_node_id") != node:
                break
            rem = max(0, int((sh_now.get("arrival_epoch_seconds") or 0) - time.time()))
            if rem > 150.0:
                break
            time.sleep(3 if rem == 0 else min(rem + 2, 15))

        need_refill_mid = False
        for _ in range(6):
            enemies = [
                sh for sh in game.detected_ships(node)
                if (sh.get("id") == sid or "mfnb" in (sh.get("name") or "").lower() or sh.get("owner_id") == KIO_OWNER_ID)
                and (sh.get("hp") or 0) > 1
            ]
            if not enemies:
                break
            target = enemies[0]
            s_cur = game.ship()
            if s_cur["hp"] < s_cur["hull"] and not game.repair():
                log.info("Serve ricarica palle per riparare (%s/%s HP) e riattaccare Kio!", s_cur["hp"], s_cur["hull"])
                need_refill_mid = True
                break
            try:
                res = game.attack_ship(target["id"])
            except ApiError as ae:
                if "damaged" in ae.message.lower():
                    if not game.repair():
                        need_refill_mid = True
                        break
                    continue
                game.kio_ignored_target[target["id"]] = (node, time.time() + 180)
                return False

            repaired = True
            s_post = game.ship()
            if s_post["hp"] < s_post["hull"]:
                repaired = game.repair()

            if res.get("attacker_wins"):
                tid_key = str(target["id"])
                game.kio_ball_tracker[tid_key] = {"balls": 0.0, "last_ts": time.time(), "last_hp": 1}
                if hasattr(game, "_kio_disk_balls_snap"):
                    game._kio_disk_balls_snap[tid_key] = 0.0
                if isinstance(getattr(game, "c", None), Client):
                    _save_kio_balls_cache(game.kio_ball_tracker)
                if repaired and (game.ship().get("hp") or 0) > 1:
                    for _ in range(2):
                        try:
                            lres = game.attack_ship(target["id"])
                            if sum(x.get("quantity", 0) for x in (lres.get("loot") or [])) < 400:
                                break
                        except ApiError:
                            break
                log.info("MFNB #%s abbattuta su %s! Torno al giro", target["id"], node)
                return True

            if not repaired or (game.ship().get("hp") or 0) <= 1:
                log.info("Round perso contro Kio (%s) e scorte insufficienti: vado a ricaricare per riattaccare!", node)
                need_refill_mid = True
                break
            log.info("Round perso vs Kio su %s: riparato sul posto, riattacco subito!", node)
        if need_refill_mid:
            continue
    return not _kio_alive_targets(game, sancts)


def _help_kio_step(game, s, here, by_color, own_map, sancts, occupied_by, unattackable,
                   saved_wps, desired_wps, reoptimize_wps, protected_wps, allow_park=True, enabled=()):
    """Aiuta Kio a espandersi e ad attirarla sui nostri pianeti: potenzia i suoi grigi a lv 5, abbassa prima i nostri pianeti vicino a Kio a lv 0 e parcheggia nei santuari."""
    energy = s.get("energy", 0)
    enabled_set = set(enabled or ())
    kio_nodes = [
        sh.get("next_hop_node_id") or sh.get("current_node_id")
        for sh in game.kio_ships()
        if sh.get("next_hop_node_id") or sh.get("current_node_id")
    ]
    kio_ref = kio_nodes[0] if kio_nodes else (by_color["kio"][0] if by_color["kio"] else None)
    kio_pc = path_costs(game, kio_ref) if kio_ref is not None else None

    kio_boost = []
    if len(by_color["kio"]) >= 2:
        kio_boost = [
            nid for nid in by_color["kio"]
            if time.time() >= game.skip_until.get(nid, 0)
            and nid not in sancts
            and nid not in occupied_by
            and game.planet(nid).get("ball_color") == "gray"
            and not game.planet(nid).get("is_capital")
            and (game.planet(nid).get("level") or 0) < 5
        ]

    if kio_boost and energy >= 20:
        tour_b, _, _ = plan_tour(game, here, kio_boost, saved_wps=saved_wps, ship=s)
        up = tour_b[0]
        log.info("Help Kio (--help-kio): potenzio pianeta grigio di Kio %s a livello 5 (%d in coda)", up, len(kio_boost))
        if go(game, up, saved_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
            if not game.terraform(up, max_level=5, with_bio=False):
                game.skip_until[up] = time.time() + 900
        return True

    my_map = game.my_planets()
    own_high = [
        nid for nid, mp in my_map.items()
        if nid not in sancts
        and not mp.get("is_capital")
        and time.time() >= game.skip_until.get(nid, 0)
        and (mp.get("level") or 0) > 0
    ]
    if kio_pc is not None and len(own_high) > 30:
        own_high.sort(key=lambda nid: (kio_pc.get(nid, (1e18, 0))[0], nid))
    own_ring = own_high[:30]

    enemy_high = []
    if not own_ring:
        enemy_cand = []
        for nid, owner in own_map.items():
            if (
                owner is None
                or owner == game.player_id
                or owner == KIO_OWNER_ID
                or owner in unattackable
                or nid in sancts
                or nid in occupied_by
                or time.time() < game.skip_until.get(nid, 0)
            ):
                continue
            ci = owner_color_index(game, owner)
            ecolor = "red" if ci == RED_INDEX else ("yellow" if ci == YELLOW_INDEX else "")
            if ecolor and ecolor in enabled_set:
                continue
            pl = game.planet(nid)
            if pl.get("is_capital") or (pl.get("level") or 0) <= 0:
                continue
            enemy_cand.append(nid)
        if kio_pc is not None and len(enemy_cand) > 25:
            enemy_cand.sort(key=lambda nid: (kio_pc.get(nid, (1e18, 0))[0], nid))
        enemy_high = enemy_cand[:25]

    weaken_targets = own_ring or enemy_high
    if weaken_targets and energy >= 20:
        tour_w, _, _ = plan_tour(game, here, weaken_targets, saved_wps=saved_wps, ship=s)
        tgt = tour_w[0]
        log.info("Help Kio (--help-kio): porto pianeta %s a livello 0 (propri_tot=%d, nemici=%d)",
                 tgt, len(own_high), len(enemy_high))
        if go(game, tgt, saved_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
            if not game.downgrade_planet(tgt, target_level=0):
                game.skip_until[tgt] = time.time() + 900
        return True

    if allow_park and sancts and here not in sancts:
        tour_s, _, _ = plan_tour(game, here, sorted(sancts), saved_wps=saved_wps, ship=s)
        if tour_s:
            log.info("Help Kio (--help-kio): parcheggio al santuario %s per non ostacolare Kio", tour_s[0])
            go(game, tour_s[0], saved_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
            return True
    return False


def cycle(game, active_targets=("yellow", "kio"), reoptimize_wps=False, prioritize_djjeck=False,
          camp_kio=False, downgrade_planets=False, help_kio=False, max_claim_planets=0):
    game.sync_galaxy_version()
    s = game.ship()
    here = s['current_node_id']
    gray_qty = game.ship_gray()
    by_color, sources = classify(game)
    claim_cost = game.estimated_claim_cost()

    enabled = set(active_targets)
    if help_kio:
        enabled.discard("kio")
        camp_kio = False
    if prioritize_djjeck:
        enabled.add("red")
    if "white" in enabled and (
        time.time() < game.skip_whites_until
        or claim_cost > s['hold']
        or (max_claim_planets > 0 and game.owned_count > max_claim_planets)
    ):
        if by_color["white"]:
            if max_claim_planets > 0 and game.owned_count > max_claim_planets:
                log.info('Escludo %d pianeti bianchi (pianeti posseduti %d > soglia max %d)',
                         len(by_color["white"]), game.owned_count, max_claim_planets)
            else:
                log.info('Escludo %d pianeti bianchi (costo claim ~%d > stiva %d o in pausa)',
                         len(by_color["white"]), claim_cost, s['hold'])
        enabled.discard("white")

    raw_targets = [nid for c in ALL_COLORS if c in enabled for nid in by_color[c]]
    log.info('Stato nave: nodo=%s hp=%s/%s gray=%s/%s energy=%s/%s jump_cd=%.0fs stamina_cd=%.0fs | bianchi=%d gialli=%d rossi=%d kio=%d fonti=%d | attivi=%s',
             here, s['hp'], s['hull'], gray_qty, s['hold'], s.get('energy', 0), s.get('battery_capacity', 1200),
             max(0.0, (s.get('jump_cooldown_until') or 0) - time.time()), game.attack_wait_secs(s),
             len(by_color["white"]), len(by_color["yellow"]), len(by_color["red"]), len(by_color["kio"]),
             len(sources), ",".join(c for c in ALL_COLORS if c in enabled) or "nessuno")

    if s['hp'] < s['hull'] * HULL_MIN_RATIO:
        game.repair()

    vis_ships = game.visible_ships()
    occupied_by = {}
    for sh in vis_ships:
        if sh.get("next_hop_node_id") is None and sh.get("current_node_id") is not None:
            occupied_by.setdefault(sh["current_node_id"], set()).add(sh.get("owner_id"))

    saved_wps = {w["node_id"] for w in game.waypoints()}
    kio_camp_wp = pick_kio_camp_waypoint(game, by_color["kio"], saved_wps=saved_wps) if camp_kio else None
    protected_wps = {kio_camp_wp} if kio_camp_wp is not None else set()
    desired_wps = compute_target_waypoints(
        game, MAX_CUSTOM_WAYPOINTS, reoptimize=reoptimize_wps,
        fixed_custom=(kio_camp_wp,) if kio_camp_wp is not None else (),
    )
    maybe_save_waypoint(game, desired_wps, saved_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
    if kio_camp_wp is not None and here == kio_camp_wp and kio_camp_wp not in saved_wps:
        saved_wps = {w["node_id"] for w in game.waypoints()}
    nav_wps = saved_wps - protected_wps

    unattackable = game.allied_owners | game.unattackable_owners()
    djjeck_count = len(by_color["red"])
    if "red" in enabled and 2 not in unattackable:
        if djjeck_count > 33:
            if not game.djjeck_purge:
                log.warning("PRIORITÀ DJJECK ATTIVA: djjeck ha %d pianeti (>33, target <=29 sotto soglia 37). "
                            "Conquisto i suoi pianeti!", djjeck_count)
            game.djjeck_purge = True
        elif djjeck_count <= 29:
            if game.djjeck_purge:
                log.info("PRIORITÀ DJJECK COMPLETATA (%d pianeti <= 29): raccolgo eventuali suoi pianeti vicini poi torno al giro normale!",
                         djjeck_count)
                game.djjeck_cleanup = True
            game.djjeck_purge = False
    else:
        game.djjeck_purge = False
        game.djjeck_cleanup = False

    own_map = game.ownership()
    my_nodes = {n for n, o in own_map.items() if o == game.player_id}
    sancts = game.sanctuaries()
    game.known_kio_planets = set(by_color["kio"])
    game.known_my_planets = my_nodes
    needed_wps = [w for w in desired_wps if w not in saved_wps] if reoptimize_wps else []
    if reoptimize_wps and needed_wps:
        log.info('Riottimizzazione waypoint attiva: %d nuovi waypoint da sostituire (%s)',
                 len(needed_wps), needed_wps[:6])

    valid_targets = []
    kio_set = set(by_color["kio"])
    kio_trap_lv0 = _kio_lv0_trap_nodes(game, by_color["kio"])
    kio_all_lv0 = (
        {nid for nid in by_color["kio"] if (game.planet(nid).get("level") or 0) == 0}
        if os.getenv("KEEP_KIO_LV0_TRAP", "1").lower() not in ("0", "false", "no")
        else set()
    )
    kio_loot_ratio = max(0.05, min(0.95, float(os.getenv("KIO_LOOT_THRESHOLD_RATIO", str(KIO_LOOT_THRESHOLD_RATIO)))))
    kio_loot_hits = max(1, int(os.getenv("KIO_LOOT_MAX_HITS", str(KIO_LOOT_MAX_HITS))))
    if camp_kio:
        update_kio_ball_counter(game)
        def _camp_wait_hook():
            if has_priority_kio_hunt(game, sancts):
                return True
            if game.attack_wait_secs() > 60 and has_kio_loot_raid(
                game, game.ship(), game.ship()["current_node_id"], saved_wps, sancts,
                threshold_ratio=kio_loot_ratio,
            ):
                return True
            return False
        game.stamina_wait_hook = _camp_wait_hook
        if has_priority_kio_hunt(game, sancts):
            log.warning("Presidio Kio (--camp-kio): MFNB #134 viva (>1 HP)! Priorità assoluta ad abbatterla!")
            ok_hunt = hunt_kio_6000(
                game, saved_wps, nav_wps, sources,
                desired_wps=protected_wps or None, protected_wps=protected_wps,
            )
            if not ok_hunt and (game.ship().get("hp") or 0) <= 1:
                time.sleep(30)
            return
        if kio_camp_wp is not None and kio_camp_wp not in saved_wps:
            log.info("Presidio Kio (--camp-kio): raggiungo e salvo waypoint dedicato %s", kio_camp_wp)
            go(game, kio_camp_wp, nav_wps, desired_wps=protected_wps,
               reoptimize=reoptimize_wps, protected_wps=protected_wps)
            return
    else:
        game.stamina_wait_hook = None
    for cand in raw_targets:
        if cand in game.skip or time.time() < game.skip_until.get(cand, 0):
            continue
        if cand in kio_trap_lv0:
            log.info('Salto %s: trappola Kio lv=0 (conquisto prima i pianeti lv>0)', cand)
            continue
        cand_owner = own_map.get(cand)
        if cand_owner in unattackable:
            continue
        p = game.planet(cand)
        if p.get('is_sanctuary'):   # inconquistabile
            log.info('Salto %s: santuario', cand)
            game.skip.add(cand)
            continue
        if p.get('is_capital'):
            if cand_owner == KIO_OWNER_ID:
                # L'ultimo pianeta di Kio diventa capitale provvisoria, ma torna conquistabile appena Kio si espande
                log.info('Salto %s: capitale provvisoria Kio', cand)
            else:
                log.info('Salto %s: capitale', cand)
                game.skip.add(cand)
            continue
        if cand in occupied_by:
            # Sui pianeti di Kio ignoriamo solo le sue navi difensive (-3); su tutti gli altri evitiamo chiunque
            owners_here = occupied_by[cand]
            if cand not in kio_set or any(o != KIO_OWNER_ID for o in owners_here):
                log.info('Salto %s (%s): navicella presente sul pianeta', cand, p.get('name'))
                continue
        valid_targets.append(cand)

    # Priorità: --prioritize-djjeck (tutti i rossi); poi djjeck (>33 -> <=29); poi giro normale con cuscinetto Kio
    tour_candidates = valid_targets
    red_set = set(by_color["red"])
    red_targets = [nid for nid in valid_targets if nid in red_set]
    priority_mode = False
    if prioritize_djjeck and red_targets:
        log.info("Priorità totale @djjeck (--prioritize-djjeck): conquisto tutti i %d pianeti rossi!",
                 len(red_targets))
        tour_candidates = red_targets
        priority_mode = True
    elif game.djjeck_purge:
        if red_targets:
            kio_ships_now = game.kio_ships()
            kio_nodes = [
                sh.get("next_hop_node_id") or sh.get("current_node_id")
                for sh in kio_ships_now
                if sh.get("next_hop_node_id") or sh.get("current_node_id")
            ]
            far_reds = red_targets
            if kio_nodes and not help_kio:
                kio_pc = path_costs(game, kio_nodes[0])
                kio_aim = {sh.get("next_hop_node_id") for sh in kio_ships_now if sh.get("next_hop_node_id")}
                cand_far = [
                    nid for nid in red_targets
                    if nid not in kio_aim and kio_pc.get(nid, (1e18, 0))[0] > 125
                ]
                if cand_far:
                    far_reds = cand_far
                    if len(far_reds) < len(red_targets):
                        log.info("Lascio %d pianeti di djjeck vicino a Kio (li attacca Kio gratis!)",
                                 len(red_targets) - len(far_reds))
            log.info("Modalità priorità djjeck: %d bersagli rossi disponibili (totale djjeck=%d, target <=29)",
                     len(far_reds), djjeck_count)
            tour_candidates = far_reds
            priority_mode = True
    elif game.djjeck_cleanup:
        here_pc = path_costs(game, here)
        near_reds = [
            nid for nid in valid_targets
            if nid in red_set and est_travel_secs(here_pc.get(nid, (1e18, 0))[0], s) <= 180
        ]
        if near_reds:
            log.info("Pulizia post-djjeck: prendo %d suoi pianeti ancora vicini (<=180s)", len(near_reds))
            tour_candidates = near_reds
            priority_mode = True
        else:
            game.djjeck_cleanup = False
    elif "kio" in enabled and len(valid_targets) >= 6:
        kio_nodes = [
            sh.get("next_hop_node_id") or sh.get("current_node_id")
            for sh in game.kio_ships()
            if sh.get("next_hop_node_id") or sh.get("current_node_id")
        ]
        if kio_nodes:
            kio_pc = path_costs(game, kio_nodes[0])
            far_targets = [
                nid for nid in valid_targets
                if nid in kio_set or kio_pc.get(nid, (1e18, 0))[0] > 125
            ]
            if far_targets:
                if len(far_targets) < len(valid_targets):
                    log.info("Cuscinetto Kio (%s): lascio %d pianeti vicini a Kio come esca e parto dai più lontani",
                             kio_nodes[0], len(valid_targets) - len(far_targets))
                tour_candidates = far_targets

    if help_kio and tour_candidates:
        kio_nodes_hk = [
            sh.get("next_hop_node_id") or sh.get("current_node_id")
            for sh in game.kio_ships()
            if sh.get("next_hop_node_id") or sh.get("current_node_id")
        ]
        kio_ref_hk = kio_nodes_hk[0] if kio_nodes_hk else (by_color["kio"][0] if by_color["kio"] else None)
        white_set = set(by_color["white"])
        non_white_cands = [nid for nid in tour_candidates if nid not in white_set]
        if kio_ref_hk is not None and len(non_white_cands) > 15:
            kio_pc_hk = path_costs(game, kio_ref_hk)
            non_white_cands.sort(key=lambda nid: (kio_pc_hk.get(nid, (1e18, 0))[0], nid))
            tour_candidates = non_white_cands[:15]
            log.info("Help Kio (--help-kio): conquisto prima i %d bersagli non-bianchi più vicini a Kio (%s) per attirarla sui miei pianeti",
                     len(tour_candidates), kio_ref_hk)
        elif kio_ref_hk is not None and not non_white_cands and len(tour_candidates) > 1:
            kio_pc_hk = path_costs(game, kio_ref_hk)
            tour_candidates.sort(key=lambda nid: (kio_pc_hk.get(nid, (1e18, 0))[0], nid))
            tour_candidates = [tour_candidates[0]]
            log.info("Help Kio (--help-kio): rivendico il pianeta bianco più vicino a Kio (%s -> %s) così lo conquista subito!",
                     kio_ref_hk, tour_candidates[0])

    if not priority_mode and reoptimize_wps and needed_wps:
        here_pc = path_costs(game, here)
        near_wps = [
            (est_travel_secs(here_pc.get(wp, (1e18, 0))[0], s), wp)
            for wp in needed_wps
        ]
        near_wps = [(sec, wp) for sec, wp in near_wps if sec <= 90]
        if near_wps:
            wp_sec, wp_near = min(near_wps)
            log.info("Waypoint %s molto vicino (~%.0fs): lo imposto al volo!", wp_near, wp_sec)
            if go(game, wp_near, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
                return

    tour_nodes = list(dict.fromkeys(tour_candidates))
    stamina_wait = game.attack_wait_secs(s)
    white_only = bool(tour_nodes) and all(nid in by_color["white"] for nid in tour_nodes)

    # Intercettazione opportunistica gratis di Kio con cariche pronte solo se rapidissima e su nostri pianeti
    kio_intercept_wps = nav_wps if camp_kio else saved_wps
    kio_trap_set = set() if camp_kio else kio_all_lv0
    if tour_nodes and stamina_wait <= 60 and "kio" in enabled and not game.djjeck_purge:
        if has_fast_kio_intercept(game, s, here, kio_intercept_wps, my_nodes, sancts,
                                  allow_any_target=False, max_direct_s=90.0, max_wp_s=75.0,
                                  trap_nodes=kio_trap_set):
            intercept_kio(game, kio_intercept_wps, enabled=enabled, allow_any_target=False,
                          max_direct_s=90.0, max_wp_s=75.0, trap_nodes=kio_trap_set,
                          desired_wps=protected_wps or None, protected_wps=protected_wps)
            return

    if tour_nodes and not white_only and stamina_wait > 60:
        if camp_kio and has_kio_loot_raid(
            game, s, here, saved_wps, sancts, threshold_ratio=kio_loot_ratio
        ):
            raid_kio_loot(
                game, saved_wps, desired_wps=protected_wps or None,
                protected_wps=protected_wps, threshold_ratio=kio_loot_ratio, max_hits=kio_loot_hits,
            )
            return
        if reoptimize_wps and needed_wps:
            tour_wp, _, _ = plan_tour(game, here, needed_wps, saved_wps=nav_wps, ship=s)
            wp_next = tour_wp[0]
            log.info("Stamina in ricarica (~%.0fs): sfrutto l'attesa per impostare waypoint %s", stamina_wait, wp_next)
            go(game, wp_next, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
            return
        if "kio" in enabled and not camp_kio and has_fast_kio_intercept(
            game, s, here, saved_wps, my_nodes, sancts,
            allow_any_target=True, max_direct_s=200.0, max_wp_s=150.0, trap_nodes=kio_all_lv0,
        ):
            log.info("Stamina in ricarica (~%.0fs): intercetto gratis MFNB #134 facilmente raggiungibile!", stamina_wait)
            intercept_kio(game, saved_wps, enabled=enabled, allow_any_target=True,
                          max_direct_s=200.0, max_wp_s=150.0, trap_nodes=kio_all_lv0,
                          desired_wps=protected_wps or None, protected_wps=protected_wps)
            return
        if help_kio and _help_kio_step(
            game, s, here, by_color, own_map, sancts, occupied_by, unattackable,
            nav_wps, desired_wps, reoptimize_wps, protected_wps, allow_park=False, enabled=enabled,
        ):
            return
        if downgrade_planets and not help_kio:
            high_planets = [
                nid for nid, mp in game.my_planets().items()
                if (mp.get("level") or 0) > 0 and time.time() >= game.skip_until.get(nid, 0)
            ]
            if high_planets:
                tour_dn, _, _ = plan_tour(game, here, high_planets, saved_wps=nav_wps, ship=s)
                dn = tour_dn[0]
                log.info("Stamina in ricarica (~%.0fs): sfrutto l'attesa per portare %s a livello 0", stamina_wait, dn)
                go(game, dn, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
                if not game.downgrade_planet(dn, target_level=0):
                    game.skip_until[dn] = time.time() + 900
                return
        elif not help_kio:
            low_planets = [
                nid for nid, mp in game.my_planets().items()
                if (mp.get("level") or 0) < 5 and time.time() >= game.skip_until.get(nid, 0)
            ]
            if low_planets and os.getenv("UPGRADE_MY_PLANETS", "1").lower() not in ("0", "false", "no"):
                tour_up, _, _ = plan_tour(game, here, low_planets, saved_wps=nav_wps, ship=s)
                up = tour_up[0]
                log.info("Stamina in ricarica (~%.0fs): sfrutto l'attesa per potenziare %s a livello 5", stamina_wait, up)
                go(game, up, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
                if not game.terraform(up, max_level=5):
                    game.skip_until[up] = time.time() + 900
                return
        if gray_qty < s["hold"] * 0.85 and sources:
            non_empty = [src for src in sources if game.planet_inventory_gray(src) > 0]
            if non_empty:
                tour_src, _, _ = plan_tour(game, here, non_empty, saved_wps=nav_wps, ship=s)
                src = tour_src[0]
                log.info("Stamina in ricarica (~%.0fs): sfrutto l'attesa per ricaricare palle grigie @ %s",
                         stamina_wait, src)
                go(game, src, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
                game.load_gray(src)
                return

    if not tour_nodes and camp_kio and stamina_wait > 60 and has_kio_loot_raid(
        game, s, here, saved_wps, sancts, threshold_ratio=kio_loot_ratio
    ):
        raid_kio_loot(
            game, saved_wps, desired_wps=protected_wps or None,
            protected_wps=protected_wps, threshold_ratio=kio_loot_ratio, max_hits=kio_loot_hits,
        )
        return
    if not tour_nodes and "kio" in enabled and not camp_kio and has_fast_kio_intercept(
        game, s, here, saved_wps, my_nodes, sancts,
        allow_any_target=True, max_direct_s=200.0, max_wp_s=150.0, trap_nodes=kio_all_lv0,
    ):
        intercept_kio(game, saved_wps, enabled=enabled, allow_any_target=True,
                      max_direct_s=200.0, max_wp_s=150.0, trap_nodes=kio_all_lv0,
                      desired_wps=protected_wps or None, protected_wps=protected_wps)
        return
    if not tour_nodes and reoptimize_wps and needed_wps:
        tour_wp, tot_wp, _ = plan_tour(game, here, needed_wps, saved_wps=nav_wps, ship=s)
        wp_next = tour_wp[0]
        log.info("Nessun pianeta nemico rimasto: imposto waypoint mancante %s (~%.0fs totali)", wp_next, tot_wp)
        go(game, wp_next, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
        return
    if not tour_nodes:
        if help_kio:
            if _help_kio_step(
                game, s, here, by_color, own_map, sancts, occupied_by, unattackable,
                nav_wps, desired_wps, reoptimize_wps, protected_wps, allow_park=True, enabled=enabled,
            ):
                return
            log.info('Help Kio (--help-kio): nessun altro pianeta da preparare, attendo 60s')
            game.reload_galaxy()
            time.sleep(60)
            return
        if downgrade_planets:
            high_planets = [
                nid for nid, mp in game.my_planets().items()
                if (mp.get("level") or 0) > 0 and time.time() >= game.skip_until.get(nid, 0)
            ]
            if high_planets:
                tour_dn, tot_dn, _ = plan_tour(game, here, high_planets, saved_wps=nav_wps, ship=s)
                dn = tour_dn[0]
                mp = game.planet(dn, refresh=True)
                log.info('Downgrade pianeti: %d propri sopra livello 0 (%s). Abbasso %s (%s, lv=%s), ~%.0fs totali',
                         len(high_planets), tour_dn[:6], dn, mp.get('name'), mp.get('level'), tot_dn)
                go(game, dn, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
                if not game.downgrade_planet(dn, target_level=0):
                    log.warning('Downgrade su %s incompleto: pausa 15 min prima di riprovare', dn)
                    game.skip_until[dn] = time.time() + 900
                return
        else:
            low_planets = [
                nid for nid, mp in game.my_planets().items()
                if (mp.get("level") or 0) < 5 and time.time() >= game.skip_until.get(nid, 0)
            ]
            if low_planets and os.getenv("UPGRADE_MY_PLANETS", "1").lower() not in ("0", "false", "no"):
                tour_up, tot_up, _ = plan_tour(game, here, low_planets, saved_wps=nav_wps, ship=s)
                up = tour_up[0]
                mp = game.planet(up, refresh=True)
                log.info('Fine giro: %d pianeti propri sotto livello 5 (%s). Potenzio %s (%s, lv=%s), ~%.0fs totali',
                         len(low_planets), tour_up[:6], up, mp.get('name'), mp.get('level'), tot_up)
                go(game, up, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps)
                if not game.terraform(up, max_level=5):
                    log.warning('Terraform su %s incompleto: pausa 15 min prima di riprovare', up)
                    game.skip_until[up] = time.time() + 900
                return
        log.info('Nessun bersaglio valido (%s): attendo 60s', ",".join(sorted(enabled)))
        game.reload_galaxy()
        time.sleep(60)
        return

    cur_set = set(valid_targets)
    if game.known_targets:
        added = cur_set - game.known_targets
        if added:
            log.info('Rilevati %d nuovi pianeti (%s): %s -> ricalcolo percorso!',
                     len(added), ",".join(sorted(enabled)), sorted(added))
    game.known_targets = cur_set

    tour, total_cost, all_costs = plan_tour(game, here, tour_nodes, saved_wps=nav_wps, ship=s)
    t = tour[0]
    valid_set = set(valid_targets)
    kind = next((c for c in ALL_COLORS if t in by_color[c]), "waypoint") if t in valid_set else "waypoint"

    est_step_cost = int(os.getenv("EST_BALLS_PER_CONQUEST", "6000"))
    plan = build_checkpoints(game, here, tour, by_color, sources, all_costs, gray_qty, s['hold'],
                             est_step_cost, saved_wps=nav_wps, ship=s)
    n_refills = sum(1 for step in plan if step[0] == "refill")
    steps_fmt = []
    for step in plan[:10]:
        if step[0] == "refill":
            steps_fmt.append(f"[RIFORNIMENTO@{step[1]}]")
        else:
            _, pid, scost, is_w, is_g = step
            tag = "(claim~" + str(scost) + ")" if is_w else ("(G)" if is_g else "")
            steps_fmt.append(f"{pid}{tag}")
    preview = " -> ".join(steps_fmt)
    if len(plan) > 10:
        preview += f" -> ... (+{len(plan) - 10})"
    log.info('Percorso ottimale (%d pianeti, %d checkpoint gray, tempo stimato ~%.0fs): %s',
             len(tour), n_refills, total_cost, preview)

    # Se il primo step pianificato è un checkpoint di rifornimento, eseguilo ora
    if plan and plan[0][0] == "refill":
        src = plan[0][1]
        if game.planet_inventory_gray(src) > 0:
            log.info('Checkpoint ricarica @ %s (detour %.0f)', src, plan[0][2])
            if go(game, src, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
                game.load_gray(src)
        else:
            # fallback su qualsiasi fonte disponibile con inventario > 0
            for _, alt in sorted((pick_best_source(game, here, t, [x], all_costs)[0], x) for x in sources):
                if game.planet_inventory_gray(alt) > 0:
                    log.info('Checkpoint ricarica @ %s (fonte %s vuota)', alt, src)
                    if go(game, alt, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
                        game.load_gray(alt)
                    break

    log.info('Prossima tappa: %s (%s) costo %.0f, %s salti', t, kind, *all_costs[here].get(t, (0, 0)))

    if reoptimize_wps and needed_wps:
        s_cur = game.ship()
        cur_n = s_cur["current_node_id"]
        _, j_wp = my_best_eta(game, s_cur, cur_n, t, nav_wps)
        if j_wp is None:
            needed_set = set(needed_wps)
            for hop in shortest_path_nodes(game, cur_n, t)[1:-1]:
                if hop in needed_set:
                    log.info("Waypoint %s sulla strada verso %s: lo salvo di passaggio!", hop, t)
                    if go(game, hop, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
                        if hop in valid_set:
                            conquer_on_route(game, hop, enabled, downgrade=downgrade_planets or help_kio)
                        return
                    break

    if "red" in enabled and kind != "red":
        s_cur = game.ship()
        cur_n = s_cur["current_node_id"]
        _, j_wp = my_best_eta(game, s_cur, cur_n, t, nav_wps)
        if j_wp is None:
            for hop in shortest_path_nodes(game, cur_n, t)[1:-1]:
                if hop in red_set and hop in valid_set:
                    log.info("Pianeta di djjeck (%s) sulla strada verso %s: lo conquisto al volo!", hop, t)
                    if go(game, hop, nav_wps, desired_wps, reoptimize=reoptimize_wps, protected_wps=protected_wps):
                        conquer_on_route(game, hop, {"red"}, downgrade=downgrade_planets or help_kio)
                        return
                    break

    if not go(game, t, nav_wps, desired_wps, reoptimize=reoptimize_wps, watch_kio=False, protected_wps=protected_wps):
        return
    if kind == 'waypoint':
        log.info('Tappa solo waypoint %s completata, proseguo il giro', t)
        return
    ok = False
    if kind == 'white':
        try:
            game.claim(t)            # libero: claim + nome insulto [REDACTED]#189
            ok = True
        except ApiError as e:
            log.error('Claim fallito: %s', e)
            msg = e.message.lower()
            if any(w in msg for w in ('ball', 'enough', 'insufficient', 'cost', 'afford')):
                log.warning('Claim troppo costoso (%s): sospendo i pianeti bianchi per 30 min', e.message)
                game.skip_whites_until = time.time() + 1800
            else:
                game.skip.add(t)
    else:
        if kind == 'kio' and not game.clear_kio_mfnb(t):
            ok = False
        else:
            ok = bool(game.conquer(t))
        if ok:
            try:
                game.rename(t)
            except ApiError as e:
                log.warning('Rinomina %s fallita: %s', t, e.message)
    if ok:
        p_now = game.planet(t, refresh=True)
        if p_now.get("ball_color") == "gray":
            game.load_gray_if_any(t)
        if downgrade_planets or help_kio:
            if (p_now.get("level") or 0) > 0:
                log.info('Pianeta %s a livello %s > 0: abbasso fino a livello 0 prima di ripartire',
                         t, p_now.get('level'))
                game.downgrade_planet(t, target_level=0)
        elif kind in TERRAFORM_COLORS or (p_now.get("level") or 0) < 5:
            log.info('Pianeta %s a livello %s < 5: potenzio fino a livello 5 prima di ripartire',
                     t, p_now.get('level'))
            game.terraform(t, max_level=5)
        if kind == 'white':
            game.reload_galaxy()     # la mappa si espande con nuovi pianeti bianchi
    s_after = game.ship()
    if s_after["hp"] < s_after["hull"]:
        game.repair()


def parse_targets(raw):
    items = [x.strip().lower() for x in raw.split(",") if x.strip()]
    if "all" in items:
        return list(ALL_COLORS)
    invalid = [x for x in items if x not in ALL_COLORS]
    if invalid or not items:
        raise argparse.ArgumentTypeError(f"Valori validi: {', '.join(ALL_COLORS)}, all (ricevuto: {raw!r})")
    return items


def main():
    parser = argparse.ArgumentParser(description="Bot Norelec: conquista e gestione pianeti.")
    parser.add_argument(
        "targets_pos",
        nargs="?",
        type=parse_targets,
        help="Scorciatoia posizionale per --targets (es: yellow,red)",
    )
    parser.add_argument(
        "-t", "--targets",
        type=parse_targets,
        default=None,
        help="Tipi di pianeta da prendere: white, yellow, red, kio, all (default: yellow,kio; rossi e white esclusi)",
    )
    parser.add_argument("-u", "--username", help="Username di gioco (sovrascrive GAME_USERNAME in .env)")
    parser.add_argument("-p", "--password", help="Password di gioco (sovrascrive GAME_PASSWORD in .env)")
    parser.add_argument("--setup-waypoints", action="store_true",
                        help="Visita e salva subito tutti i waypoint mancanti prima di iniziare le conquiste")
    parser.add_argument("--reoptimize-waypoints", action="store_true",
                        help="Ricalcola i 16 waypoint custom ottimali e li sostituisce uno alla volta mentre conquista")
    parser.add_argument("--prioritize-djjeck", action="store_true",
                        help="Dà priorità assoluta a conquistare tutti i pianeti di djjeck (red) prima di ogni altro target")
    parser.add_argument("--camp-kio", action="store_true",
                        help="Dedica 1 waypoint su Kio: abbattimento prioritario >1 HP (ricarica/riattacco) e razzia mirata da 3 colpi >75%% nei cooldown")
    parser.add_argument("--downgrade-planets", action="store_true",
                        help="Fa il giro di tutti i pianeti posseduti (più eventuali target -t) e li porta al livello minimo possibile (0)")
    parser.add_argument("--help-kio", action="store_true",
                        help="Aiuta Kio a conquistare più pianeti possibili: abbassa propri e nemici a lv 0, potenzia i suoi grigi a lv 5, non lo attacca e parcheggia nei santuari in attesa")
    parser.add_argument("--max-claim-planets", type=int, default=None,
                        help="Conquista i pianeti bianchi (white) solo quando possiedi al massimo N pianeti (default: automatico in base alla stiva, ~37 con 120k)")
    args = parser.parse_args()
    downgrade_planets = args.downgrade_planets or os.getenv("DOWNGRADE_PLANETS", "").lower() in ("1", "true", "yes")
    help_kio = args.help_kio or os.getenv("HELP_KIO", "").lower() in ("1", "true", "yes")
    max_claim_planets = args.max_claim_planets if args.max_claim_planets is not None else int(os.getenv("MAX_CLAIM_PLANETS", "0") or 0)
    if args.targets is None:
        if args.targets_pos:
            args.targets = args.targets_pos
        elif os.getenv("BOT_TARGETS", "").strip():
            args.targets = parse_targets(os.getenv("BOT_TARGETS"))
        elif downgrade_planets or help_kio:
            args.targets = []
        else:
            args.targets = parse_targets("yellow,kio")
    reopt = args.reoptimize_waypoints or os.getenv("REOPTIMIZE_WAYPOINTS", "").lower() in ("1", "true", "yes")
    prio_djjeck = args.prioritize_djjeck or os.getenv("PRIORITIZE_DJJECK", "").lower() in ("1", "true", "yes")
    camp_kio = (args.camp_kio or os.getenv("CAMP_KIO", "").lower() in ("1", "true", "yes")) and not help_kio

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    client = Client(os.getenv("GAME_URL", "https://norelecbot.norelec.it/"), Auth(args.username, args.password))
    game = Game(client)
    log.info("Loggato come %s (id %s), nave %s | target selezionati: %s | reoptimize_wp=%s | prioritize_djjeck=%s | camp_kio=%s | downgrade_planets=%s | help_kio=%s | max_claim=%s",
             game.me["username"], game.player_id, game.ship_id, ",".join(args.targets) or "nessuno",
             reopt, prio_djjeck, camp_kio, downgrade_planets, help_kio, max_claim_planets or "auto")
    if args.setup_waypoints:
        saved = {w["node_id"] for w in game.waypoints()}
        kio_ids = [nid for nid, o in game.ownership().items() if o == KIO_OWNER_ID] if camp_kio else []
        kio_camp_wp = pick_kio_camp_waypoint(game, kio_ids, saved_wps=saved) if camp_kio else None
        protected_wps = {kio_camp_wp} if kio_camp_wp is not None else set()
        desired = compute_target_waypoints(
            game, MAX_CUSTOM_WAYPOINTS, reoptimize=reopt,
            fixed_custom=(kio_camp_wp,) if kio_camp_wp is not None else (),
        )
        nav_setup = saved - protected_wps
        missing = [w for w in desired if w not in saved]
        if missing:
            tour_wp, _, _ = plan_tour(game, game.ship()["current_node_id"], missing, saved_wps=nav_setup, ship=game.ship())
            log.info("Setup waypoint (%d mancanti): %s", len(tour_wp), tour_wp)
            for wp in tour_wp:
                if stop or (game.waypoint_limit_reached and not reopt and wp not in protected_wps):
                    break
                go(game, wp, nav_setup, desired, reoptimize=reopt, protected_wps=protected_wps)
                saved = {w["node_id"] for w in game.waypoints()}
                nav_setup = saved - protected_wps
    while not stop:
        try:
            cycle(game, args.targets, reoptimize_wps=reopt, prioritize_djjeck=prio_djjeck,
                  camp_kio=camp_kio, downgrade_planets=downgrade_planets, help_kio=help_kio,
                  max_claim_planets=max_claim_planets)
        except ApiError as e:
            log.error("Errore API: %s — pausa 30s", e)
            time.sleep(30)
        except Exception:
            log.exception("Errore inatteso — pausa 30s")
            time.sleep(30)
    log.info("Bot terminato")


if __name__ == "__main__":
    main()
