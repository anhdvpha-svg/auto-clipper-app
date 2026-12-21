"""Local backend for the Electron app: the Python engine behind a small JSON API on 127.0.0.1.

Electron starts `AutoClipperBackend --serve PORT TOKEN`, the window talks to http://127.0.0.1:PORT/api/... with the
token in an `X-Token` header (media URLs carry it as ?token=). Long work (clip jobs, searches, logins) runs in
threads and reports through one Server-Sent Events stream, /api/events.

Everything the old Tk window did is reachable here; the UI itself lives in electron/renderer/."""
import glob, json, os, queue, shutil, subprocess, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import config, links, llm, markets, platform_login, research
from .engine.render_clips import CAPTION_PRESETS
from .pipeline import GENRES, LENGTHS, Job, is_url, safe_name

VERSION = "3.0"

MEDIA_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
               ".mkv": "video/x-matroska", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
               ".webp": "image/webp", ".srt": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
               ".md": "text/plain; charset=utf-8", ".m4a": "audio/mp4", ".mp3": "audio/mpeg"}
GENRE_LABELS = {"auto": "Tự động", "podcast": "Podcast / phỏng vấn", "qa": "Hỏi đáp (Q&A)",
                "webinar": "Webinar / bài giảng", "listicle": "Top N / mẹo", "vlog": "Vlog",
                "commentary": "Bình luận / reaction", "motivational": "Truyền cảm hứng", "gaming": "Gaming",
                "sports": "Thể thao", "education": "Giáo dục", "comedy": "Hài"}
# OpusClip's "Clip length" menu; the older keys still work in the engine but are shown as their new equivalents
LENGTH_LABELS = {"auto": "Tự động (0–3 phút)", "0-30": "<30s", "30-59": "30–59s", "60-89": "60–89s",
                 "90-180": "90s–3 phút", "180-300": "3–5 phút", "300-600": "5–10 phút", "600-900": "10–15 phút"}
OLD_LENGTHS = {"15-30": "0-30", "30-60": "30-59", "60-90": "60-89"}


def dir_size(path):
    total = 0
    for dp, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


class Events:
    """Fan-out of server events to every open /api/events stream."""

    def __init__(self):
        self.subs, self.lock = [], threading.Lock()

    def subscribe(self):
        q = queue.Queue()
        with self.lock:
            self.subs.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subs:
                self.subs.remove(q)

    def emit(self, kind, data=None):
        msg = json.dumps({"type": kind, "data": data}, ensure_ascii=False, default=str)
        with self.lock:
            for q in self.subs:
                q.put(msg)


class Backend:
    def __init__(self, token):
        self.token = token
        self.cfg = config.load()
        self.ev = Events()
        self.job = None
        self.job_lock = threading.Lock()
        self.rs_raw = []
        self.rs_busy = False
        self.streams = {}  # proxy id -> {"url", "headers"}

    # ---------- settings ----------
    def public_cfg(self):
        c = json.loads(json.dumps(self.cfg))
        c["keys"] = {p: config.get_key(self.cfg, p) for p in (self.cfg.get("keys") or {})}
        c["length"] = OLD_LENGTHS.get(c.get("length"), c.get("length") or "auto")
        return c

    def state(self):
        return {
            "version": VERSION, "cfg": self.public_cfg(),
            "providers": [["offline", "Offline"], ["claude", "Claude"], ["openai", "ChatGPT"], ["gemini", "Gemini"],
                          ["custom", "API tuỳ chỉnh"]],
            "lengths": [[k, LENGTH_LABELS.get(k, k)] for k in LENGTHS if k not in OLD_LENGTHS],
            "genres": [[k, GENRE_LABELS.get(k, k)] for k in GENRES],
            "caption_presets": [[k, v["label"]] for k, v in CAPTION_PRESETS.items()],
            "markets": [[k, m["label"]] for k, m in markets.MARKETS.items()],
            "gateways": llm.GATEWAY_PRESETS, "default_models": llm.DEFAULT_MODELS,
            "platforms": [[k, p["label"], p.get("hint") or "", list(research.LOGIN.get(k, (None, False)))]
                          for k, p in research.PLATFORMS.items()],
            "sites": [[k, s["label"]] for k, s in platform_login.SITES.items()],
            "logins": self.logins(), "job_running": bool(self.job),
            "output_root": self.out_root(), "assets": config.resource_path("assets"),
        }

    def save_cfg(self, body):
        keys = body.pop("keys", None)
        for k, v in body.items():
            if isinstance(v, dict) and isinstance(self.cfg.get(k), dict):
                self.cfg[k].update(v)
            else:
                self.cfg[k] = v
        if isinstance(keys, dict):
            for p, key in keys.items():
                config.set_key(self.cfg, p, key or "")
        if not self.cfg.get("output_dir"):
            self.cfg["output_dir"] = config.default_output_dir()
        config.save(self.cfg)
        return {"cfg": self.public_cfg()}

    def list_models(self, body):
        p = body.get("provider")
        try:
            models = llm.list_models(p, (body.get("key") or "").strip(), (body.get("base") or "").strip() or None)
            return {"models": models}
        except llm.AIError as e:
            return {"error": str(e)}
        except Exception as e:
            return {"error": f"Lỗi: {e}"}

    # ---------- clip jobs ----------
    def start_job(self, body):
        src = (body.get("src") or "").strip().strip('"')
        if not src:
            return {"error": "Dán link hoặc chọn file video trước."}
        if not is_url(src) and not os.path.isfile(src):
            return {"error": "Không tìm thấy file. Kiểm tra lại đường dẫn hoặc dán link."}
        self.save_cfg(dict(body.get("cfg") or {}))
        cfg = self.cfg
        p = cfg.get("provider", "offline")
        if p != "offline" and not config.get_key(cfg, p):
            return {"error": "Chưa có API key cho AI đã chọn. Vào Cài đặt để thêm, hoặc chọn Offline."}
        with self.job_lock:
            if self.job:
                return {"error": "Đang có video được xử lý."}
            jid = uuid.uuid4().hex[:8]

            def done(r, e):
                self.job = None
                if r:
                    r = self.result_payload(r)
                self.ev.emit("job_done", {"id": jid, "result": r, "error": e})
            self.job = Job(src, json.loads(json.dumps(cfg)), log=lambda m: self.ev.emit("job_log", m),
                           progress=lambda f, t: self.ev.emit("job_progress", {"frac": f, "text": t}), done=done)
            self.job.start()
        self.ev.emit("job_started", {"id": jid, "src": src})
        return {"ok": True, "id": jid}

    def cancel_job(self):
        if self.job:
            self.job.cancel()
        return {"ok": True}

    @staticmethod
    def result_payload(r):
        """Job result -> what the UI shows: every clip with absolute file/thumb paths."""
        clips = []
        for c in r.get("clips") or []:
            c = dict(c)
            c["caption"] = ((c.get("captions") or {}).get("TikTok") or c.get("title") or "").strip()
            clips.append(c)
        plans = []
        for k in r.get("markets") or []:
            m = markets.MARKETS.get(k)
            plan = markets.posting_plan(k) if m else None
            if plan:
                plans.append({"label": m["label"], "text": "   ·   ".join(
                    f"{plat}: " + ", ".join(mine for _, mine in rows) for plat, rows in plan)})
        d = r.get("out_dir") or ""
        files = {n: os.path.join(d, n) for n in ("report.md", "youtube_localizations.txt", "phu_de")
                 if d and os.path.exists(os.path.join(d, n))}
        return {"out_dir": d, "clips": clips, "note": r.get("note") or "", "markets": r.get("markets") or [],
                "plans": plans, "files": files}

    # ---------- projects ----------
    def out_root(self):
        r = self.cfg.get("output_dir") or config.default_output_dir()
        try:
            os.makedirs(r, exist_ok=True)
        except OSError:
            pass
        return r

    def projects(self):
        root = self.out_root()
        found = glob.glob(os.path.join(root, "*", "*", "clips_rendered.json")) + \
            glob.glob(os.path.join(root, "*", "clips_rendered.json"))
        items = []
        for p in found:
            d = os.path.dirname(p)
            try:
                data = json.load(open(p, encoding="utf-8"))
                pj = os.path.join(d, "project.json")
                proj = json.load(open(pj, encoding="utf-8")) if os.path.exists(pj) else {}
            except Exception:
                continue
            mtime = os.path.getmtime(p)
            created = proj.get("created")
            try:
                when = time.mktime(time.strptime(created, "%Y-%m-%dT%H:%M:%S")) if created else mtime
            except ValueError:
                when = mtime
            work = os.path.join(d, "_work")
            big = [os.path.join(work, f) for f in os.listdir(work)] if os.path.isdir(work) else []
            big = [f for f in big if f.lower().endswith((".mp4", ".webm", ".mkv", ".m4a", ".part"))]
            rendered = data.get("rendered") or []
            items.append({"dir": d, "name": proj.get("title") or os.path.basename(d), "when": when,
                          "size": dir_size(d), "temp": sum(os.path.getsize(f) for f in big if os.path.exists(f)),
                          "clips": len(rendered), "source": proj.get("source") or "",
                          "thumb": os.path.join(d, rendered[0]["thumb"]) if rendered else ""})
        items.sort(key=lambda x: -x["when"])
        return {"root": root, "items": items}

    @staticmethod
    def project(d):
        data = json.load(open(os.path.join(d, "clips_rendered.json"), encoding="utf-8"))
        pj = os.path.join(d, "project.json")
        proj = json.load(open(pj, encoding="utf-8")) if os.path.exists(pj) else {}
        clips = []
        for k, (c, r2) in enumerate(zip(data["clips"], data["rendered"])):
            c = dict(c, index=k, file=os.path.join(d, r2["file"]), thumb=os.path.join(d, r2["thumb"]),
                     length=r2["length"])
            for extra in ("market", "market_label", "lang", "group", "hook_title"):
                if r2.get(extra) is not None and c.get(extra) is None:
                    c[extra] = r2[extra]
            clips.append(c)
        from .pipeline import norm_score
        for c in clips:
            c["score"] = norm_score(c.get("score"))
        return Backend.result_payload({"out_dir": d, "clips": clips, "markets": proj.get("markets") or []})

    def rename_project(self, d, new):
        new = (new or "").strip()
        if not new:
            return {"error": "Tên trống."}
        base = os.path.basename(d)
        prefix = base.split(" - ", 1)[0] if " - " in base else ""
        target = os.path.join(os.path.dirname(d), (f"{prefix} - " if prefix else "") + safe_name(new))
        if os.path.exists(target):
            return {"error": "Đã có dự án trùng tên trong ngày này."}
        try:
            os.rename(d, target)
            pj = os.path.join(target, "project.json")
            if os.path.exists(pj):
                proj = json.load(open(pj, encoding="utf-8"))
                proj["title"] = new
                json.dump(proj, open(pj, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        except OSError as e:
            return {"error": f"Không đổi tên được (đang mở file trong thư mục?): {e}"}
        return {"ok": True, "dir": target}

    def delete_project(self, d):
        if not os.path.exists(os.path.join(d, "clips_rendered.json")):
            return {"error": "Không phải thư mục dự án."}
        try:
            shutil.rmtree(d)
        except OSError as e:
            return {"error": f"Không xoá được: {e}"}
        return {"ok": True}

    @staticmethod
    def clean_project(d):
        freed = 0
        work = os.path.join(d, "_work")
        for f in glob.glob(os.path.join(work, "*")):
            if f.lower().endswith((".mp4", ".webm", ".mkv", ".m4a", ".part")):
                try:
                    freed += os.path.getsize(f)
                    os.remove(f)
                except OSError:
                    pass
        return {"ok": True, "freed": freed}

    def open_editor(self, d, index):
        """The clip editor (live preview, drag captions) still runs as its own window process."""
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--editor", d, str(int(index))]
        else:
            cmd = [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                "run_app.py"), "--editor", d, str(int(index))]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)

        def wait():
            proc.wait()
            self.ev.emit("editor_closed", {"dir": d, "index": index, "code": proc.returncode})
        threading.Thread(target=wait, daemon=True).start()
        return {"ok": True}

    # ---------- platform logins ----------
    @staticmethod
    def logins():
        return {s: platform_login.is_logged_in(s) for s in platform_login.SITES}

    def login(self, site):
        if site not in platform_login.SITES:
            return {"error": "Nền tảng không hợp lệ."}
        try:
            proc = platform_login.start_login(site)
        except Exception as e:
            return {"error": f"Không mở được cửa sổ đăng nhập: {e}"}

        def wait():
            proc.wait()
            self.ev.emit("login_done", {"site": site, "ok": platform_login.is_logged_in(site),
                                        "label": platform_login.SITES[site]["label"], "logins": self.logins()})
        threading.Thread(target=wait, daemon=True).start()
        return {"ok": True}

    def logout(self, site):
        platform_login.logout(site)
        return {"logins": self.logins()}

    # ---------- research (Khám phá nguồn) ----------
    def _researcher(self):
        from . import tools
        t = tools.ensure(lambda m: None)
        return research.Researcher(t["yt-dlp"], t["deno"], self.cfg.get("browser") or None, lambda m: None,
                                   cookies=self.cfg.get("cookies_file") or None)

    def research_start(self, body, scan=False):
        if self.rs_busy:
            return {"error": "Đang tìm, chờ một chút."}
        r = self.cfg.setdefault("research", {})
        for k in ("period", "length", "order", "count", "per_channel", "platforms", "min_views", "min_vph",
                  "min_hot", "exclude", "outliers"):
            if k in body:
                r[k] = body[k]
        if scan:
            self.cfg["watch_sources"] = [u.strip() for u in body.get("urls") or [] if u.strip()]
            if not self.cfg["watch_sources"]:
                return {"error": "Thêm ít nhất một kênh (mỗi dòng một link)."}
        else:
            q = (body.get("query") or "").strip()
            if not q:
                return {"error": "Nhập từ khoá cần tìm."}
            r["query"] = q
        config.save(self.cfg)
        self.rs_busy = True

        def status(m):
            self.ev.emit("research_status", m)

        def work():
            errors = []
            try:
                rs = self._researcher()
                if scan:
                    urls = self.cfg["watch_sources"]
                    status(f"Đang quét {len(urls)} kênh...")
                    items, errors = rs.channels(urls, int(r.get("per_channel") or 10))
                    status(f"Lấy được {len(items)} video, đang chấm điểm Hot...")
                else:
                    keys = [k for k in research.PLATFORMS if k in (r.get("platforms") or ["yt_long"])]
                    queries = [x.strip() for x in r["query"].split(",") if x.strip()][:5]
                    yt_sort = "date" if r.get("order") == "date" else "views"
                    items, errors = rs.search_many(keys, queries, r.get("period", "week"), r.get("length", "any"),
                                                   yt_sort, int(r.get("count") or 20),
                                                   progress=lambda m: status(m + "..."))
                    status(f"Tìm thấy {len(items)} video, đang lấy ngày đăng và view thường của kênh để chấm "
                           f"điểm Hot...")
                items = rs.enrich(items, top=15)
                done_ids = research.done_sources(self.out_root())
                self.rs_raw = research.score(items, done_ids)
                self.ev.emit("research_done", {"count": len(self.rs_raw), "errors": errors})
            except research.ResearchError as e:
                self.ev.emit("research_done", {"count": 0, "errors": [str(e)]})
            except Exception as e:
                self.ev.emit("research_done", {"count": 0, "errors": [f"Lỗi: {e}"]})
            finally:
                self.rs_busy = False
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def research_results(self, f):
        return {"items": research.apply_filters(list(self.rs_raw), f), "total": len(self.rs_raw)}

    # ---------- in-app player for source links ----------
    def resolve(self, url):
        from . import player, tools
        try:
            t = tools.ensure(lambda m: None)
            info = player.cached(url, t["yt-dlp"], t["deno"], self.cfg.get("cookies_file") or None,
                                 self.cfg.get("browser") or None)
        except Exception as e:
            return {"error": str(e)}
        cap = player.caption_text(info)

        def proxied(s):
            if not s or not s.get("url"):
                return None
            if s.get("proto") == "file":
                return {"src": "/file?path=" + quote(s["url"]), "hls": False}
            sid = uuid.uuid4().hex
            self.streams[sid] = {"url": s["url"], "headers": s.get("headers") or {}}
            return {"src": f"/proxy/{sid}", "hls": "m3u8" in (s.get("proto") or "")}
        v, a = info.get("video"), info.get("audio")
        same = a and v and a.get("url") == v.get("url")
        return {"title": info.get("title"), "uploader": info.get("uploader"), "views": info.get("view_count"),
                "likes": info.get("like_count"), "duration": info.get("duration"),
                "url": info.get("webpage_url") or url, "caption": cap, "hashtags": player.hashtags_of(cap),
                "video": proxied(v), "audio": None if same else proxied(a),
                "width": info.get("width"), "height": info.get("height")}

    def spoken(self, url):
        from . import player
        hit = player.CACHE.get(url)
        if not hit:
            return {"text": ""}
        try:
            text, lang = player.spoken_text(hit[1])
        except Exception:
            text, lang = "", None
        return {"text": text, "lang": lang}

    def prefetch(self, url):
        from . import player
        player.prefetch(url, self.cfg)
        return {"ok": True}

    # ---------- saved links (Kho link) ----------
    def links_add_typed(self, name, urls):
        urls = [u.strip() for u in urls if u.strip().startswith("http")]
        for u in urls:
            links.add(name, {"url": u, "title": u, "platform": research.platform_of(u)})

        def meta():
            try:
                rs = self._researcher()
            except Exception:
                return
            for u in urls:
                try:
                    d = rs._json(["-J", "--skip-download", "--no-playlist", u], timeout=90)
                except Exception:
                    continue
                links.update(name, u, title=d.get("title"), channel=d.get("uploader") or d.get("channel"),
                             views=d.get("view_count"), duration=d.get("duration"), thumb=d.get("thumbnail"),
                             ts=d.get("timestamp"))
            self.ev.emit("links_changed", {"name": name})
        if urls:
            threading.Thread(target=meta, daemon=True).start()
        return {"added": len(urls), "links": links.load()}


def make_handler(be):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        # ---- helpers ----
        def _authed(self, qs):
            return self.headers.get("X-Token") == be.token or (qs.get("token") or [""])[0] == be.token

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token, Range")

        def _json(self, obj, code=200):
            raw = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8")) or {}
            except ValueError:
                return {}

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        # ---- GET ----
        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path == "/api/ping":
                return self._json({"ok": True, "version": VERSION})
            if not self._authed(qs):
                return self._json({"error": "unauthorized"}, 401)
            try:
                if u.path == "/api/events":
                    return self._events()
                if u.path == "/file":
                    return self._file((qs.get("path") or [""])[0])
                if u.path.startswith("/proxy/"):
                    return self._proxy(u.path.split("/")[-1])
                if u.path == "/api/state":
                    return self._json(be.state())
                if u.path == "/api/projects":
                    return self._json(be.projects())
                if u.path == "/api/project":
                    return self._json(be.project((qs.get("dir") or [""])[0]))
                if u.path == "/api/links":
                    return self._json(links.load())
                if u.path == "/api/logins":
                    return self._json(be.logins())
                return self._json({"error": "not found"}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                try:
                    self._json({"error": f"Lỗi: {e}"}, 500)
                except Exception:
                    pass

        def _events(self):
            q = be.ev.subscribe()
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                self.wfile.write(b": hello\n\n")
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                        self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                be.ev.unsubscribe(q)
                self.close_connection = True

        def _file(self, path):
            """Local media (clips, thumbnails, preset images) with byte ranges so <video> can seek."""
            path = os.path.abspath(path)
            ext = os.path.splitext(path)[1].lower()
            if ext not in MEDIA_TYPES or not os.path.isfile(path):
                return self._json({"error": "not found"}, 404)
            size = os.path.getsize(path)
            start, end = 0, size - 1
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                a, _, b = rng[6:].split(",")[0].partition("-")
                if a:
                    start = int(a)
                    end = int(b) if b else size - 1
                elif b:
                    start = max(0, size - int(b))
                end = min(end, size - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self._cors()
            self.send_header("Content-Type", MEDIA_TYPES[ext])
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def _proxy(self, sid):
            """Stream a platform video through us, with the headers/cookies yt-dlp says it needs."""
            import httpx
            s = be.streams.get(sid)
            if not s:
                return self._json({"error": "expired"}, 404)
            h = dict(s["headers"])
            if self.headers.get("Range"):
                h["Range"] = self.headers["Range"]
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30, read=60)) as c:
                with c.stream("GET", s["url"], headers=h) as r:
                    self.send_response(r.status_code)
                    self._cors()
                    for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                        if r.headers.get(k):
                            self.send_header(k, r.headers[k])
                    self.end_headers()
                    for chunk in r.iter_bytes(256 * 1024):
                        self.wfile.write(chunk)

        # ---- POST ----
        def do_POST(self):
            u = urlparse(self.path)
            if not self._authed(parse_qs(u.query)):
                return self._json({"error": "unauthorized"}, 401)
            b = self._body()
            p = u.path
            try:
                routes = {
                    "/api/config": lambda: be.save_cfg(b),
                    "/api/models": lambda: be.list_models(b),
                    "/api/job/start": lambda: be.start_job(b),
                    "/api/job/cancel": lambda: be.cancel_job(),
                    "/api/project/rename": lambda: be.rename_project(b.get("dir"), b.get("name")),
                    "/api/project/delete": lambda: be.delete_project(b.get("dir")),
                    "/api/project/clean": lambda: be.clean_project(b.get("dir")),
                    "/api/editor": lambda: be.open_editor(b.get("dir"), b.get("index", 0)),
                    "/api/login": lambda: be.login(b.get("site")),
                    "/api/logout": lambda: be.logout(b.get("site")),
                    "/api/research/search": lambda: be.research_start(b),
                    "/api/research/scan": lambda: be.research_start(b, scan=True),
                    "/api/research/results": lambda: be.research_results(b),
                    "/api/player/resolve": lambda: be.resolve(b.get("url")),
                    "/api/player/spoken": lambda: be.spoken(b.get("url")),
                    "/api/player/prefetch": lambda: be.prefetch(b.get("url")),
                    "/api/links/add": lambda: (links.add(b["name"], b["item"]), links.load())[1],
                    "/api/links/remove": lambda: (links.remove(b["name"], b["url"]), links.load())[1],
                    "/api/links/new": lambda: self._links_new(b.get("name")),
                    "/api/links/rename": lambda: {"ok": links.rename(b.get("old"), (b.get("new") or "").strip()),
                                                  **links.load()},
                    "/api/links/delete": lambda: (links.delete(b.get("name")), links.load())[1],
                    "/api/links/add_typed": lambda: be.links_add_typed(b.get("name"), b.get("urls") or []),
                }
                fn = routes.get(p)
                if not fn:
                    return self._json({"error": "not found"}, 404)
                return self._json(fn())
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                self._json({"error": f"Lỗi: {e}"}, 500)

        @staticmethod
        def _links_new(name):
            name = (name or "").strip()
            if not name:
                return {"error": "Tên trống."}
            d = links.load()
            links.project(d, name)
            d["last"] = name
            links.save(d)
            return d

    return H


def _alive(pid):
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _exit_with_parent(pid, be):
    """The backend has no window of its own: when the Electron app is gone, stop (and stop any job)."""
    while _alive(pid):
        time.sleep(2)
    if be.job:
        be.job.cancel()
        time.sleep(1)
    os._exit(0)


def serve(port, token, parent_pid=None, ready=None):
    be = Backend(token)
    httpd = ThreadingHTTPServer(("127.0.0.1", int(port)), make_handler(be))
    httpd.daemon_threads = True
    if ready:
        ready(httpd, be)
    if parent_pid:
        threading.Thread(target=_exit_with_parent, args=(int(parent_pid), be), daemon=True).start()
    httpd.serve_forever()
