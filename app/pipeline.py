"""The whole job: link/file -> clips. Runs in a worker thread; talks to the UI through callbacks."""
import contextlib, datetime, glob, io, json, os, re, shutil, sys, threading

import numpy as np

from . import markets, config, llm, offline, tools
from .downloader import Downloader, DownloadError
from .engine import analyze_video, fetch_video, render_clips, transcribe


VI_CHARS = set("ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ")


def guess_language(text):
    """'vi' when the text is clearly Vietnamese (its diacritics), else 'en' if it is mostly ASCII letters."""
    letters = [c for c in text.lower() if c.isalpha()]
    if not letters:
        return None
    vi = sum(c in VI_CHARS for c in letters) / len(letters)
    if vi > 0.03:
        return "vi"
    return "en" if sum(c.isascii() for c in letters) / len(letters) > 0.95 else None


def tidy_hashtags(tags):
    """'bi_mat_dau_tu' / '#Đầu tư' -> '#bimatdautu' / '#dautu' (no spaces, underscores or diacritics)."""
    import unicodedata
    out = []
    for t in tags or []:
        t = unicodedata.normalize("NFKD", str(t).replace("đ", "d").replace("Đ", "D"))
        t = "".join(c for c in t if not unicodedata.combining(c)).lower()
        t = re.sub(r"[^a-z0-9]", "", t)
        if t and ("#" + t) not in out:
            out.append("#" + t)
    return out[:8]


def strip_tags(text):
    """Drop the hashtag tail models append to captions (often malformed, e.g. '#dau tu ban than');
    the clean hashtag list is kept separately and added back on copy."""
    text = (text or "").strip()
    i = text.find("#")
    if i > 15:
        text = text[:i].rstrip(" ,.-|")
    return text


def _srt_time(t):
    t = max(0.0, float(t))
    h, r = divmod(t, 3600)
    m, sec = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{sec:06.3f}".replace(".", ",")


def safe_name(text, maxlen=60):
    """Readable folder name that Windows accepts (keeps Vietnamese letters)."""
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text or "")
    t = re.sub(r"\s+", " ", t).strip(" .")
    return t[:maxlen].rstrip(" .") or "video"


def project_folder(day_dir, now, title):
    base = os.path.join(day_dir, f"{now.strftime('%Hh%M')} - {safe_name(title)}")
    path, n = base, 2
    while os.path.exists(path):
        path, n = f"{base} ({n})", n + 1
    return path


def hide(path):
    """Mark the work folder hidden on Windows (source video, transcript, plans) - it stays for re-editing."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
        except Exception:
            pass


def norm_score(sc):
    """Any score dict (AI, offline, or the older hook/emotion/value/standalone one) -> OpusClip-style
    {"total", "hook", "flow", "value", "trend", "relevance"}, every value 0-99."""
    sc = sc if isinstance(sc, dict) else {"total": sc}

    def num(k):
        try:
            return float(sc.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    if "flow" not in sc and ("emotion" in sc or "standalone" in sc):  # old 0-30/25/25/20 split
        old = {"hook": num("hook") / 30, "flow": num("standalone") / 20, "value": num("value") / 25,
               "trend": num("emotion") / 25}
        sc = {"total": num("total"), **{k: v * 99 for k, v in old.items()}}
        num = lambda k: float(sc.get(k) or 0)  # noqa: E731
    out = {k: int(round(max(0.0, min(99.0, num(k))))) for k in ("total", "hook", "flow", "value", "trend", "relevance")}
    if not out["total"] and any(out[k] for k in ("hook", "flow", "value", "trend")):
        out["total"] = int(round(0.35 * out["hook"] + 0.25 * out["flow"] + 0.25 * out["value"] + 0.15 * out["trend"]))
    return out


class JobError(Exception):
    """Shown to the user as-is."""


class Cancelled(Exception):
    pass


class _LineWriter(io.TextIOBase):
    """Forward engine prints (stdout/stderr) to the log callback, line by line."""

    def __init__(self, log):
        self.log, self.buf = log, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.log("   " + line.rstrip())
        return len(s)


def _run(module, argv, log):
    """Call an engine script's main(); turn its sys.exit(message) into JobError."""
    w = _LineWriter(log)
    try:
        with contextlib.redirect_stdout(w), contextlib.redirect_stderr(w):
            module.main([str(a) for a in argv])
    except SystemExit as e:
        if e.code not in (None, 0):
            raise JobError(str(e.code))


def is_url(s):
    return bool(re.match(r"^https?://", s.strip(), re.I))


# Clip length presets = OpusClip's "Clip length" menu: Auto (0m-3m, the default), <30s, 30s-59s, 60s-89s,
# 90s-3m, 3m-5m, 5m-10m, 10m-15m. "auto" lets each moment decide its own length (most land 20-60 s).
LENGTHS = {"auto": (15, 180), "0-30": (10, 30), "30-59": (30, 59), "60-89": (60, 89), "90-180": (90, 180),
           "180-300": (180, 300), "300-600": (300, 600), "600-900": (600, 900),
           # older keys saved in settings before the menu matched OpusClip's
           "15-30": (15, 30), "30-60": (30, 60), "60-90": (60, 90)}
GENRES = tuple(llm.GENRES)


def auto_clip_count(duration):
    """How many clips OpusClip returns for a video of this length (help centre: 0-3 min 1-2, 3-10 min 3-14,
    10-30 min 5-21, 30-60 min 23-32, 60-120 min 32-42, >120 min 42-55); we aim at the middle of each band."""
    m = duration / 60
    if m < 1:
        return 1
    if m < 3:
        return 2
    if m < 10:
        return max(3, round(m * 0.9))
    if m < 30:
        return round(9 + (m - 10) * 0.55)          # 9 .. 20
    if m < 60:
        return round(20 + (m - 30) / 3)           # 20 .. 30
    if m < 120:
        return round(30 + (m - 60) / 6)           # 30 .. 40
    return min(55, round(40 + (m - 120) / 12))   # 40 .. 55


def timeframe(cfg, duration):
    """OpusClip's 'processing timeframe': clip only from range_start..range_end (seconds; 0/None = edge)."""
    try:
        a = float(cfg.get("range_start") or 0)
        b = float(cfg.get("range_end") or 0)
    except (TypeError, ValueError):
        return 0.0, duration
    a = max(0.0, min(a, duration))
    b = duration if b <= 0 else min(b, duration)
    return (a, b) if b - a >= 5 else (0.0, duration)


class Job:
    def __init__(self, source, cfg, log, progress, done):
        self.source = source.strip().strip('"')
        self.cfg = cfg
        self.log = log
        self.progress = progress      # progress(fraction 0..1, status text)
        self.done = done              # done(result dict or None, error text or None)
        self.cancel_flag = threading.Event()

    def cancel(self):
        self.cancel_flag.set()
        if getattr(self, "dl", None):
            self.dl.kill()

    def _check(self):
        if self.cancel_flag.is_set():
            raise Cancelled()

    def start(self):
        threading.Thread(target=self._thread, daemon=True).start()

    def _thread(self):
        try:
            self.done(self.run(), None)
            return
        except BaseException as e:
            tmp = getattr(self, "_tmp", None)
            if tmp and os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
            out = getattr(self, "_out", None)  # half-made project with no clips: don't leave clutter
            if out and os.path.isdir(out) and not os.path.exists(os.path.join(out, "clips_rendered.json")):
                shutil.rmtree(out, ignore_errors=True)
            err = e
        try:
            raise err
        except Cancelled:
            self.done(None, "Đã huỷ.")
        except (JobError, llm.AIError) as e:
            self.done(None, str(e))
        except Exception as e:  # unexpected: show it, keep the app alive
            import traceback
            self.log(traceback.format_exc())
            self.done(None, f"Lỗi không mong muốn: {e}")

    # ------------------------------------------------------------------
    def run(self):
        cfg, log = self.cfg, self.log
        self.progress(0.02, "Chuẩn bị công cụ...")
        self.tools = tools.ensure(log)
        self._check()

        now = datetime.datetime.now()
        root = cfg.get("output_dir") or config.default_output_dir()
        day_dir = os.path.join(root, now.strftime("%Y-%m-%d"))       # one folder per day
        os.makedirs(day_dir, exist_ok=True)
        work = os.path.join(day_dir, f".tmp-{now.strftime('%H%M%S')}")  # renamed into the project below
        os.makedirs(work, exist_ok=True)
        self._tmp = work

        # 1. source video + subtitles + info
        info = {}
        if is_url(self.source):
            self.progress(0.05, "Đang tải video...")
            log(f"Tải video: {self.source}")
            self.dl = Downloader(self.tools["yt-dlp"], self.tools["deno"], os.path.dirname(self.tools["ffmpeg"]),
                                 log, lambda f, t: self.progress(0.05 + 0.10 * f, t), self.cancel_flag.is_set)
            try:
                video, subs, info = self.dl.download(self.source, work, browser=cfg.get("browser") or None,
                                                     cookies_file=cfg.get("cookies_file") or None)
            except DownloadError as e:
                raise JobError(str(e))
            if subs:
                log(f"Có phụ đề {'của kênh' if info.get('subtitle_kind') == 'manual' else 'tự động của YouTube'}: "
                    f"{os.path.basename(subs)}")
        else:
            video = self.source
            if not os.path.isfile(video):
                raise JobError("Không tìm thấy file video. Dán link hoặc chọn lại file.")
            subs, info = self._sidecars(video)
        self._check()

        title = info.get("title") or os.path.splitext(os.path.basename(video))[0]
        # project folder: <Lưu vào>/<YYYY-MM-DD>/<HHhMM - title>/ with clips, report and a hidden _work folder
        out = project_folder(day_dir, now, title)
        os.makedirs(out, exist_ok=True)
        self._out = out
        new_work = os.path.join(out, "_work")
        os.replace(work, new_work)
        if os.path.dirname(os.path.abspath(video)) == os.path.abspath(work):
            video = os.path.join(new_work, os.path.basename(video))
        if subs and os.path.dirname(os.path.abspath(subs)) == os.path.abspath(work):
            subs = os.path.join(new_work, os.path.basename(subs))
        work = new_work
        self._tmp = None
        hide(work)
        probe = render_clips.ffprobe_json(video)
        duration = float(probe["format"].get("duration") or 0)
        has_audio = any(s["codec_type"] == "audio" for s in probe["streams"])
        log(f"Video: {title} ({duration / 60:.1f} phút)")

        # 2. transcript
        self.progress(0.15, "Đang chép lời...")
        lang = cfg.get("language") if cfg.get("language") in ("vi", "en") else None
        tjson = os.path.join(work, "transcript.json")
        if subs:
            log(f"Dùng phụ đề có sẵn: {os.path.basename(subs)}")
            argv = [video, "--out-dir", work, "--srt", subs]
            if lang or info.get("language"):
                argv += ["--language", lang or info["language"]]
            _run(transcribe, argv, log)
        elif has_audio:
            log(f"Chép lời bằng Whisper ({cfg.get('whisper_model', 'small')}). Lần đầu sẽ tải model, có thể mất vài phút.")
            argv = [video, "--out-dir", work, "--model", cfg.get("whisper_model", "small")]
            if lang:
                argv += ["--language", lang]
            try:
                _run(transcribe, argv, log)
            except Cancelled:
                raise
            except Exception as e:  # model download blocked, decoder error...: carry on with the pictures
                log(f"Không chép lời được ({e}); tiếp tục chỉ với hình ảnh.")
        transcript = json.load(open(tjson, encoding="utf-8")) if os.path.exists(tjson) else {"segments": []}
        transcript.setdefault("duration", duration)
        if not transcript.get("language") and not info.get("language"):
            transcript["language"] = guess_language(" ".join(s["text"] for s in transcript["segments"][:200]))
        n_words = sum(len(s["text"].split()) for s in transcript["segments"])
        wpm = n_words / max(duration / 60, 0.1)
        mode = "talk" if wpm >= 40 else "visual"
        log(f"Loại video: {'nói chuyện' if mode == 'talk' else 'hình ảnh / ít lời'} ({wpm:.0f} từ/phút)")
        self._check()

        # 3. audio-visual overview (fast pass): cuts, loudness, highlights
        self.progress(0.3, "Đang phân tích hình ảnh và âm thanh...")
        overview = os.path.join(work, "overview")
        _run(analyze_video, [video, "--out-dir", overview, "--no-plan"], log)
        hl_txt = open(os.path.join(overview, "highlights.txt"), encoding="utf-8").read()
        all_shots = json.load(open(os.path.join(overview, "shots.json")))["shots"]
        db = None
        if has_audio:
            db = analyze_video.audio_db(video, 0, duration)
        self._check()

        # 4. choose moments
        length_key = cfg.get("length") if cfg.get("length") in LENGTHS else "auto"
        lo, hi = LENGTHS[length_key]
        win_a, win_b = timeframe(cfg, duration)
        span = win_b - win_a
        if (win_a, win_b) != (0.0, duration):
            log(f"Chỉ cắt trong khoảng {win_a / 60:.1f}–{win_b / 60:.1f} phút.")
        want = int(cfg.get("num_clips") or 0)
        auto_count = not want
        self.count_note = ""
        if auto_count:  # auto: as many clips as OpusClip would give for this length of video
            want = auto_clip_count(span)
            if length_key != "auto" and lo > 60:
                want = max(1, round(want * 45 / ((lo + hi) / 2)))   # long clips: fewer of them
            want = max(1, min(want, int(span * 0.85 // max(lo, 1)) or 1))
            log(f"Số clip tự động: {want} (theo độ dài video, như OpusClip).")
        if want:
            # N clips must fit in the video without overlapping: shorten the clips, or lower N, and say so
            usable = span * 0.85  # slack: clips are cut on sentence/shot boundaries
            if want * lo > usable:
                new_lo = max(8, int(usable / want))
                if want * new_lo > usable:
                    want_fit = max(1, int(usable // 8))
                    self.count_note = (f"Video dài {span / 60:.1f} phút chỉ đủ cho tối đa {want_fit} clip "
                                       f"không trùng nhau (ít nhất 8 giây mỗi clip), nên tạo {want_fit} clip.")
                    want, new_lo = want_fit, 8
                else:
                    self.count_note = (f"Video dài {span / 60:.1f} phút không đủ cho {want} clip dài {lo}–{hi} "
                                       f"giây, nên mỗi clip được rút còn khoảng {new_lo}–{max(new_lo + 5, int(usable / want))} giây.")
                lo, hi = new_lo, max(new_lo + 5, min(hi, int(usable / want)))
                log(self.count_note)
        genre = cfg.get("genre") if cfg.get("genre") in GENRES else "auto"
        opts = {"num_clips": want, "min_len": lo, "max_len": hi, "auto_length": length_key == "auto", "auto_count": auto_count,
                "topic": cfg.get("topic", "").strip(), "language": cfg.get("language"), "video_title": title,
                "genre": genre}
        provider = cfg.get("provider", "offline")
        self.progress(0.45, "Đang chọn đoạn hay...")
        hl = self._parse_highlights(hl_txt)

        outside = [(0.0, win_a)] if win_a > 0 else []
        outside += [(win_b, duration)] if win_b < duration else []

        words = render_clips.all_words(transcript) if mode == "talk" else None  # for sentence-edge cuts

        def offline_pick(o, exclude=()):
            exclude = list(exclude) + outside
            if o.get("auto_length"):  # the heuristic picker can't judge a 3-minute story: aim at the 20-75 s
                o = dict(o, min_len=max(o["min_len"], 20), max_len=min(o["max_len"], 75))  # where most clips land
            if mode == "talk":
                return offline.select_talk(transcript, o, db, exclude=exclude)
            return offline.select_visual(hl, all_shots, o, duration, exclude=exclude)

        notes = ""
        if provider == "offline":
            log("Chọn đoạn ở chế độ Offline (không dùng AI).")
            clips = offline_pick(opts)
            if not clips and opts["topic"]:
                raise JobError(f"Không tìm thấy đoạn nào khớp chủ đề \"{opts['topic']}\".")
        else:
            ctx = {"title": title, "channel": info.get("channel"), "duration": duration,
                   "language": transcript.get("language") or info.get("language"), "mode": mode,
                   "chapters": info.get("chapters") or [], "description": info.get("description") or "",
                   "options": opts, "transcript_txt": self._transcript_txt(work, win_a, win_b), "highlights": hl_txt}
            if outside:
                ctx["window"] = (win_a, win_b)
            if mode == "visual":
                ctx.update(self._visual_context(video, work, hl_txt, log))
            model, key = cfg["models"].get(provider), config.get_key(cfg, provider)
            base = (cfg.get("base_urls") or {}).get(provider)
            clips, notes = llm.select_clips(provider, model, key, ctx, log, base=base)
            clips = self._clean(clips, duration, lo, hi, want, (win_a, win_b), words)
            if want and len(clips) < want and not auto_count:
                # the model returned fewer than asked: ask once more for the missing ones, avoiding chosen ranges
                log(f"AI mới chọn {len(clips)}/{want} clip, đang hỏi thêm...")
                ctx2 = dict(ctx, options=dict(opts, num_clips=want - len(clips)),
                            exclude=[(c["start"], c["end"]) for c in clips])
                try:
                    more, _ = llm.select_clips(provider, model, key, ctx2, log, base=base)
                    clips = self._clean(clips + more, duration, lo, hi, want, (win_a, win_b), words)
                except llm.AIError as e:
                    log(f"Không hỏi thêm được: {e}")
            if want and len(clips) < want and not opts["topic"] and not auto_count:
                extra = offline_pick(dict(opts, num_clips=want - len(clips)),
                                     exclude=[(c["start"], c["end"]) for c in clips])
                for c in extra:
                    c["reason"] = "Bổ sung tự động (offline) vì AI không chọn đủ số clip. " + c.get("reason", "")
                clips = self._clean(clips + extra, duration, lo, hi, want, (win_a, win_b), words)
        clips = self._clean(clips, duration, lo, hi, want, (win_a, win_b), words)
        if not clips:
            raise JobError("Không tìm được đoạn phù hợp. " + (notes or "Thử nới độ dài clip hoặc bỏ chủ đề."))
        if want and len(clips) < want and not auto_count:
            why = (f"chỉ có {len(clips)} đoạn khớp chủ đề \"{opts['topic']}\"" if opts["topic"]
                   else "không còn đoạn nào đủ dài mà không trùng các clip đã chọn")
            self.count_note = (self.count_note + " " if self.count_note else "") + \
                f"Tạo được {len(clips)}/{want} clip: {why}."
            log(self.count_note)
        if notes:
            log("Ghi chú của AI: " + notes)
        for i, c in enumerate(clips, 1):
            log(f"  {i}. [{c['score']['total']}] {c['title']} ({c['end'] - c['start']:.0f}s)")
        self._check()

        # 5. framing plan for just the chosen stretches
        shots_path = None
        if cfg.get("framing", "auto") == "auto":
            self.progress(0.55, "Đang lên khung hình cho từng cảnh...")
            merged, active = [], None
            for i, c in enumerate(clips):
                d = os.path.join(work, f"plan_{i + 1:02d}")
                _run(analyze_video, [video, "--out-dir", d, "--start", max(0, c["start"] - 0.5),
                                     "--end", min(duration, c["end"] + 0.5), "--no-sheets"], log)
                sj = json.load(open(os.path.join(d, "shots.json")))
                merged += sj["shots"]
                active = active or sj.get("active_area")
                self._check()
            if provider != "offline" and cfg.get("ai_framing", True):
                self.progress(0.6, "AI đang chọn khung hình (mặt, biểu cảm, hành động)...")
                self._ai_framing(video, merged, active, clips, provider, log, work)
            shots_path = os.path.join(work, "shots.json")
            json.dump({"shots": merged, "active_area": active}, open(shots_path, "w"))

        # 6. render
        spec = [self._to_spec(c) for c in clips]
        for i, c in enumerate(spec):
            c["group"] = i
        chosen = [m for m in cfg.get("markets") or [] if m in markets.MARKETS]
        src_lang = transcript.get("language") or info.get("language")
        if chosen:
            self.progress(0.62, "Đang bản địa hoá cho thị trường mục tiêu...")
            jumpcut = cfg.get("jumpcut", True) and mode == "talk"
            spec = self._localize(spec, chosen, src_lang, transcript, duration, jumpcut, provider, log)
        self.progress(0.65, f"Đang dựng {len(spec)} clip...")
        clips_path = os.path.join(work, "clips.json")
        json.dump({"clips": spec}, open(clips_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        argv = ["--video", video, "--clips", clips_path, "--out-dir", out, "--encoder", cfg.get("encoder", "auto"),
                "--caption-preset", cfg.get("caption_preset", "classic")]
        if cfg.get("cap_color"):  # "" = the preset's own colours
            argv += ["--highlight", cfg["cap_color"]]
        if cfg.get("emphasis", True):
            argv.append("--emphasis")
        if cfg.get("jumpcut", True) and mode == "talk":  # music/visual clips keep their rhythm
            argv.append("--jumpcut")
        if cfg.get("progress_bar", False):
            argv.append("--progress-bar")
        if transcript["segments"]:
            argv += ["--transcript", tjson]
        if shots_path:
            argv += ["--shots", shots_path]
        else:
            argv += ["--reframe", "blur" if cfg.get("framing") == "blur" else "center"]
        if not cfg.get("captions", True):
            argv.append("--no-captions")
        if not cfg.get("hook", True):
            argv.append("--no-hook")
        # remember how this project was rendered, so the editor can re-render single clips later
        json.dump({"out_dir": out, "title": title, "source": self.source, "created": now.isoformat(timespec="seconds"),
                   "video": os.path.abspath(video), "work": work, "base_args": [x for i, x in enumerate(argv) if x != "--clips" and not (i and argv[i - 1] == "--clips")],
                   "transcript": tjson if transcript["segments"] else None},
                  open(os.path.join(out, "project.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        n_clips, seen = len(spec), [0]

        def render_log(line):
            log(line)
            if line.strip().startswith("[clip_"):
                seen[0] += 1
                self.progress(0.65 + 0.33 * (seen[0] - 1) / n_clips, f"Đang dựng clip {seen[0]}/{n_clips}...")
        _run(render_clips, argv, render_log)
        shutil.rmtree(os.path.join(out, "_fonts"), ignore_errors=True)
        for f in glob.glob(os.path.join(out, "*_hook.png")) + glob.glob(os.path.join(out, "*.ass")):
            os.remove(f)

        rendered = json.load(open(os.path.join(out, "clips_rendered.json"), encoding="utf-8"))["rendered"]
        results = [{**c, "index": k, "file": os.path.join(out, r["file"]), "thumb": os.path.join(out, r["thumb"]),
                    "length": r["length"]} for k, (c, r) in enumerate(zip(spec, rendered))]
        self._market_files(out, spec, rendered, transcript, src_lang, chosen)
        self.progress(1.0, "Xong!")
        log(f"Xong! {len(results)} clip trong: {out}")
        return {"out_dir": out, "clips": results, "work_dir": work, "note": self.count_note, "markets": chosen}

    # ------------------------------------------------------------------
    def _localize(self, spec, chosen, src_lang, transcript, duration, jumpcut, provider, log):
        """One extra version of every clip per target market: subtitles, hook, post copy and hashtags written
        for that country by the AI (adapted, not word-for-word). Without AI only the posting plan is produced."""
        cfg = self.cfg
        words = render_clips.all_words(transcript)
        payload = []
        for c in spec:
            ranges = render_clips.clip_ranges(c, words, duration)
            if jumpcut and words:
                ranges = render_clips.jumpcut_ranges(ranges, words)
            cw, _ = render_clips.clip_words_of([tuple(r) for r in ranges], words)
            lines = [{"s": round(ch[0]["s"], 3), "e": round(ch[-1]["e"], 3), "text": " ".join(w["w"] for w in ch)}
                     for ch in render_clips.chunk_words(cw, 10, max_chars=60, max_gap=0.8)]
            payload.append({"id": c["group"], "title": c["title"], "hook_title": c.get("hook_title", ""),
                            "captions": c.get("captions", {}), "hashtags": c.get("hashtags", []), "lines": lines})
        if provider == "offline":
            log("Bản địa hoá phụ đề/caption cần AI (Claude/ChatGPT/Gemini/API): chế độ Offline chỉ tạo lịch đăng "
                "theo giờ từng thị trường trong report.md.")
            self.count_note = (self.count_note + " " if self.count_note else "") + \
                "Bản địa hoá cần AI; Offline chỉ có lịch đăng theo thị trường (xem report.md)."
            return spec
        model, key = cfg["models"].get(provider), config.get_key(cfg, provider)
        base = (cfg.get("base_urls") or {}).get(provider)
        out = list(spec) if cfg.get("keep_original", True) else []
        made = 0
        for mk in chosen:
            M = markets.MARKETS[mk]
            try:
                res = llm.localize(provider, model, key, M, src_lang, payload, base=base, log=log)
            except Exception as e:
                log(f"Không bản địa hoá được cho {M['label']}: {e}")
                continue
            for c, pl in zip(spec, payload):
                r = res.get(c["group"])
                if not r:
                    continue
                v = json.loads(json.dumps(c))
                v.update(market=mk, market_label=M["label"], lang=M["lang"],
                         title=(r.get("title") or c["title"]).strip(),
                         captions={"TikTok": strip_tags(r.get("caption_tiktok", "")),
                                   "Instagram Reels": strip_tags(r.get("caption_reels", "")),
                                   "YouTube Shorts": strip_tags(r.get("caption_shorts", ""))},
                         hashtags=tidy_hashtags(r.get("hashtags")), search_keywords=r.get("search_keywords") or [],
                         youtube={"title": r.get("youtube_title", ""), "description": r.get("youtube_description", "")})
                if c.get("hook_title") and r.get("hook_title"):
                    v["hook_title"] = r["hook_title"].strip()
                same = markets.same_language(M["lang"], src_lang)
                if same and cfg.get("keep_original", True):
                    # same language as the video: no second render, the original just gets this market's copy
                    orig = next((x for x in out if x is c), None)
                    if orig is not None:
                        orig.update({k: v[k] for k in ("market", "market_label", "lang", "captions", "hashtags",
                                                        "search_keywords", "youtube")})
                        made += 1
                    continue
                if not same:
                    chunks = [{"s": x["s"], "e": x["e"], "text": t} for x, t in zip(pl["lines"], r["lines"])]
                    if cfg.get("bilingual"):
                        for ch, x in zip(chunks, pl["lines"]):
                            ch["sub"] = x["text"]
                    v["captions_override"] = chunks
                    v["captions_localized"] = chunks
                out.append(v)
                made += 1
            self._check()
        if not out:
            out = list(spec)
        log(f"Đã bản địa hoá {made} bản clip cho {len(chosen)} thị trường.")
        return out

    def _market_files(self, out, spec, rendered, transcript, src_lang, chosen):
        """Subtitles (.srt) per version for YouTube, title/description translations, posting plan + checklist."""
        words = render_clips.all_words(transcript)
        sub_dir = os.path.join(out, "phu_de")
        yt = {}
        for c, r in zip(spec, rendered):
            if c.get("captions_override"):
                chunks = c["captions_override"]
            else:
                cw, _ = render_clips.clip_words_of([tuple(x) for x in (r.get("pieces") or r["ranges"])], words)
                chunks = [{"s": ch[0]["s"], "e": ch[-1]["e"], "text": " ".join(w["w"] for w in ch)}
                          for ch in render_clips.chunk_words(cw, 10, max_chars=60, max_gap=0.8)]
            if chunks:
                os.makedirs(sub_dir, exist_ok=True)
                lang = c.get("lang") or src_lang or "und"
                name = os.path.splitext(r["file"])[0] + f".{lang}.srt"
                with open(os.path.join(sub_dir, name), "w", encoding="utf-8") as f:
                    for i, ch in enumerate(chunks, 1):
                        f.write(f"{i}\n{_srt_time(ch['s'])} --> {_srt_time(ch['e'])}\n{ch['text']}\n\n")
            if c.get("youtube"):
                yt.setdefault(c["group"], []).append((c, c["youtube"]))
        if yt:
            L = ["Dán vào YouTube Studio → Phụ đề → Thêm ngôn ngữ → Tiêu đề & mô tả, cho từng video.", ""]
            for g, items in yt.items():
                orig = next((c for c in spec if c["group"] == g and not c.get("market")), None)
                L += ["=" * 60, f"Clip {g + 1}: {(orig or items[0][0])['title']}", "=" * 60]
                for c, y in items:
                    L += ["", f"[{c['market_label']} · {c['lang']}]", f"Tiêu đề: {y['title']}",
                          f"Mô tả: {y['description']}"]
                    if c.get("search_keywords"):
                        L.append("Từ khoá tìm kiếm: " + ", ".join(c["search_keywords"]))
                L.append("")
            open(os.path.join(out, "youtube_localizations.txt"), "w", encoding="utf-8").write("\n".join(L))
        if chosen:
            rep = os.path.join(out, "report.md")
            with open(rep, "a", encoding="utf-8") as f:
                f.write("\n\n## Phân phối theo thị trường mục tiêu (organic)\n\n"
                        "Lịch đăng gợi ý: khung giờ cao điểm theo giờ địa phương, đổi sang giờ máy của bạn. Sau 2–3 tuần "
                        "hãy theo giờ người xem hoạt động trong mục Thống kê của chính tài khoản.\n")
                f.write(markets.plan_text(chosen))
                f.write("\n\n### Tín hiệu giúp nền tảng đưa video tới đúng thị trường\n")
                f.write(markets.checklist_text() + "\n")


    # ------------------------------------------------------------------
    def _ai_framing(self, video, shots, active, clips, provider, log, work):
        """Let the vision model check the automatic framing: one numbered contact sheet per clip, the model says
        fill/fit, where to point the vertical window and whether to punch in. Failures keep the automatic plan."""
        cfg = self.cfg
        model, key = cfg["models"].get(provider), config.get_key(cfg, provider)
        base = (cfg.get("base_urls") or {}).get(provider)
        if not model or not key:
            return
        full = render_clips.ffprobe_json(video)
        v = next(x for x in full["streams"] if x["codec_type"] == "video")
        act = active or {"x": 0, "y": 0, "w": int(v["width"]), "h": int(v["height"])}
        analyze_video.ACTIVE = active if active and (act["w"], act["h"]) != (int(v["width"]), int(v["height"])) else None
        src_ar = act["w"] / act["h"]
        if src_ar <= 9 / 16 + 0.01:
            return
        changed = 0
        for ci, c in enumerate(clips, 1):
            inside = [sh for sh in shots if sh["end"] > c["start"] and sh["start"] < c["end"]]
            if not inside:
                continue
            if len(inside) > 12:  # the longest shots matter most
                inside = sorted(sorted(inside, key=lambda sh: -(sh["end"] - sh["start"]))[:12], key=lambda sh: sh["start"])
            view = [dict(sh, id=k) for k, sh in enumerate(inside, 1)]
            sheet = os.path.join(work, f"aiframe_{ci:02d}.png")
            try:
                analyze_video.framing_sheet(video, view, sheet, src_ar)
                picks = llm.frame_shots(provider, model, key, sheet, [x["id"] for x in view], base=base)
            except Exception as e:  # AIError or anything else: the automatic plan is still good
                log(f"AI chọn khung lỗi ({e}); giữ khung tự động.")
                return
            for k, sh in enumerate(inside, 1):
                p = picks.get(k)
                if not p:
                    continue
                z = p["zoom"]
                z = 1.0 if z < 1.1 else (1.2 if z < 1.3 else 1.4)
                if abs(p["crop_x"] - sh.get("crop_x", 0.5)) > 0.05 or p["layout"] != sh["layout"]:
                    sh["track"] = None
                    changed += 1
                if p["layout"] == "split":
                    if sh["layout"] != "split" or abs(p["crop_x2"] - sh.get("crop_x2", 0.5)) > 0.05:
                        sh["crop_x2"] = round(p["crop_x2"], 3)
                        sh.setdefault("crop_y2", sh.get("crop_y", 0.42))
                    z = max(z, sh.get("zoom", 1.0)) if sh["layout"] == "split" else 1.6
                sh.update(layout=p["layout"], crop_x=round(p["crop_x"], 3), zoom=z,
                          reason=f"AI: {p['focus']}" if p["focus"] else "AI")
                sh.setdefault("crop_y", 0.42)
            self._check()
        log(f"AI đã xem khung hình, chỉnh {changed} cảnh.")

    @staticmethod
    def _sidecars(video):
        """Subtitles/info saved next to a downloaded file (e.g. by the one-click downloader)."""
        stem = os.path.splitext(video)[0]
        info = {}
        for p in (stem + ".info.json",):
            if os.path.exists(p):
                try:
                    j = json.load(open(p, encoding="utf-8"))
                    info = {"title": j.get("title"), "channel": j.get("channel") or j.get("uploader"),
                            "language": j.get("language"), "description": (j.get("description") or "")[:3000],
                            "chapters": [{"title": c.get("title"), "start": c.get("start_time")}
                                         for c in j.get("chapters") or []]}
                except Exception:
                    pass
        cands = glob.glob(glob.escape(stem) + ".*.vtt") + glob.glob(glob.escape(stem) + ".*.srt") + \
            [p for p in (stem + ".srt", stem + ".vtt") if os.path.exists(p)]
        lang = (info.get("language") or "").split("-")[0]

        def rank(p):
            code = p[len(stem):].strip(".").rsplit(".", 1)[0]
            if not code or code in ("srt", "vtt"):
                return 0
            if lang and code == lang:
                return 1          # creator subs in the spoken language
            if code.endswith("-orig"):
                return 2          # YouTube speech recognition
            return 9              # other language: probably a machine translation
        cands = sorted(set(cands), key=rank)
        subs = cands[0] if cands and rank(cands[0]) < 9 else None
        if subs is None and not lang and len(cands) == 1:
            subs = cands[0]  # language unknown and a single subtitle file next to the video: use it
        return subs, info

    @staticmethod
    def _transcript_txt(work, a=0.0, b=None):
        p = os.path.join(work, "transcript.txt")
        if not os.path.exists(p):
            return ""
        txt = open(p, encoding="utf-8").read()
        if not a and b is None:
            return txt
        keep = []
        for ln in txt.splitlines():  # "[#12 01:23.4-01:29.0] text": keep the lines inside the timeframe
            m = re.match(r"\[#\d+ (\d+):([\d.]+)-(\d+):([\d.]+)\]", ln)
            if not m:
                keep.append(ln)
                continue
            s0 = int(m.group(1)) * 60 + float(m.group(2))
            e0 = int(m.group(3)) * 60 + float(m.group(4))
            if s0 >= a - 0.01 and (b is None or e0 <= b + 0.01):
                keep.append(ln)
        return "\n".join(keep)

    @staticmethod
    def _parse_highlights(txt):
        out = []
        for line in txt.splitlines():
            m = re.match(r"(\d+):([\d.]+)-(\d+):([\d.]+) \(\d+s\) score=([-+\d.]+)", line)
            if m:
                s = int(m.group(1)) * 60 + float(m.group(2))
                e = int(m.group(3)) * 60 + float(m.group(4))
                out.append((float(m.group(5)), s, e))
        return out

    def _visual_context(self, video, work, hl_txt, log):
        """For visual videos: plan + contact sheets of the top highlight stretches, for the AI to look at."""
        sheets, shots_txt = [], []
        for i, (sc, s, e) in enumerate(self._parse_highlights(hl_txt)[:4]):
            d = os.path.join(work, f"hl_{i + 1}")
            _run(analyze_video, [video, "--out-dir", d, "--start", s, "--end", e], log)
            sheets += sorted(glob.glob(os.path.join(d, "sheets", "*.png")))[:1]
            shots_txt.append(open(os.path.join(d, "shots.txt"), encoding="utf-8").read())
        return {"sheets": sheets[:4], "shots_txt": "\n".join(shots_txt)[:20000]}

    @staticmethod
    def _clean(clips, duration, lo, hi, n, window=None, words=None):
        """Validate clips the way OpusClip ships them: every clip opens on the start of a sentence and ends after
        the last word of one, no two clips overlap (a clip that mostly repeats a better one is dropped rather
        than cut mid-thought), the best n are kept, and they come out ranked by Virality Score (best first)."""
        wa, wb = window or (0.0, duration)
        bounds = render_clips.sentence_bounds(words) if words else None

        def snap(c, a, b):
            if bounds:
                a2, b2 = render_clips.snap_sentences(a, b, words, lo, hi, bounds=bounds)
                if wa <= a2 and b2 <= wb:
                    a, b = a2, b2
            c["start"], c["end"] = a, b

        good = []
        for c in clips or []:
            try:
                s, e = float(c["start"]), float(c["end"])
            except (KeyError, TypeError, ValueError):
                continue
            s, e = max(wa, s), min(wb, e)
            if e - s > hi * 1.25:
                e = s + hi
            if e - s < max(5, lo * 0.5):
                continue
            snap(c, s, e)
            c["score"] = norm_score(c.get("score"))
            good.append(c)
        good.sort(key=lambda c: -c["score"]["total"])
        chosen = []
        for c in good:
            for d in chosen:
                ov = min(c["end"], d["end"]) - max(c["start"], d["start"])
                if ov <= 0:
                    continue
                if ov > 0.35 * (c["end"] - c["start"]):  # mostly the same moment as a better clip
                    c["end"] = c["start"]
                    break
                left, right = (c["start"], d["start"]), (d["end"], c["end"])
                a, b = max((left, right), key=lambda r: r[1] - r[0])
                if bounds:  # re-cut inside the free part, on sentence edges
                    st = [t for t in bounds[0] if a <= t < b]
                    en = [t for t in bounds[1] if a < t <= b]
                    a = min(st) if st else a
                    b = max(en) if en else b
                c["start"], c["end"] = a, b
            if c["end"] - c["start"] >= max(5, lo * 0.5) and \
                    all(c["end"] <= d["start"] or c["start"] >= d["end"] for d in chosen):
                chosen.append(c)
        if n:
            chosen = chosen[:n]
        chosen.sort(key=lambda c: c["start"])
        for k, c in enumerate(chosen):  # too short: extend into free time, up to lo, ending on a sentence
            if c["end"] - c["start"] < lo:
                nxt = chosen[k + 1]["start"] if k + 1 < len(chosen) else wb
                end = min(nxt, wb, c["start"] + lo)
                if bounds:
                    ok = [t for t in bounds[1] if c["start"] + lo * 0.85 <= t <= nxt]
                    end = min(ok) if ok else end
                c["end"] = end
                if c["end"] - c["start"] < lo:
                    prv = chosen[k - 1]["end"] if k else wa
                    c["start"] = max(prv, c["end"] - lo)
        chosen.sort(key=lambda c: -c["score"]["total"])  # OpusClip lists clips by Virality Score
        return chosen

    def _to_spec(self, c):
        spec = {"title": c.get("title") or "Clip", "start": c["start"], "end": c["end"],
                "hook": c.get("opening_line", ""), "score": c["score"], "reason": c.get("reason", ""),
                "captions": {"TikTok": strip_tags(c.get("caption_tiktok", "")),
                             "Instagram Reels": strip_tags(c.get("caption_reels", "")),
                             "YouTube Shorts": strip_tags(c.get("caption_shorts", ""))},
                "hashtags": tidy_hashtags(c.get("hashtags"))}
        if self.cfg.get("hook", True) and c.get("hook_title"):
            spec["hook_title"] = c["hook_title"]
        return spec
