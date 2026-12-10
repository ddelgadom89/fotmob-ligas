"""
Mapa de tiros de FotMob, partido a partido: goles y xG de cabeza y a balón parado por jugador.
Sirve para todos los repos (usa REPOS de fotmob_lineups.py). Incremental: solo los partidos nuevos.

Guarda en data/:
  shots.csv         -> un tiro por fila (liga, partido, jugador, situación, tipo de remate, resultado, xG)
  player_shots.csv  -> por jugador: goles/xG de cabeza, goles/xG a balón parado, goles de córner y de falta
"""
import os
import time

import pandas as pd

from fotmob_lineups import REPOS, finished_matches, get_json, int_or_none, walk

OUT = "data"
MAX_NEW = 2500
SET_PIECE = {"fromcorner", "setpiece", "freekick", "throwinsetpiece"}  # sin penaltis


def parse_shots(j):
    seen, rows = set(), []
    for d in walk(j):
        if "shotType" in d and "situation" in d and "playerId" in d:
            key = d.get("id") or (d.get("playerId"), d.get("min"), d.get("x"), d.get("y"))
            if key in seen:
                continue
            seen.add(key)
            rows.append(dict(player_id=int_or_none(d.get("playerId")), player=d.get("playerName"),
                             team_id=int_or_none(d.get("teamId")), situation=str(d.get("situation") or ""),
                             shot_type=str(d.get("shotType") or ""), event=str(d.get("eventType") or ""),
                             xg=d.get("expectedGoals"), own_goal=bool(d.get("isOwnGoal"))))
    return rows


def summarise(sh):
    sh = sh[~sh["own_goal"].astype(bool)].dropna(subset=["player_id"]).copy()
    sh["player_id"] = sh["player_id"].astype(int)
    sh["xg"] = pd.to_numeric(sh["xg"], errors="coerce").fillna(0)
    sit, typ = sh["situation"].str.lower(), sh["shot_type"].str.lower()
    goal = sh["event"].str.lower().eq("goal")
    hdr, sp = typ.str.contains("head"), sit.isin(SET_PIECE)
    sh = sh.assign(shots=1, goals=goal.astype(int), headers=hdr.astype(int),
                   hdr_goals=(hdr & goal).astype(int), hdr_xg=sh["xg"].where(hdr, 0),
                   sp_shots=sp.astype(int), sp_goals=(sp & goal).astype(int), sp_xg=sh["xg"].where(sp, 0),
                   corner_goals=(sit.eq("fromcorner") & goal).astype(int),
                   fk_goals=(sit.eq("freekick") & goal).astype(int))
    cols = ["shots", "goals", "headers", "hdr_goals", "hdr_xg", "sp_shots", "sp_goals", "sp_xg",
            "corner_goals", "fk_goals"]
    out = sh.groupby(["league", "player_id"])[cols].sum().reset_index()
    names = sh.drop_duplicates(["league", "player_id"]).set_index(["league", "player_id"])["player"]
    out.insert(2, "player", [names.get((l, p)) for l, p in zip(out["league"], out["player_id"])])
    return out.round(3)


def main():
    repo = os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1]
    leagues = REPOS.get(repo)
    if not leagues:
        raise SystemExit(f"Repo '{repo}' no configurado en REPOS (fotmob_lineups.py).")
    os.makedirs(OUT, exist_ok=True)
    path = f"{OUT}/shots.csv"
    old = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame(columns=["match_id"])
    done = set(old["match_id"].astype(str))
    new_rows, nuevos, vacios = [], 0, 0
    for lg, lid in leagues.items():
        ms = finished_matches(lid)
        todo = [(m, t) for m, t in ms if m not in done]
        print(f"== {lg} ({lid}): {len(ms)} partidos terminados, {len(todo)} nuevos")
        for mid, utc in todo:
            if nuevos >= MAX_NEW:
                break
            j = get_json([f"https://www.fotmob.com/api/data/matchDetails?matchId={mid}",
                          f"https://www.fotmob.com/api/matchDetails?matchId={mid}",
                          f"https://www.fotmob.com/match/{mid}"])
            rows = parse_shots(j) if j else []
            if not rows:
                vacios += 1
                print(f"   {mid}: sin mapa de tiros")
                rows = [dict(player_id=None, situation="", shot_type="", event="", xg=None, own_goal=False)]
            for r in rows:
                r.update(league=lg, match_id=mid, date=utc[:10])
            new_rows += rows
            nuevos += 1
            if nuevos % 25 == 0:
                print(f"   {nuevos} partidos…")
            time.sleep(0.8)
    sh = pd.concat([old, pd.DataFrame(new_rows)], ignore_index=True) if new_rows else old
    if sh.empty or sh["player_id"].dropna().empty:
        raise SystemExit("No se ha podido leer ningún tiro: revisa el log.")
    sh.to_csv(path, index=False)
    ps = summarise(sh)
    ps.to_csv(f"{OUT}/player_shots.csv", index=False)
    real = sh.dropna(subset=["player_id"])
    print("Situaciones:", real["situation"].value_counts().to_dict())
    print("Tipos de remate:", real["shot_type"].value_counts().to_dict())
    print(f"Guardado: {sh['match_id'].nunique()} partidos, {len(real)} tiros, {len(ps)} jugadores "
          f"({nuevos} partidos nuevos, {vacios} sin mapa de tiros)")


if __name__ == "__main__":
    main()
