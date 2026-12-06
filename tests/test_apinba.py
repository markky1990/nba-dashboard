"""API-NBA fallback while ESPN refuses the site: schedule, results with ESPN player ids, the free plan's window and daily cap,
and moving a game onto ESPN's id when ESPN comes back."""
import datetime as dt, json, os, sqlite3, time
import pytest, requests
import apinba, espn, ingest, slate

TODAY = dt.datetime.now(dt.timezone.utc).date()

class R:
    def __init__(self, js): self.js = js; self.status_code = 200
    def raise_for_status(self): pass
    def json(self): return self.js

def game(i, home, away, start, short=3, hp=100, ap=90):
    return dict(id=i, date=dict(start=start), status=dict(short=short), teams=dict(home=dict(code=home), visitors=dict(code=away)),
                scores=dict(home=dict(points=hp), visitors=dict(points=ap)))

def stat(pid, first, last, code, mins, pts=10, reb=5, ast=3):
    return dict(player=dict(id=pid, firstname=first, lastname=last), team=dict(code=code), min=str(mins), points=pts, totReb=reb, assists=ast,
                steals=1, blocks=0, turnovers=2, tpm=1, plusMinus="+4")

@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path)); monkeypatch.setenv("APISPORTS_KEY", "k")
    c = sqlite3.connect(tmp_path / "nba.db"); c.executescript(ingest.SCHEMA); ingest.ensure_columns(c)
    c.execute("INSERT INTO games(game_id,date,season,season_type,home_id,home,away_id,away,home_pts,away_pts) VALUES('e1','2026-11-01','2027',2,'6','DAL','24','SA',1,2)")
    c.executemany("INSERT INTO player_games(game_id,player_id,player,team_id,team,opp,home,date,season,starter,min,pts,reb,ast,stl,blk,tov,fg3m,plusminus) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  [("e1", "5041939", "Cooper Flagg", "6", "DAL", "SA", 1, "2026-11-01", "2027", 1, 35, 20, 7, 4, 1, 1, 2, 1, 3),
                   ("e1", "4896372", "Walter Clayton Jr.", "6", "DAL", "SA", 1, "2026-11-01", "2027", 0, 20, 8, 2, 3, 0, 0, 1, 1, 0)])
    c.commit(); return c

def fake_api(monkeypatch, games_by_day, stats_by_game, calls):
    def get(url, params=None, headers=None, timeout=None):
        calls.append((url, dict(params)))
        if url.endswith("/games"): return R(dict(errors=[], response=games_by_day.get(params["date"], [])))
        return R(dict(errors=[], response=stats_by_game.get(params["game"], [])))
    monkeypatch.setattr(requests, "get", get)

def test_results_use_espn_player_ids_and_espn_team_codes(db, monkeypatch):
    start = (TODAY).isoformat() + "T00:30:00.000Z"; calls = []
    fake_api(monkeypatch, {TODAY.isoformat(): [game(7, "DAL", "SAS", start)]},
             {7: [stat(1, "C.", "Flagg", "DAL", 38), stat(2, "W.", "Clayton Jr.", "DAL", 22), stat(3, "New", "Guy", "SAS", 30)]}, calls)
    d = dt.datetime.fromisoformat(start.replace(".000Z", "+00:00")).astimezone(apinba.ET).date()
    out = apinba.ingest(db, d, d)
    assert out["new"] == 1
    g = db.execute("SELECT game_id, home, away, home_id FROM games WHERE game_id LIKE 'A%'").fetchone()
    assert tuple(g) == ("A7", "DAL", "SA", "6")
    pids = dict(db.execute("SELECT player, player_id FROM player_games WHERE game_id='A7'").fetchall())
    assert pids["C. Flagg"] == "5041939" and pids["W. Clayton Jr."] == "4896372" and pids["New Guy"] == "A3"
    n = len(calls); apinba.ingest(db, d, d); assert len(calls) == n                  # stored, and a finished day is never asked for again

def test_never_asks_outside_the_free_window_or_past_the_daily_cap(db, monkeypatch):
    calls = []; fake_api(monkeypatch, {}, {}, calls)
    assert apinba.games_utc_day(TODAY - dt.timedelta(days=5)) == [] and calls == []
    c = apinba._db(); c.execute("INSERT OR REPLACE INTO apinba_calls VALUES(?,?)", (TODAY.isoformat(), apinba.DAILY_CAP)); c.commit()
    with pytest.raises(apinba.Unavailable): apinba.games_utc_day(TODAY)
    assert calls == []

def test_schedule_and_results_switch_to_api_nba_when_espn_refuses(db, monkeypatch):
    espn._state.update(until=time.time() + 600, pause=900)
    monkeypatch.setattr(apinba, "upcoming", lambda days=2: ["from api"]); assert slate.upcoming(2) == ["from api"]
    monkeypatch.setattr(apinba, "ingest", lambda con, s, e: dict(new=0, source="API-NBA")); assert ingest.run(TODAY, TODAY)["source"] == "API-NBA"
    espn._state.update(until=0.0, pause=0.0)

def test_espn_copy_replaces_ours_without_doubling(db):
    db.execute("INSERT INTO games(game_id,date,home,away) VALUES('A9','2026-12-05','DAL','SA')")
    db.execute("INSERT INTO player_games(game_id,player_id,player,team,date) VALUES('A9','5041939','Cooper Flagg','DAL','2026-12-05')")
    db.execute("CREATE TABLE IF NOT EXISTS pick_log(id INTEGER PRIMARY KEY, game_id TEXT, player_id TEXT)"); db.execute("INSERT INTO pick_log(game_id,player_id) VALUES('A9','5041939')")
    db.execute("CREATE TABLE IF NOT EXISTS combo_log(id INTEGER PRIMARY KEY, legs TEXT)"); db.execute("INSERT INTO combo_log(legs) VALUES(?)", (json.dumps([dict(game_id="A9")]),))
    apinba.rekey(db, "A9", "401999"); db.commit()
    assert db.execute("SELECT count(*) FROM games WHERE game_id='A9'").fetchone()[0] == 0 and db.execute("SELECT count(*) FROM player_games WHERE game_id='A9'").fetchone()[0] == 0
    assert db.execute("SELECT game_id FROM pick_log").fetchone()[0] == "401999" and '"401999"' in db.execute("SELECT legs FROM combo_log").fetchone()[0]
