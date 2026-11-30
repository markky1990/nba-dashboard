"""Odds archive, closing-price lookup and the stricter edge rule."""
import datetime as dt, sqlite3
import odds, ingest

def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(odds, "DB", str(tmp_path / "o.db")); monkeypatch.setenv("ODDS_API_KEY", "k")
    con = sqlite3.connect(odds.DB); odds.init(con); return con

def _t(h): return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=h)).isoformat()

def test_closing_price_uses_last_snapshot_before_tip(tmp_path, monkeypatch):
    con = _db(tmp_path, monkeypatch)
    rows = [("g1", "p1", "pts", 24.5, "over", 1.90, "sportsbet", _t(-5)), ("g1", "p1", "pts", 24.5, "over", 1.80, "sportsbet", _t(-1)), ("g1", "p1", "pts", 24.5, "over", 1.95, "tab", _t(-1))]
    con.executemany("INSERT INTO odds_archive VALUES(?,?,?,?,?,?,?,?)", [(r[7], r[0], r[1], r[2], r[3], r[4], r[5], r[6]) for r in rows]); con.commit()
    c = odds.closing_price(con, "g1", "p1", "pts", 24.5, "over", "sportsbet", _t(0)); assert c[0] == 1.80 and abs(c[2] - 60) < 1
    c = odds.closing_price(con, "g1", "p1", "pts", 24.5, "over", None, _t(0)); assert c[0] == 1.95 and c[1] == "tab"
    assert odds.closing_price(con, "g1", "p1", "pts", 24.5, "over", "sportsbet", _t(-6)) is None

def test_min_edge_is_stricter_when_status_unsure():
    import app
    assert app.min_edge({}) == app.MIN_EDGE
    assert app.min_edge({"injury": {"status": "Questionable"}}) == app.MIN_EDGE_UNSURE

def test_best_picks_compare_with_sportsbets_last_price(tmp_path, monkeypatch):
    import app
    monkeypatch.setattr(app, "DB", str(tmp_path / "a.db")); app.init()
    c = app.con(); odds.init(c)
    tip = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%MZ"); before = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).isoformat()
    c.execute("CREATE TABLE IF NOT EXISTS games(game_id TEXT PRIMARY KEY, date TEXT, tip_utc TEXT)")
    c.execute("INSERT INTO games(game_id,date,tip_utc) VALUES('g1','2026-11-01',?)", (tip,))
    c.executemany("INSERT INTO odds_archive VALUES(?,?,?,?,?,?,?,?)", [(before, "g1", "p1", "pra", 30.5, "over", 1.25, "sportsbet"), (before, "g1", "p1", "pra", 30.5, "over", 1.40, "tab")])
    c.execute("INSERT INTO pick_log(day,game_id,player_id,player,team,kind,stat,line,side,model_p,price,book,created) VALUES('2026-10-31','g1','p1','X','A','leg','pra',30.5,'over',.8,1.30,NULL,'t')")
    c.commit(); app.record_closing_prices(c); c.commit()
    r = c.execute("SELECT price_close, close_book FROM pick_log").fetchone()
    assert (r[0], r[1]) == (1.25, "sportsbet")         # Sportsbet's last price, not the best price anywhere

def test_closing_export_keeps_each_bookmakers_last_price_before_tip(tmp_path, monkeypatch):
    import app, hashlib
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app, "DB", str(tmp_path / "e.db")); monkeypatch.setattr(app, "EXPORT_KEY_SHA256", hashlib.sha256(b"k").hexdigest()); app.init()
    c = app.con(); odds.init(c)
    c.execute("CREATE TABLE IF NOT EXISTS games(game_id TEXT PRIMARY KEY, date TEXT, tip_utc TEXT)"); c.execute("INSERT INTO games(game_id,date,tip_utc) VALUES('g','2026-11-01','2026-11-02T00:00Z')")
    c.executemany("INSERT INTO odds_archive VALUES(?,?,?,?,?,?,?,?)", [("2026-11-01T20:00:00+00:00", "g", "p", "reb", 8.5, "over", 1.9, "sportsbet"),
        ("2026-11-01T23:30:00+00:00", "g", "p", "reb", 8.5, "over", 1.8, "sportsbet"), ("2026-11-02T00:30:00+00:00", "g", "p", "reb", 8.5, "over", 1.5, "sportsbet")]); c.commit()
    cl = TestClient(app.app)
    assert cl.get("/api/export/closing?key=x").status_code == 404
    rows = cl.get("/api/export/closing?key=k").json()["rows"]
    assert len(rows) == 1 and rows[0][6] == 1.8                 # the last price before tip-off, not the one after
