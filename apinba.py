"""API-NBA (API-Sports, owner's free key, 100 requests a day): the game schedule and finished games' box scores while ESPN refuses the website.

Owner decision (6 Dec 2026): ESPN has refused the website since 3 Dec, so the schedule and results come from API-NBA, with ESPN kept as the
first choice whenever it answers. Everything is translated into the app's own shape (ESPN team abbreviations and, where the player is known,
ESPN player ids), so the rest of the app works unchanged. Games from here get ids starting with "A"; if ESPN later sends the same game,
`rekey` moves everything onto ESPN's id so nothing is counted twice.

Live scores are not taken from here: 100 requests a day is far too few to follow games every few seconds.
The free plan only reaches yesterday, today and tomorrow (UTC), so results must be collected every day; older days cannot be filled in here."""
import datetime as dt, json, os, re, sqlite3, time, unicodedata
from zoneinfo import ZoneInfo
import requests

BASE = "https://v2.nba.api-sports.io"
ET = ZoneInfo("America/New_York")
DAILY_CAP = 90                     # of the free plan's 100 a day (it resets at 00:00 UTC), so a few are always left spare
SCHEDULE_TTL = 3 * 3600            # a day's game list is asked for again at most every 3 hours (finished days: never again)
TEAM = {"SAS": "SA", "GSW": "GS", "NOP": "NO", "NYK": "NY", "UTA": "UTAH", "WAS": "WSH", "PHO": "PHX"}   # API-NBA code -> ESPN abbreviation
REAL = {"ATL","BOS","BKN","CHA","CHI","CLE","DAL","DEN","DET","GS","HOU","IND","LAC","LAL","MEM","MIA","MIL","MIN","NO","NY","OKC","ORL","PHI","PHX","POR","SAC","SA","TOR","UTAH","WSH"}

class Unavailable(RuntimeError):
    pass

def key(): return os.environ.get("APISPORTS_KEY", "")
def available(): return bool(key())

def _db():
    c = sqlite3.connect(os.path.join(os.environ.get("DATA_DIR", "data"), "nba.db"), timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS apinba_calls(day TEXT PRIMARY KEY, n INT)")
    c.execute("CREATE TABLE IF NOT EXISTS apinba_cache(k TEXT PRIMARY KEY, at REAL, body TEXT)")
    return c

def used_today(c=None):
    own = c is None; c = c or _db()
    try:
        r = c.execute("SELECT n FROM apinba_calls WHERE day=?", (dt.datetime.now(dt.timezone.utc).date().isoformat(),)).fetchone()
        return r[0] if r else 0
    finally:
        if own: c.close()

def _get(path, params, ttl=None):
    """One request (or a saved answer younger than `ttl`). Counts every request and never goes past DAILY_CAP."""
    if not available(): raise Unavailable("no APISPORTS_KEY")
    k = path + "?" + "&".join(f"{a}={b}" for a, b in sorted(params.items()))
    c = _db()
    try:
        hit = c.execute("SELECT at, body FROM apinba_cache WHERE k=?", (k,)).fetchone()
        if hit and (ttl is None or time.time() - hit[0] < ttl): return json.loads(hit[1])
        day = dt.datetime.now(dt.timezone.utc).date().isoformat()
        if used_today(c) >= DAILY_CAP: raise Unavailable("API-NBA daily allowance used")
        c.execute("INSERT INTO apinba_calls VALUES(?,1) ON CONFLICT(day) DO UPDATE SET n=n+1", (day,)); c.commit()   # counted before sending
        r = requests.get(BASE + path, params=params, headers={"x-apisports-key": key()}, timeout=30)
        r.raise_for_status(); js = r.json()
        if js.get("errors"): raise Unavailable(f"API-NBA: {js['errors']}")
        c.execute("INSERT OR REPLACE INTO apinba_cache VALUES(?,?,?)", (k, time.time(), json.dumps(js))); c.commit()
        return js
    finally:
        c.close()

def _abbr(code): a = TEAM.get(code, code); return a if a in REAL else None

def games_utc_day(d, final_ok=False):
    """Games whose tip-off falls on UTC day `d` (API-NBA keys days in UTC). A day whose games have all finished is never asked for again."""
    k = f"/games?date={d.isoformat()}"
    today = dt.datetime.now(dt.timezone.utc).date()
    c = _db()
    try: hit = c.execute("SELECT body FROM apinba_cache WHERE k=?", (k,)).fetchone()
    finally: c.close()
    if hit:
        js = json.loads(hit[0])
        if js.get("response") and all(g["status"]["short"] == 3 for g in js["response"]): return _games(js)
    if abs((d - today).days) > 1: return _games(json.loads(hit[0])) if hit else []      # the free plan only reaches yesterday..tomorrow: never ask outside it
    return _games(_get("/games", {"date": d.isoformat()}, ttl=SCHEDULE_TTL))

def _games(js):
    out = []
    for g in js.get("response") or []:
        h, a = _abbr(g["teams"]["home"]["code"]), _abbr(g["teams"]["visitors"]["code"])
        if not h or not a: continue                                        # All-Star and exhibition teams
        start = g["date"]["start"].replace(".000Z", "Z")
        out.append(dict(api_id=g["id"], game_id=f"A{g['id']}", start=start, status=g["status"]["short"], home=h, away=a,
                        date=dt.datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(ET).date().isoformat(),
                        home_pts=g["scores"]["home"].get("points"), away_pts=g["scores"]["visitors"].get("points")))
    return out

def games_et_day(d):
    """Games on US Eastern date `d` (evening games tip off on the next UTC day)."""
    seen, out = set(), []
    for u in (d, d + dt.timedelta(days=1)):
        try: day = games_utc_day(u)
        except Unavailable as e:
            if "plan" in str(e).lower(): continue          # the free plan only reaches yesterday..tomorrow: older or later days are skipped
            raise
        for g in day:
            if g["date"] == d.isoformat() and g["api_id"] not in seen: seen.add(g["api_id"]); out.append(g)
    return out

def upcoming(days=2):
    """Same shape as slate.upcoming (from ESPN): scheduled games for the next `days` US dates."""
    today = dt.datetime.now(ET).date(); out = []
    for i in range(days):
        for g in games_et_day(today + dt.timedelta(days=i)):
            out.append(dict(game_id=g["game_id"], start=g["start"], status="STATUS_SCHEDULED" if g["status"] == 1 else ("STATUS_FINAL" if g["status"] == 3 else "STATUS_IN_PROGRESS"),
                            date=g["date"], ou=None, spread_home=None, ml_home=None, ml_away=None, home=g["home"], away=g["away"], home_record=None, away_record=None))
    return out

def norm(name):
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)

def _player_map(con):
    """(normalised name, team) -> ESPN player id, and name -> id where the name is unique, from the games we already hold."""
    by_team, by_name = {}, {}
    rows = list(con.execute("SELECT player_id, player, team, max(date) FROM player_games GROUP BY player_id"))
    try: rows += [(pid, name, team, None) for pid, name, team in con.execute("SELECT player_id, player, team FROM rosters")]
    except sqlite3.OperationalError: pass
    rows = [r for r in rows if not str(r[0]).startswith("A")]               # only real ESPN ids; a player we could not match keeps "A" + his API-NBA id
    for pid, name, team, _ in rows:
        n = norm(name); by_team[(n, team)] = pid; by_name.setdefault(n, set()).add(pid)
        parts = str(name).split()
        if len(parts) >= 2: by_team[("init:" + norm(parts[0])[:1] + norm(" ".join(parts[1:])), team)] = pid     # "C. Flagg" style names
    return by_team, {n: next(iter(s)) for n, s in by_name.items() if len(s) == 1}

def _minutes(v):
    try: return float(str(v).split(":")[0]) + (float(str(v).split(":")[1]) / 60 if ":" in str(v) else 0)
    except (TypeError, ValueError): return 0.0

def box_rows(con, g, season):
    """player_games rows for one finished game, in the app's shape. Starters: each team's 5 players with the most minutes (API-NBA does not say)."""
    js = _get("/players/statistics", {"game": g["api_id"]})
    by_team, by_name = _player_map(con)
    team_ids = {r[0]: r[1] for r in con.execute("SELECT home, home_id FROM games UNION SELECT away, away_id FROM games")}
    stats = []
    for s in js.get("response") or []:
        team = _abbr(s["team"]["code"]); mins = _minutes(s.get("min"))
        if not team or mins <= 0: continue
        first, last = str(s["player"].get("firstname") or ""), str(s["player"].get("lastname") or "")
        name = f"{first} {last}".strip(); n = norm(name)
        pid = by_team.get((n, team)) or by_name.get(n) or by_team.get(("init:" + norm(first)[:1] + norm(last), team)) or f"A{s['player']['id']}"
        stats.append((team, mins, pid, name, s))
    starters = set()
    for t in {x[0] for x in stats}:
        starters |= {x[2] for x in sorted((x for x in stats if x[0] == t), key=lambda x: -x[1])[:5]}
    rows = []
    for team, mins, pid, name, s in stats:
        home = team == g["home"]; opp = g["away"] if home else g["home"]
        pm = str(s.get("plusMinus") or "0").replace("+", "")
        rows.append((g["game_id"], pid, name, team_ids.get(team, ""), team, opp, int(home), g["date"], season, int(pid in starters), mins,
                     int(s.get("points") or 0), int(s.get("totReb") or 0), int(s.get("assists") or 0), int(s.get("steals") or 0),
                     int(s.get("blocks") or 0), int(s.get("turnovers") or 0), int(s.get("tpm") or 0), int(pm) if pm.lstrip("-").isdigit() else 0))
    return rows

def season_of(d): return str(d.year + 1 if d.month >= 8 else d.year)        # ESPN's label: the 2026-27 season is "2027"

def ingest(con, start, end):
    """Store every finished game from US dates start..end that we do not hold yet (by date and teams, so an ESPN copy is never doubled)."""
    have = {(r[0], r[1], r[2]) for r in con.execute("SELECT date, home, away FROM games")}
    team_ids = {r[0]: r[1] for r in con.execute("SELECT home, home_id FROM games UNION SELECT away, away_id FROM games")}
    done = 0; d = start
    while d <= end:
        for g in games_et_day(d):
            if g["status"] != 3 or (g["date"], g["home"], g["away"]) in have: continue
            rows = box_rows(con, g, season_of(d))
            if not rows: continue
            con.execute("""INSERT OR REPLACE INTO games(game_id,date,date_utc,tip_utc,season,season_type,home_id,home,away_id,away,home_pts,away_pts)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (g["game_id"], g["date"], g["start"][:10], g["start"], season_of(d), 2,
                                                                team_ids.get(g["home"], ""), g["home"], team_ids.get(g["away"], ""), g["away"], g["home_pts"], g["away_pts"]))
            con.executemany("INSERT OR REPLACE INTO player_games(game_id,player_id,player,team_id,team,opp,home,date,season,starter,min,pts,reb,ast,stl,blk,tov,fg3m,plusminus) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            con.commit(); done += 1
        d += dt.timedelta(days=1)
    return dict(new=done, source="API-NBA", requests_today=used_today())

def rekey(con, a_id, espn_id):
    """ESPN has sent a game we stored from API-NBA: move picks, prices and projections onto ESPN's id and drop our copy of the box score
    (ESPN's own is stored instead), so the game is never counted twice."""
    for t, col in (("pick_log", "game_id"), ("projections", "game_id"), ("game_preds", "game_id"), ("odds_archive", "game_id"), ("book_lines", "game_id")):
        try: con.execute(f"UPDATE OR IGNORE {t} SET {col}=? WHERE {col}=?", (espn_id, a_id))
        except sqlite3.OperationalError: pass
    try:
        for i, legs in con.execute("SELECT id, legs FROM combo_log WHERE legs LIKE ?", (f'%"{a_id}"%',)).fetchall():
            con.execute("UPDATE combo_log SET legs=? WHERE id=?", (legs.replace(f'"{a_id}"', f'"{espn_id}"'), i))
    except sqlite3.OperationalError: pass
    con.execute("DELETE FROM player_games WHERE game_id=?", (a_id,)); con.execute("DELETE FROM games WHERE game_id=?", (a_id,))
