"""Late news: spot an important player newly ruled out (or doubtful) shortly before his game, and say in plain words how the app's picks changed."""
BAD = ("Out", "Doubtful")

def changes(before, now, teams, important):
    """before/now: {player name: (status, team)}. Returns the players on today's teams who are NEWLY Out/Doubtful, only those who matter
    (important: names of players who play real minutes). A player already listed Out before is not news again."""
    out = []
    for name, (status, team) in now.items():
        if status not in BAD or team not in teams or name not in important: continue
        old = (before.get(name) or (None, None))[0]
        if old in BAD and not (old == "Doubtful" and status == "Out"): continue          # already known (Doubtful -> Out is still worth saying)
        out.append(dict(player=name, team=team, old=old, new=status))
    return out

def _key(x): return (x.get("game_id"), x.get("player_id"), x.get("stat"), x.get("side", "over"), x.get("kind"))

def _desc(x):
    side = "Under" if x.get("side") == "under" else "Over"
    stat = {"pra": "PRA", "pts": "PTS", "reb": "REB", "ast": "AST"}.get(x.get("stat"), x.get("stat", "").upper())
    return f"{x.get('player') or x.get('text')} {side} {x.get('line')} {stat}"

def pick_diff(before, after):
    """Lists of picks (dicts with game_id, player_id, stat, side, line, p, kind) before and after the news. Returns (added, removed) as plain lines."""
    b = {_key(x): x for x in before}; a = {_key(x): x for x in after}
    added = [f"New: {_desc(x)} ({round(x['p'] * 100)}%)" for k, x in a.items() if k not in b]
    removed = [f"Dropped: {_desc(x)}" for k, x in b.items() if k not in a]
    return added, removed

def message(events, added, removed):
    who = "; ".join(f"{e['player']} ({e['team']}) {e['new'].upper()}" for e in events)
    lines = added + removed
    body = (" · ".join(lines[:3]) + (f" · +{len(lines) - 3} more" if len(lines) > 3 else "")) if lines else "No change to the app's picks."
    return dict(title=f"Late news: {who}", body=body)
