"""Top player calls: each team's top player, over/under the bookmaker's main rebounds or assists line, only the 3 clearest (56%+ after leaning halfway to the bookmaker), same safety rules as Best picks."""
import datetime as dt
import app

FUT = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%MZ")
def P(pid, team, opp, pra, p_over, injury=None, ast_p=0.5, **k):
    b = [dict(line=8.5, price=1.9, under=1.9, p_over=p_over, book="sportsbet"), dict(line=11.5, price=3.0, under=1.35, p_over=0.2, book="sportsbet")]
    a = [dict(line=5.5, price=1.9, under=1.9, p_over=ast_p, book="sportsbet")]
    return dict(player_id=pid, player=pid, game_id="g-" + "".join(sorted([team, opp])), team=team, opp=opp, home=1, start=FUT, proj=dict(pts=pra - 10, reb=6, ast=4),
                injury=injury, book=dict(reb=b, ast=a), odds_age_h=1.0, last10=[], absent=[], **k)

def test_top_three_clearest_calls_only(monkeypatch):
    preds = [P("a", "AAA", "BBB", 30, 0.30), P("a2", "AAA", "BBB", 20, 0.90),        # a2 is not AAA's top player
             P("b", "BBB", "AAA", 31, 0.72), P("c", "CCC", "DDD", 30, 0.55),           # c: coin flip, left out
             P("d", "DDD", "CCC", 30, 0.20, injury=dict(status="Day-To-Day")),         # may not play: left out
             P("e", "EEE", "FFF", 30, 0.35), P("f", "FFF", "EEE", 30, 0.38, new_team=dict(games=2, prev="X")),
             P("g", "GGG", "HHH", 30, 0.66)]
    monkeypatch.setattr(app, "enriched", lambda: preds); monkeypatch.setattr(app, "next_game_day", lambda p: p)
    monkeypatch.setattr(app, "model_status", lambda p=None: (None, None)); monkeypatch.setattr(app, "game_preds", lambda: {})
    monkeypatch.setattr(app, "_team_history", lambda c, t, o: None)
    calls = app.compute_calls()["calls"]
    assert [(x["player_id"], x["side"]) for x in calls] == [("b", "over"), ("a", "under"), ("g", "over")]
    assert calls[1]["line"] == 8.5 and calls[1]["stat"] == "reb" and round(calls[1]["p"], 2) == 0.60 and calls[1]["price"] == 1.9     # the main (evenly priced) line, under price
    assert round(calls[1]["app_p"], 2) == 0.70 and round(calls[1]["mkt_p"], 2) == 0.50                      # honest chance: halfway between the app (70%) and the bookmaker (50%)


def test_weak_calls_and_lines_without_both_prices_are_left_out(monkeypatch):
    weak = P("w", "AAA", "BBB", 30, 0.61)                                  # 61% alone -> 55.5% after leaning: below 56%
    one_sided = P("o", "CCC", "DDD", 30, 0.80); one_sided["book"] = dict(reb=[dict(line=8.5, price=1.9, under=None, p_over=0.8, book="sportsbet")])
    monkeypatch.setattr(app, "enriched", lambda: [weak, one_sided]); monkeypatch.setattr(app, "next_game_day", lambda p: p)
    monkeypatch.setattr(app, "model_status", lambda p=None: (None, None)); monkeypatch.setattr(app, "game_preds", lambda: {})
    monkeypatch.setattr(app, "_team_history", lambda c, t, o: None)
    assert app.compute_calls()["calls"] == []


def test_the_clearer_of_rebounds_or_assists_is_called(monkeypatch):
    p = P("x", "AAA", "BBB", 30, 0.60, ast_p=0.25)                       # rebounds over 60% -> 55%; assists under 75% -> 62.5%: assists wins
    monkeypatch.setattr(app, "enriched", lambda: [p]); monkeypatch.setattr(app, "next_game_day", lambda q: q)
    monkeypatch.setattr(app, "model_status", lambda q=None: (None, None)); monkeypatch.setattr(app, "game_preds", lambda: {})
    monkeypatch.setattr(app, "_team_history", lambda c, t, o: None)
    c = app.compute_calls()["calls"]
    assert len(c) == 1 and (c[0]["stat"], c[0]["side"], c[0]["line"]) == ("ast", "under", 5.5)
