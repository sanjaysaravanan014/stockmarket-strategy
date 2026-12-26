"""Local TradingView-style Nifty 50 Stock Terminal server (zero external dependencies).

Serves `stock_terminal.html` and exposes JSON endpoints powered by `stock_scanner.py`
for scanning all 50 NIFTY 50 stocks, fetching 15m/30m/1h/1d candles + EMAs (10, 20, 50),
and managing the user's watchlist shortlist.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import uuid

import stock_scanner as ss
from mother_scanner import MOTHER_TF, active_mother, mother_snapshot

ROOT = Path(__file__).resolve().parent
SCAN_FILE = ROOT / "stock_scan_shortlist.json"
SHORTLIST_FILE = ROOT / "stock_user_shortlist.json"
INTERESTED_FILE = ROOT / "stock_interested.json"
JOURNAL_FILE = ROOT / "stock_journal.json"
ALERTS_FILE = ROOT / "stock_alerts.json"
DRAWINGS_FILE = ROOT / "stock_drawings.json"
FLAGGED_FILE = ROOT / "stock_flagged.json"
HTML_FILE = ROOT / "stock_terminal.html"

_STATIC_FILES: dict[str, tuple[str, str]] = {
    "/manifest.json": ("manifest.json", "application/manifest+json; charset=utf-8"),
    "/sw.js": ("sw.js", "application/javascript; charset=utf-8"),
    "/logo.png": ("logo.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}

_CANDLE_CACHE: dict[tuple[str, str], tuple[float, list[ss.Candle]]] = {}
_REFRESHING: set[tuple[str, str]] = set()
_CACHE_LOCK = threading.Lock()
_STORE_LOCK = threading.Lock()
CACHE_TTL_SEC = 15.0


def _refresh_candles(symbol: str, tf: str) -> list[ss.Candle]:
    candles = ss.fetch_candles(symbol, tf, max_bars=420)
    with _CACHE_LOCK:
        _CANDLE_CACHE[(symbol, tf)] = (time.monotonic(), candles)
    return candles


def _bg_refresh(symbol: str, tf: str) -> None:
    key = (symbol, tf)
    try:
        _refresh_candles(symbol, tf)
    except Exception:
        pass
    finally:
        with _CACHE_LOCK:
            _REFRESHING.discard(key)


def fetch_chart_candles(symbol: str, tf: str, use_cache: bool = True) -> list[ss.Candle]:
    now = time.monotonic()
    key = (symbol, tf)
    if use_cache:
        with _CACHE_LOCK:
            hit = _CANDLE_CACHE.get(key)
            if hit:
                age = now - hit[0]
                if age >= CACHE_TTL_SEC and key not in _REFRESHING:
                    _REFRESHING.add(key)
                    threading.Thread(target=_bg_refresh, args=(symbol, tf), daemon=True).start()
                return hit[1]
    return _refresh_candles(symbol, tf)


# The mother scan has its own result cache and never writes the strategy shortlist.
_MOTHER_LOCK = threading.Lock()
_MOTHER_CACHE: dict[str, tuple[float, dict]] = {}


def scan_mothers(tf: str, force: bool = False, watch: bool = False) -> dict:
    requested = time.monotonic()
    if tf != MOTHER_TF:
        raise ValueError("Mother scanner supports only 1h")
    ttl = 45 if watch else CACHE_TTL_SEC
    with _MOTHER_LOCK:
        cached = _MOTHER_CACHE.get(tf)
        if cached and (cached[0] >= requested or
                       (not force and requested - cached[0] < ttl)):
            return cached[1]
        now = datetime.now(timezone.utc)

        def check(symbol):
            try:
                with _CACHE_LOCK:
                    hit = _CANDLE_CACHE.get((symbol, tf))
                if not force and hit and requested - hit[0] < CACHE_TTL_SEC:
                    candles = hit[1]
                else:
                    candles = _refresh_candles(symbol, tf)
                if not candles:
                    return symbol, None, [], False
                pattern, events = mother_snapshot(candles, now)
                return symbol, pattern, events, True
            except Exception:
                return symbol, None, [], False

        matches, unavailable, breakouts = [], [], []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for symbol, pattern, events, ok in pool.map(check, ss.NIFTY_50_SYMBOLS):
                for event in events:
                    breakouts.append({"symbol": symbol, "display_name": ss.display_symbol(symbol),
                                      **event})
                if not ok:
                    unavailable.append(symbol)
                elif pattern:
                    matches.append({"symbol": symbol, "display_name": ss.display_symbol(symbol),
                                    **pattern})
        matches.sort(key=lambda row: (-row["count"], row["symbol"]))
        breakouts.sort(key=lambda event: event["bar_time"], reverse=True)
        result = {"tf": tf, "matches": matches, "unavailable": unavailable,
                  "checked": [symbol for symbol in ss.NIFTY_50_SYMBOLS if symbol not in unavailable],
                  "breakouts": breakouts,
                  "total": len(ss.NIFTY_50_SYMBOLS), "scanned_at": now.isoformat()}
        _MOTHER_CACHE[tf] = (time.monotonic(), result)
        return result


def run_full_scan(tf: str = "1h") -> dict:
    payload = ss.scan_all_nifty50(tf)
    SCAN_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_cached_scan() -> dict:
    if SCAN_FILE.exists():
        try:
            return json.loads(SCAN_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return run_full_scan("1h")


def load_shortlist() -> list[str]:
    if SHORTLIST_FILE.exists():
        try:
            data = json.loads(SHORTLIST_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [s for s in data if s in ss.NIFTY_50_SYMBOLS]
        except Exception:
            pass
    return []


def load_interested() -> list[str]:
    if INTERESTED_FILE.exists():
        try:
            data = json.loads(INTERESTED_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [s for s in data if s in ss.NIFTY_50_SYMBOLS]
        except Exception:
            pass
    return []


def _load_list_file(path: Path) -> list[dict]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def _save_list_file(path: Path, rows: list[dict]) -> None:
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")


def _load_dict_file(path: Path) -> dict:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_dict_file(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def _load_str_list_file(path: Path) -> list[str]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data if isinstance(x, str)]
        except Exception:
            pass
    return []


class StockTerminalHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        return

    def _send_json(self, obj: object, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, path: Path) -> None:
        body = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/":
            self._send_html(HTML_FILE)
            return

        if parsed.path in _STATIC_FILES:
            fname, ctype = _STATIC_FILES[parsed.path]
            fpath = ROOT / fname
            if fpath.exists():
                body = fpath.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store" if fname == "sw.js" else "public, max-age=3600")
                self.end_headers()
                self.wfile.write(body)
                return

        if parsed.path == "/api/sync":
            with _STORE_LOCK:
                drawings = _load_dict_file(DRAWINGS_FILE)
                flagged = _load_str_list_file(FLAGGED_FILE)
            self._send_json({"drawings": drawings, "flagged": flagged})
            return

        if parsed.path == "/api/drawings":
            with _STORE_LOCK:
                drawings = _load_dict_file(DRAWINGS_FILE)
            self._send_json({"drawings": drawings})
            return

        if parsed.path == "/api/flagged":
            with _STORE_LOCK:
                flagged = _load_str_list_file(FLAGGED_FILE)
            self._send_json({"flagged": flagged})
            return

        if parsed.path == "/api/mothers":
            tf = (qs.get("tf") or [MOTHER_TF])[0]
            if tf != MOTHER_TF:
                self._send_json({"error": "Mother scanner supports only 1h"}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json(scan_mothers(tf, force=qs.get("force") == ["1"],
                                          watch=qs.get("watch") == ["1"]))
            return

        if parsed.path == "/api/scan":
            tf = (qs.get("tf") or ["1h"])[0]
            if tf not in ss.CHART_TIMEFRAMES:
                tf = "1h"
            force = (qs.get("force") or ["0"])[0] == "1"
            try:
                data = run_full_scan(tf) if force else load_cached_scan()
                self._send_json(data)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if parsed.path == "/api/shortlist":
            self._send_json({"shortlist": load_shortlist()})
            return

        if parsed.path == "/api/interested":
            self._send_json({"interested": load_interested()})
            return

        if parsed.path == "/api/journal":
            with _STORE_LOCK:
                entries = _load_list_file(JOURNAL_FILE)
            self._send_json({"entries": entries})
            return

        if parsed.path == "/api/alerts":
            with _STORE_LOCK:
                alerts = _load_list_file(ALERTS_FILE)
            self._send_json({"alerts": alerts})
            return

        if parsed.path == "/api/chart":
            symbol = (qs.get("symbol") or ["INFY.NS"])[0]
            tf = (qs.get("tf") or ["1h"])[0]
            force = (qs.get("force") or ["0"])[0] == "1"
            if symbol not in ss.CHART_SYMBOLS:
                self._send_json({"error": f"Unsupported symbol: {symbol}"}, HTTPStatus.BAD_REQUEST)
                return
            if tf not in ss.CHART_TIMEFRAMES:
                self._send_json({"error": f"Unsupported timeframe: {tf}"}, HTTPStatus.BAD_REQUEST)
                return

            try:
                candles = fetch_chart_candles(symbol, tf, use_cache=not force)
                # Deduplicate & sort by timestamp in seconds for Lightweight Charts
                by_sec: dict[int, ss.Candle] = {}
                for c in candles:
                    by_sec[c.ts_ms // 1000] = c
                sorted_secs = sorted(by_sec)
                ordered = [by_sec[t] for t in sorted_secs]

                closes = [c.close for c in ordered]
                e10 = ss.compute_ema(closes, 10)
                e20 = ss.compute_ema(closes, 20)
                e50 = ss.compute_ema(closes, 50)
                adx14 = ss.compute_adx(ordered, 14, 14)

                bars = []
                ema10_pts = []
                ema20_pts = []
                ema50_pts = []
                adx14_pts = []
                for idx, t_sec in enumerate(sorted_secs):
                    c = ordered[idx]
                    bars.append({
                        "time": t_sec,
                        "open": c.open,
                        "high": c.high,
                        "low": c.low,
                        "close": c.close,
                    })
                    ema10_pts.append({"time": t_sec, "value": round(e10[idx], 2)})
                    ema20_pts.append({"time": t_sec, "value": round(e20[idx], 2)})
                    ema50_pts.append({"time": t_sec, "value": round(e50[idx], 2)})
                    adx14_pts.append({"time": t_sec, "value": round(adx14[idx], 2)})

                setup = ss.scan_stock(symbol, tf, ordered)
                self._send_json({
                    "symbol": symbol,
                    "display_name": ss.display_symbol(symbol),
                    "tf": tf,
                    "bars": bars[-220:],
                    "mother": active_mother(ordered, tf, datetime.now(timezone.utc)),
                    "ema10": ema10_pts[-220:],
                    "ema20": ema20_pts[-220:],
                    "ema50": ema50_pts[-220:],
                    "adx14": adx14_pts[-220:],
                    "setup": asdict(setup) if setup else None,
                })
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/shortlist":
            try:
                data = self._read_json()
                syms = [s for s in data.get("shortlist", []) if s in ss.NIFTY_50_SYMBOLS]
                SHORTLIST_FILE.write_text(json.dumps(syms, indent=2), encoding="utf-8")
                self._send_json({"shortlist": syms})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/interested":
            try:
                data = self._read_json()
                syms = [s for s in data.get("interested", []) if s in ss.NIFTY_50_SYMBOLS]
                INTERESTED_FILE.write_text(json.dumps(syms, indent=2), encoding="utf-8")
                self._send_json({"interested": syms})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/journal/add":
            try:
                data = self._read_json()
                symbol = str(data.get("symbol") or "").strip()
                if symbol not in ss.CHART_SYMBOLS:
                    raise ValueError("Invalid symbol")
                decision = str(data.get("decision") or "Accept").strip()
                if decision not in ("Accept", "Reject"):
                    raise ValueError("decision must be Accept or Reject")
                entry = {
                    "id": uuid.uuid4().hex[:10],
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "symbol": symbol,
                    "display_name": ss.display_symbol(symbol),
                    "timeframe": str(data.get("timeframe") or "1h"),
                    "decision": decision,
                    "direction": str(data.get("direction") or "Neutral"),
                    "price": data.get("price"),
                    "adx14": data.get("adx14"),
                    "ms_low": data.get("ms_low"),
                    "ms_high": data.get("ms_high"),
                    "entry_signal": data.get("entry_signal"),
                    "entry_price": data.get("entry_price"),
                    "entry_sl": data.get("entry_sl"),
                    "entry_tp": data.get("entry_tp"),
                    "reason": str(data.get("reason") or "")[:300],
                }
                with _STORE_LOCK:
                    rows = _load_list_file(JOURNAL_FILE)
                    rows.insert(0, entry)
                    _save_list_file(JOURNAL_FILE, rows)
                self._send_json({"ok": True, "entry": entry, "entries": rows})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/journal/delete":
            try:
                data = self._read_json()
                eid = str(data.get("id") or "")
                with _STORE_LOCK:
                    rows = [r for r in _load_list_file(JOURNAL_FILE) if r.get("id") != eid]
                    _save_list_file(JOURNAL_FILE, rows)
                self._send_json({"ok": True, "entries": rows})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/alerts/add":
            try:
                data = self._read_json()
                symbol = str(data.get("symbol") or "").strip()
                if symbol not in ss.CHART_SYMBOLS:
                    raise ValueError("Invalid symbol")
                price = round(float(data.get("price")), 2)
                cond = str(data.get("cond") or "auto")
                if cond not in ("auto", "above", "below"):
                    cond = "auto"
                alert = {
                    "id": uuid.uuid4().hex[:10],
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "symbol": symbol,
                    "display_name": ss.display_symbol(symbol),
                    "price": price,
                    "cond": cond,
                    "note": str(data.get("note") or "")[:140],
                }
                with _STORE_LOCK:
                    rows = _load_list_file(ALERTS_FILE)
                    rows.insert(0, alert)
                    _save_list_file(ALERTS_FILE, rows)
                self._send_json({"ok": True, "alert": alert, "alerts": rows})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/drawings":
            try:
                data = self._read_json()
                key = str(data.get("key") or "").strip()
                items = data.get("list")
                if not key or not isinstance(items, list):
                    raise ValueError("key and list required")
                with _STORE_LOCK:
                    drawings = _load_dict_file(DRAWINGS_FILE)
                    if items:
                        drawings[key] = items
                    else:
                        drawings.pop(key, None)
                    _save_dict_file(DRAWINGS_FILE, drawings)
                self._send_json({"ok": True, "drawings": drawings})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/flagged":
            try:
                data = self._read_json()
                flagged = [str(x) for x in (data.get("flagged") or []) if isinstance(x, str)]
                with _STORE_LOCK:
                    FLAGGED_FILE.write_text(json.dumps(flagged, indent=2), encoding="utf-8")
                self._send_json({"ok": True, "flagged": flagged})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if parsed.path == "/api/alerts/remove":
            try:
                data = self._read_json()
                aid = str(data.get("id") or "")
                with _STORE_LOCK:
                    rows = [r for r in _load_list_file(ALERTS_FILE) if r.get("id") != aid]
                    _save_list_file(ALERTS_FILE, rows)
                self._send_json({"ok": True, "alerts": rows})
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)


def prewarm_cache() -> None:
    with ThreadPoolExecutor(max_workers=8) as pool:
        for sym in ss.NIFTY_50_SYMBOLS:
            pool.submit(_bg_refresh, sym, "1h")


def main() -> None:
    port = int(os.environ.get("PORT") or os.environ.get("STOCK_PORT", "8766"))
    host = os.environ.get("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    threading.Thread(target=prewarm_cache, daemon=True).start()
    server = ThreadingHTTPServer((host, port), StockTerminalHandler)
    print(f"Nifty 50 Stock Terminal running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.server_close()


if __name__ == "__main__":
    main()
