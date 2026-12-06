"""
Alineaciones de FotMob: formación de cada equipo y posición real de cada titular, partido a partido.
Sirve para los 5 repos (detecta en cuál está). Es incremental: solo descarga los partidos nuevos.

Guarda en data/:
  lineups.csv           -> una fila por titular y partido (liga, partido, fecha, equipo, formación,
                           jugador, positionId, minutos aproximados)
  player_positions.csv  -> por jugador: posición más jugada, % de minutos ahí y desglose
  team_formations.csv   -> por equipo: formación más usada, % de partidos y desglose
"""
import json
import os
import re
import time

import pandas as pd
from curl_cffi import requests

# Ligas de cada repo (id FotMob). El repo se detecta con GITHUB_REPOSITORY.
REPOS = {
    "fotmob-ekstraklasa": {"ekstraklasa": 196},
    "fotmob-czech-1liga": {"czech": 122},
    "fotmob-slovakia": {"slovakia": 176},
    "fotmob-top5": {"premier_league": 47, "laliga": 87, "serie_a": 55, "bundesliga": 54, "ligue_1": 53},
    "fotmob-ligas": {"serie_b": 86, "laliga2": 140, "primeira_liga": 61, "eliteserien": 59,
                     "allsvenskan": 67, "superligaen": 46, "veikkausliiga": 51},
}
OUT = "data"
MAX_NEW = 2500  # tope de partidos nuevos por ejecución

s = requests.Session(impersonate="chrome")


def get_json(urls):
    """Primero la API; si no, el JSON incrustado en la página (__NEXT_DATA__)."""
    for url in urls:
        try:
            r = s.get(url, timeout=30)
        except Exception as e:
            print(f"    error {url}: {e}")
            continue
        if r.status_code != 200:
            print(f"    {r.status_code} {url}")
            continue
        try:
            return r.json()
        except ValueError:
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
            if m:
                return json.loads(m.group(1))
    return None


def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def finished_matches(league_id):
    j = get_json([f"https://www.fotmob.com/api/data/leagues?id={league_id}",
                  f"https://www.fotmob.com/api/leagues?id={league_id}",
                  f"https://www.fotmob.com/leagues/{league_id}/fixtures/x"])
    if j is None:
        return []
    out = {}
    for d in walk(j):
        if "id" in d and isinstance(d.get("home"), dict) and isinstance(d.get("away"), dict) \
                and isinstance(d.get("status"), dict):
            st = d["status"]
            if st.get("finished") and not st.get("cancelled"):
                out[str(d["id"])] = st.get("utcTime") or ""
    return sorted(out.items(), key=lambda x: x[1])


def int_or_none(v):
    try:
        return int(str(v).split(",")[0])
    except (TypeError, ValueError):
        return None


def minutes_of(p):
    perf = p.get("performance") or {}
    for ev in perf.get("substitutionEvents") or []:
        if "out" in str(ev.get("type", "")).lower():
            t = int_or_none(ev.get("time"))
            if t:
                return min(t, 90)
    return 90


def parse_lineup(j):
    """-> lista de filas (equipo, formación, jugador, posición, minutos) de los titulares."""
    lu = None
    for d in walk(j):
        if isinstance(d.get("homeTeam"), dict) and isinstance(d.get("awayTeam"), dict) and \
                ("starters" in d["homeTeam"] or "formation" in d["homeTeam"]):
            lu = d
            break
    rows = []
    if lu is not None:
        for side in ("homeTeam", "awayTeam"):
            t = lu[side]
            for p in t.get("starters") or []:
                rows.append(dict(team_id=t.get("id"), team=t.get("name"), formation=t.get("formation"),
                                 player_id=p.get("id"), player=p.get("name"),
                                 position_id=int_or_none(p.get("positionId")), minutes=minutes_of(p)))
        return rows
    # formato antiguo: lineup.lineup = [equipo local, visitante] con jugadores por líneas
    for d in walk(j):
        if isinstance(d.get("lineup"), list) and len(d["lineup"]) == 2 and isinstance(d["lineup"][0], dict) \
                and "players" in d["lineup"][0]:
            for t in d["lineup"]:
                for p in walk(t.get("players")):
                    if "id" in p and ("positionId" in p or "role" in p):
                        rows.append(dict(team_id=t.get("teamId"), team=t.get("teamName"),
                                         formation=t.get("lineup"), player_id=int_or_none(p.get("id")),
                                         player=(p.get("name") or {}).get("fullName") if isinstance(p.get("name"), dict)
                                         else p.get("name"), position_id=int_or_none(p.get("positionId")),
                                         minutes=minutes_of(p)))
            break
    return rows


def summarise(lu):
    lu = lu.dropna(subset=["player_id", "position_id"]).copy()
    lu["player_id"] = lu["player_id"].astype(int)
    lu["position_id"] = lu["position_id"].astype(int)
    # jugadores
    pm = lu.groupby(["player_id", "position_id"])["minutes"].sum().reset_index()
    tot = pm.groupby("player_id")["minutes"].transform("sum")
    pm["share"] = pm["minutes"] / tot
    pm = pm.sort_values(["player_id", "minutes"], ascending=[True, False])
    rows = []
    for pid, g in pm.groupby("player_id"):
        rows.append(dict(player_id=pid, position=int(g.iloc[0]["position_id"]),
                         position_share=round(g.iloc[0]["share"], 3),
                         starts=int(lu[lu["player_id"] == pid]["match_id"].nunique()),
                         lineup_minutes=int(g["minutes"].sum()),
                         positions=";".join(f"{int(r.position_id)}:{r.share:.2f}" for r in g.itertuples())))
    players = pd.DataFrame(rows)
    # equipos
    tf = lu.drop_duplicates(["match_id", "team_id"])[["league", "team_id", "team", "match_id", "formation"]]
    tf = tf.dropna(subset=["formation"])
    teams = []
    for (lg, tid), g in tf.groupby(["league", "team_id"]):
        vc = g["formation"].value_counts()
        teams.append(dict(league=lg, team_id=int(tid), team=g["team"].iloc[-1], matches=len(g),
                          formation=vc.index[0], formation_share=round(vc.iloc[0] / len(g), 3),
                          formations=";".join(f"{f}:{n}" for f, n in vc.items())))
    return players, pd.DataFrame(teams)


def main():
    repo = os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1]
    leagues = REPOS.get(repo)
    if not leagues:
        raise SystemExit(f"Repo '{repo}' no configurado en REPOS.")
    os.makedirs(OUT, exist_ok=True)
    path = f"{OUT}/lineups.csv"
    old = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame(columns=["match_id"])
    done = set(old["match_id"].astype(str))
    new_rows, nuevos, fallos = [], 0, 0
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
            rows = parse_lineup(j) if j else []
            if not rows:
                fallos += 1
                print(f"   {mid}: sin alineación")
                if fallos == 5 and nuevos == 0 and j is not None:
                    print("   claves de la respuesta:", list(j)[:20])
            for r in rows:
                r.update(league=lg, match_id=mid, date=utc[:10])
            new_rows += rows
            nuevos += 1
            if nuevos % 25 == 0:
                print(f"   {nuevos} partidos…")
            time.sleep(0.8)
    lu = pd.concat([old, pd.DataFrame(new_rows)], ignore_index=True) if new_rows else old
    if lu.empty or "player_id" not in lu:
        raise SystemExit("No se ha podido leer ninguna alineación: revisa el log.")
    lu.to_csv(path, index=False)
    players, teams = summarise(lu)
    players.to_csv(f"{OUT}/player_positions.csv", index=False)
    teams.to_csv(f"{OUT}/team_formations.csv", index=False)
    print(f"Guardado: {lu['match_id'].nunique()} partidos, {len(players)} jugadores, {len(teams)} equipos "
          f"({len(new_rows)} filas nuevas, {fallos} partidos sin alineación)")


if __name__ == "__main__":
    main()
