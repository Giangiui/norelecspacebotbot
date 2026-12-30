"""Rinomina i pianeti propri (esclusa la capitale) con coordinate polari '<DIR>-<DIST> <COMUNE>' (solo nome) e '★ ' ai waypoint.

Se ci sono più pianeti degli insulti base disponibili, numera automaticamente in romano (II, III, ...).

Uso:
    python3 rename_planets.py --dry-run      # anteprima senza modifiche
    python3 rename_planets.py --rebalance    # sostituisce i pianeti numerati II/III/IV+ con insulti liberi
    python3 rename_planets.py --all          # riassegna tutti i pianeti (esclusa capitale)
"""
import argparse
import os

from bot.actions import Game
from bot.auth import Auth
from bot.client import ApiError, Client
from bot.names import compute_rename_plan

WP_SYM = os.getenv("WAYPOINT_SYMBOL", "★").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Mostra cosa verrebbe rinominato senza inviare PUT")
    ap.add_argument("--rebalance", action="store_true", help="Riassegna i pianeti numerati II/III/IV+ con insulti liberi")
    ap.add_argument("--all", action="store_true", help="Riassegna tutti i pianeti propri (esclusa la capitale)")
    args = ap.parse_args()

    client = Client("https://norelecbot.norelec.it", Auth(), jitter=(0.1, 0.25))
    game = Game(client)
    mine = game.my_planets()
    wp_nodes = {w["node_id"] for w in game.waypoints()}
    g = game.graph()
    graph_names = [(n.get("name") or "").strip() for n in g.values() if n.get("name")]
    coords_by_id = {nid: (n.get("x", 0.0), n.get("y", 0.0)) for nid, n in g.items()}

    todo, plan = compute_rename_plan(
        mine,
        wp_nodes,
        graph_names=graph_names,
        coords_by_id=coords_by_id,
        wp_sym=WP_SYM,
        rebalance=args.rebalance,
        force_all=args.all,
    )
    print(f"Pianeti propri: {len(mine)} | Waypoint attivi: {len(wp_nodes)} | Da aggiornare: {len(todo)}")

    for p in todo:
        pid = p["node_id"]
        old = (p.get("name") or "").strip()
        new_name = plan[pid]
        if new_name == old:
            continue
        if args.dry_run:
            print(f"[DRY-RUN] {pid:>3}: {old!r} -> {new_name!r}")
        else:
            try:
                game.rename(pid, new_name)
                print(f"[OK] {pid:>3}: {old!r} -> {new_name!r}")
            except ApiError as e:
                print(f"[ERR] {pid:>3}: {old!r} -> {new_name!r} ({e.message})")


if __name__ == "__main__":
    main()
