"""Every request to ESPN goes through here, so the website never hammers ESPN.

ESPN started refusing the website's server (403 Forbidden, 3 Dec 2026), most likely for asking too often. When ESPN refuses (403 or 429),
all ESPN requests pause for a while (15 minutes, doubling up to 2 hours while it keeps refusing) instead of retrying straight away."""
import threading, time
import requests

H = {"User-Agent": "Mozilla/5.0"}
_state = dict(until=0.0, pause=0.0, last_error=None)
_lock = threading.Lock()
FIRST_PAUSE, MAX_PAUSE = 900, 7200

class Paused(RuntimeError):
    pass

def status():
    left = _state["until"] - time.time()
    return dict(paused_for_s=round(left) if left > 0 else 0, last_error=_state["last_error"])

def get(url, params=None, timeout=30, as_json=True):
    if time.time() < _state["until"]:
        raise Paused(f"ESPN paused for {round(_state['until'] - time.time())} s after a refusal")
    r = requests.get(url, params=params, headers=H, timeout=timeout)
    if r.status_code in (403, 429):
        with _lock:
            _state["pause"] = min(MAX_PAUSE, _state["pause"] * 2) if _state["pause"] else FIRST_PAUSE
            _state["until"] = time.time() + _state["pause"]; _state["last_error"] = f"{r.status_code} at {time.strftime('%H:%M:%S', time.gmtime())} UTC"
        r.raise_for_status()
    r.raise_for_status()
    with _lock: _state["pause"] = 0.0
    return r.json() if as_json else r
