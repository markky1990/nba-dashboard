"""Best picks stay once shown (until tip-off): a pick the app no longer chooses is kept with a warning, late additions are marked,
and the daily combo shown is the saved one Results grades."""
import datetime as dt, json, sqlite3
import pytest
import app

NOW = dt.datetime.now(dt.timezone.utc)
iso = lambda m: (NOW + dt.timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%MZ")
START = iso(180)

@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "s.db")); app.init()
    monkeypatch.setattr(app, "_game_start", lambda c, gid: START)
    day = app.et_day(START); c = sqlite3.connect(app.DB)
    t0 = (NOW - dt.timedelta(hours=3)).isoformat(); t1 = (NOW - dt.timedelta(minutes=30)).isoformat()
    for pid, st, line, p, created in (("a", "reb", 8.5, .78, t0), ("b", "ast", 6.5, .75, t0), ("c", "reb", 9.5, .70, t1)):
        c.execute("INSERT INTO pick_log(day,game_id,player_id,player,team,kind,stat,line,side,model_p,hit,n,price,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (day, "g", pid, pid.upper(), "BOS", "leg", st, line, "over", p, 8, 10, 1.3, created))
    c.execute("INSERT INTO combo_log(day,legs,joint,fair_odds,created) VALUES(?,?,?,?,?)",
              (day, json.dumps([dict(game_id="g", player_id="a", player="A", team="BOS", stat="reb", line=8.5, p=.78), dict(game_id="g", player_id="b", player="B", team="BOS", stat="ast", line=6.5, p=.75)]), .58, 1.72, t0))
    c.commit()
    book = {"a": {"reb": [dict(line=8.5, p_over=.80)]}, "b": {"ast": [dict(line=6.5, p_over=.60)]}, "c": {"reb": [dict(line=9.5, p_over=.71)]}}
    monkeypatch.setattr(app, "enriched", lambda: [dict(game_id="g", player_id=k, start=START, book=v, injury=None) for k, v in book.items()])
    return c

def cur(pid, st, line, p): return dict(game_id="g", player_id=pid, player=pid.upper(), team="BOS", stat=st, line=line, side="over", p=p, hit=8, n=10, price=1.3, real=True, starting=True, start=START)

def test_saved_picks_stay_with_warnings_and_late_marks(db):
    res = app.stable_best(dict(legs=[cur("a", "reb", 8.5, .80), cur("c", "reb", 9.5, .71)], combo=dict(legs=[], joint=None, fair_odds=None)))
    L = {l["player_id"]: l for l in res["legs"]}
    assert set(L) == {"a", "b", "c"}                                             # b dropped out of the app's list but stays
    assert L["b"]["dropped"] and L["b"]["weaker"] and round(L["b"]["p"], 2) == .60 and L["b"]["p_then"] == .75
    assert not L["a"].get("dropped") and not L["a"]["weaker"] and not L["a"]["late"]
    assert L["c"]["late"]                                                        # first shown 2.5 hours after the others
    assert [l["player_id"] for l in res["legs"]][-1] == "b"                      # warned picks go last

def test_daily_combo_is_the_saved_one_with_its_warning(db):
    res = app.stable_best(dict(legs=[cur("a", "reb", 8.5, .80)], combo=dict(legs=[cur("c", "reb", 9.5, .71)], joint=.7, fair_odds=1.4)))
    cb = res["combo"]
    assert cb["saved"] and [l["player_id"] for l in cb["legs"]] == ["a", "b"] and cb["joint"] == .58
    assert [l["weaker"] for l in cb["legs"]] == [False, True]

def test_a_new_line_for_the_same_player_keeps_the_saved_line(db):
    res = app.stable_best(dict(legs=[cur("a", "reb", 9.5, .70)], combo=dict(legs=[], joint=None, fair_odds=None)))
    a = next(l for l in res["legs"] if l["player_id"] == "a")
    assert a["line"] == 8.5 and a["dropped"] and a["now_line"] == 9.5
