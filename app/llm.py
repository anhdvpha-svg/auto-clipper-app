"""Clip selection with an AI model: Claude (Anthropic SDK), ChatGPT (OpenAI REST) or Gemini (Google REST)."""
import base64, io, json

import httpx

PROVIDERS = {"claude": "Claude (Anthropic)", "openai": "ChatGPT (OpenAI)", "gemini": "Gemini (Google)",
             "custom": "API tuỳ chỉnh"}
# OpenAI-compatible gateways (resellers / routers). Their keys are not Google/OpenAI keys.
GATEWAY_PRESETS = {"vilao.ai": "https://api.vilao.ai/v1", "OpenRouter": "https://openrouter.ai/api/v1"}
DEFAULT_MODELS = {
    "claude": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1"],
    "openai": [],   # filled from the account's model list ("Tải danh sách model")
    "gemini": [],
    "custom": [],
}
# characters of transcript per request (well under each family's context window)
CHUNK_CHARS = {"claude": 600_000, "gemini": 600_000, "openai": 250_000, "custom": 250_000}

SYSTEM = """You are a senior short-form video editor (TikTok, Instagram Reels, YouTube Shorts) doing exactly what
OpusClip's curation model does: from a long video you find every moment that works as a standalone vertical clip,
cut it on clean boundaries, give it a Virality Score and write the on-screen headline and the post copy.
Answer with JSON only.

How OpusClip curates (follow it):
1. Find candidate moments across the WHOLE video (beginning, middle and end), not just the first minutes. One clip =
   one complete idea: a story, an argument, a tip, a reaction, a punchline, a play.
2. Hook (first 3 seconds): the clip opens on the strongest line or shot of the moment - a bold claim, a question, a
   number, a confession, conflict, a surprising visual. Never open on filler ("so, um", "ờ thì", greetings, sponsor
   reads, "subscribe", "như mình đã nói").
3. Flow: it moves logically from setup to payoff and ENDS satisfyingly (the answer, the punchline, the lesson, the
   hit). Never cut before the payoff, never trail into the next topic.
4. Value: it teaches, moves, or entertains on its own - a stranger scrolling past gets it without the rest of the
   video. No dangling "that/he/cái đó" whose reference is outside the clip.
5. Boundaries: talking clips start at the beginning of a sentence (a segment start time) and end after the last word
   of the thought (a segment end time). Visual clips start and end on shot boundaries. Clips never overlap.
6. Length: within the requested range. When the range is wide ("auto"), let the moment decide: a one-liner can be
   15 s, a story 60-90 s. Most viral clips are 20-60 s; don't pad a short moment to fill time.

Virality Score (0-99, like OpusClip), four sub-scores, each 0-99:
- hook: does the opening grab attention in 3 s and relate directly to the main topic?
- flow: does it move logically from part to part and end satisfyingly?
- value: does it offer value, resonate emotionally, create a personal connection?
- trend: does it match what audiences on TikTok/Reels/Shorts care about right now (topics, formats, debates)?
- relevance: only when the user gave a prompt (topic) - how well the clip matches it; otherwise 0.
total = round(0.35*hook + 0.25*flow + 0.25*value + 0.15*trend), and when a prompt is given, multiply by
(0.5 + relevance/200). Be calibrated: most usable clips land 50-80; 85+ only for clips you would bet on; weak filler
moments 30-50. Return clips ordered from the highest total to the lowest.

hook_title (OpusClip "Auto headline"): one line shown over the first seconds. <= 8 words, concrete, gives context
and promises what the clip delivers (stakes, a claim, a question, the spectacle). Don't repeat the first spoken line.
No emoji, no hashtags.
title: a descriptive name for the file and report.
Captions: TikTok short and punchy (<150 chars, 1-2 emoji max); Reels a hook line + 1-3 lines of value + soft CTA;
Shorts a searchable title-like line <= 70 chars. 3-6 hashtags, Vietnamese hashtags without diacritics.
Write titles, hooks, captions and hashtags in the language the user asks for (default: the video's language).
Never invent claims the speaker didn't make."""

# Genre-specific curation (OpusClip lets you pick the video's genre; each has its own narrative pattern).
GENRES = {
    "auto": "",
    "podcast": "Podcast / interview: look for strong opinions, hot takes, personal stories, disagreements and "
               "quotable answers. A clip can be question + answer; start on the question only if it is itself a hook.",
    "qa": "Q&A: each clip is one question and its complete answer. Open on the question (rephrased by the speaker "
          "counts) and end when the answer is complete.",
    "webinar": "Webinar / lecture / course: each clip is one self-contained tip, framework, statistic or "
               "how-to step. Skip housekeeping (agenda, Q&A logistics, 'can you hear me').",
    "listicle": "Listicle (top N, tips, mistakes): each item of the list is its own clip; open on the item's "
                "headline ('Mistake #3: ...') and end at the end of that item.",
    "vlog": "Vlog / daily life: look for funny, surprising, emotional or beautiful moments and reactions; visual "
            "payoff matters as much as words.",
    "commentary": "Commentary / reaction / news: open on the most provocative statement or the event itself, "
                  "end on the commentator's conclusion or punchline.",
    "motivational": "Motivational / speech / sermon: look for the emotional peak lines and their build-up; end "
                    "right after the punch line, before the applause fades.",
    "gaming": "Gaming / stream: clutch plays, fails, rage, funny reactions and chat moments; start just before the "
              "action builds and end right after the payoff/reaction.",
    "sports": "Sports: goals, saves, fouls, celebrations, key plays; include the short build-up and the reaction, "
              "end after the replay or celebration starts to drag.",
    "education": "Educational / explainer: each clip answers one 'why/how' completely; open on the question or the "
                 "surprising fact.",
    "comedy": "Comedy / sketch / stand-up: setup + punchline; end right after the laugh, never mid-joke.",
}


SCORE_KEYS = ("total", "hook", "flow", "value", "trend", "relevance")

CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "hook_title": {"type": "string"},
                    "opening_line": {"type": "string"},
                    "score": {
                        "type": "object",
                        "properties": {k: {"type": "integer"} for k in SCORE_KEYS},
                        "required": list(SCORE_KEYS),
                        "additionalProperties": False,
                    },
                    "reason": {"type": "string"},
                    "caption_tiktok": {"type": "string"},
                    "caption_reels": {"type": "string"},
                    "caption_shorts": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "start", "end", "hook_title", "opening_line", "score", "reason",
                             "caption_tiktok", "caption_reels", "caption_shorts", "hashtags"],
                "additionalProperties": False,
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["clips", "notes"],
    "additionalProperties": False,
}

JSON_SHAPE = """Return exactly this JSON shape:
{"clips": [{"title": str, "start": seconds, "end": seconds, "hook_title": str, "opening_line": str,
  "score": {"total": int, "hook": int, "flow": int, "value": int, "trend": int, "relevance": int},
  "reason": str, "caption_tiktok": str, "caption_reels": str, "caption_shorts": str, "hashtags": [str]}],
 "notes": str}"""


CLIP_TASK = {"system": SYSTEM, "schema": CLIP_SCHEMA, "shape": JSON_SHAPE}

FRAME_SYSTEM = """You are the camera operator reframing horizontal video into vertical 9:16 shorts (TikTok, Reels, Shorts).
For every numbered frame you decide how the vertical phone frame shows that shot. Answer with JSON only.
- "fill": crop a vertical window and fill the screen. Point it at what a viewer wants to see: the face of the person
  talking or reacting, a strong expression, the hands doing the action, the ball, the product. Faces beat background.
- "fit": keep the whole frame (shown smaller over a blurred copy) - only when the important things are far apart
  (two people talking across the frame, a wide action, on-screen text or a slide that must stay readable).
- "split": two people far apart who both matter (podcast, interview, debate): the screen is cut in two halves,
  focus_x on the top half (usually the left person), focus_x2 on the bottom half (the right person).
focus_x: horizontal centre of the vertical window, 0 = left edge, 1 = right edge (use the ruler under each frame).
focus_x2: only for "split" (the second face); otherwise repeat focus_x.
zoom: 1 normal, 1.2 or 1.4 to punch in on a face or detail that is small in a wide shot (keep 1 if unsure).
focus: 2-5 words naming what you framed."""

FRAME_SCHEMA = {
    "type": "object",
    "properties": {"shots": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "layout": {"type": "string", "enum": ["fill", "fit", "split"]},
                       "focus_x": {"type": "number"}, "focus_x2": {"type": "number"}, "zoom": {"type": "number"}, "focus": {"type": "string"}},
        "required": ["id", "layout", "focus_x", "focus_x2", "zoom", "focus"], "additionalProperties": False}}},
    "required": ["shots"], "additionalProperties": False,
}

FRAME_TASK = {"system": FRAME_SYSTEM, "schema": FRAME_SCHEMA,
              "shape": 'Return exactly: {"shots": [{"id": int, "layout": "fill"|"fit"|"split", "focus_x": 0..1, "focus_x2": 0..1, '
                       '"zoom": 1|1.2|1.4, "focus": str}]}'}


class AIError(Exception):
    """A message that can be shown to the user as-is."""


def _fmt(t):
    m, s = divmod(float(t), 60)
    return f"{int(m):02d}:{s:04.1f}"


def build_user_text(ctx, transcript_part, part_info=""):
    o = ctx["options"]
    lines = [f"VIDEO: {ctx.get('title') or 'untitled'}"]
    if ctx.get("channel"):
        lines.append(f"Channel: {ctx['channel']}")
    lines.append(f"Duration: {ctx['duration']:.0f} s ({_fmt(ctx['duration'])}). Spoken language: {ctx.get('language') or 'unknown'}.")
    lines.append(f"Kind: {'mostly talking' if ctx['mode'] == 'talk' else 'mostly visual (little speech)'}.")
    if ctx.get("chapters"):
        lines.append("Chapters: " + "; ".join(f"{_fmt(c['start'])} {c['title']}" for c in ctx["chapters"][:60]))
    if ctx.get("description"):
        lines.append("Description (excerpt): " + ctx["description"][:800].replace("\n", " "))
    lines.append("")
    n = o["num_clips"]
    lines.append("REQUEST:")
    if n and o.get("auto_count"):
        lines.append(f"- Number of clips: about {n} (OpusClip-style: every moment that works on its own, ranked by "
                     f"score). Return fewer only if this part doesn't have {n} usable moments; never pad with filler.")
    elif n:
        lines.append(f"- Number of clips: exactly {n}. Return {n} clips even if some are weaker (score them "
                     f"honestly). Only return fewer if this part physically can't hold {n} non-overlapping clips of "
                     f"this length" + (" or not enough moments match the prompt." if o.get("topic") else "."))
    else:
        lines.append("- Number of clips: every moment that works on its own (score weak ones honestly).")
    if ctx.get("exclude"):
        lines.append("- Already chosen (do NOT overlap these ranges, in seconds): " +
                     ", ".join(f"{a:.1f}-{b:.1f}" for a, b in ctx["exclude"]))
    if o.get("auto_length"):
        lines.append(f"- Clip length: auto (OpusClip 'Auto 0m-3m') - whatever the moment needs, between {o['min_len']} "
                     f"and {o['max_len']} seconds. Most clips 20-60 s; go past 90 s only for a story that needs it")
    else:
        lines.append(f"- Clip length: {o['min_len']}-{o['max_len']} seconds")
    if ctx.get("window"):
        a, b = ctx["window"]
        lines.append(f"- Only use the part of the video from {a:.0f} s to {b:.0f} s ({_fmt(a)}-{_fmt(b)}); "
                     f"every clip must start and end inside it.")
    if o.get("topic"):
        lines.append(f"- Prompt (ClipAnything): only moments matching \"{o['topic']}\". Score relevance 0-99. If "
                     f"nothing matches, return fewer clips (even none) and say so in notes.")
    if GENRES.get(o.get("genre") or "auto"):
        lines.append("- Genre: " + GENRES[o["genre"]])
    lang = {"vi": "Vietnamese", "en": "English"}.get(o.get("language"), "the video's language")
    lines.append(f"- Write titles, hooks, captions in: {lang}")
    if part_info:
        lines.append(f"- {part_info}")
    lines.append("")
    if transcript_part:
        lines.append("TRANSCRIPT (one line per segment: [#id start-end] text, times in mm:ss.s; give start/end in SECONDS):")
        lines.append(transcript_part)
    if ctx.get("highlights"):
        lines.append("")
        lines.append("MOST INTENSE STRETCHES (audio loudness + motion + cut rate; candidates, not verdicts):")
        lines.append(ctx["highlights"])
    if ctx.get("shots_txt"):
        lines.append("")
        lines.append("SHOTS in the candidate stretches (start-end, loudness):")
        lines.append(ctx["shots_txt"])
    if ctx.get("sheets"):
        lines.append("")
        lines.append("The attached images are contact sheets: one frame per shot, labelled '#id mm:ss duration'. "
                     "Use them to judge what actually happens on screen.")
    return "\n".join(lines)


def _jpeg_b64(path, max_w=1280):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    if im.width > max_w:
        im = im.resize((max_w, int(im.height * max_w / im.width)))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


def _parse_json(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise AIError("AI không trả về dữ liệu JSON hợp lệ. Thử lại hoặc đổi model.")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise AIError(f"AI trả về JSON lỗi ({e}). Thử lại hoặc đổi model.")


# ---------------- Claude ----------------

# Models that accept the server-side refusal fallback ("default" form).
_CLAUDE_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-sonnet-5-5"}


def _claude_client(key):
    import anthropic
    return anthropic.Anthropic(api_key=key, max_retries=3, timeout=900)


def _claude_call(key, model, user_text, images, task=CLIP_TASK):
    import anthropic
    client = _claude_client(key)
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}} for b in images]
    content.append({"type": "text", "text": user_text})
    base = dict(model=model, max_tokens=16000, system=task["system"], messages=[{"role": "user", "content": content}])
    structured = {"output_config": {"format": {"type": "json_schema", "schema": task["schema"]}}}
    attempts = []
    if model in _CLAUDE_FALLBACK_MODELS:
        attempts.append(("fallback", {**base, **structured}))
    attempts.append(("plain", {**base, **structured}))
    # older models without structured outputs: ask for JSON in the prompt instead
    attempts.append(("plain", {**base, "messages": [{"role": "user", "content": content[:-1] + [
        {"type": "text", "text": user_text + "\n\n" + task["shape"]}]}]}))
    last_err = None
    for kind, kwargs in attempts:
        try:
            if kind == "fallback":
                resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                resp = client.messages.create(**kwargs)
        except anthropic.BadRequestError as e:
            last_err = e
            continue  # feature not supported by this model/account -> next, simpler attempt
        except anthropic.AuthenticationError:
            raise AIError("API key Claude không hợp lệ.")
        except anthropic.PermissionDeniedError:
            raise AIError("API key Claude không có quyền dùng model này.")
        except anthropic.NotFoundError:
            raise AIError(f"Không tìm thấy model Claude '{model}'. Bấm 'Tải danh sách model' để chọn lại.")
        except anthropic.RateLimitError:
            raise AIError("Claude đang giới hạn tốc độ (rate limit). Đợi một chút rồi thử lại.")
        except anthropic.APIStatusError as e:
            raise AIError(f"Lỗi từ Claude ({e.status_code}): {e.message}")
        except anthropic.APIConnectionError:
            raise AIError("Không kết nối được tới Claude. Kiểm tra mạng.")
        if resp.stop_reason == "refusal":
            raise AIError("Claude từ chối xử lý nội dung này. Thử model khác hoặc chế độ Offline.")
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
        if resp.stop_reason == "max_tokens" and not text.rstrip().endswith("}"):
            raise AIError("Câu trả lời của AI bị cắt ngắn. Giảm số clip hoặc thử lại.")
        return _parse_json(text)
    raise AIError(f"Claude báo lỗi yêu cầu: {getattr(last_err, 'message', last_err)}")


def _claude_models(key):
    import anthropic
    try:
        return [m.id for m in _claude_client(key).models.list()]
    except anthropic.AuthenticationError:
        raise AIError("API key Claude không hợp lệ.")
    except anthropic.APIConnectionError:
        raise AIError("Không kết nối được tới Claude. Kiểm tra mạng.")
    except anthropic.APIStatusError as e:
        raise AIError(f"Lỗi từ Claude ({e.status_code}): {e.message}")


# ---------------- OpenAI (ChatGPT) ----------------

def _http_error(name, r):
    try:
        msg = r.json().get("error", {})
        msg = msg.get("message") if isinstance(msg, dict) else str(msg)
    except Exception:
        msg = r.text[:300]
    if r.status_code in (401, 403):
        return AIError(f"API key {name} không hợp lệ hoặc không có quyền: {msg}")
    if r.status_code == 404:
        return AIError(f"Không tìm thấy model {name}: {msg}")
    if r.status_code == 429:
        return AIError(f"{name} báo hết hạn mức hoặc giới hạn tốc độ: {msg}")
    return AIError(f"Lỗi từ {name} ({r.status_code}): {msg}")


OPENAI_BASE = "https://api.openai.com/v1"


def _chat_call(key, model, user_text, images, base=OPENAI_BASE, name="ChatGPT", task=CLIP_TASK):
    """OpenAI chat-completions format: OpenAI itself and any compatible gateway (vilao.ai, OpenRouter...)."""
    url = base.rstrip("/") + "/chat/completions"
    SYSTEM, JSON_SHAPE = task["system"], task["shape"]
    content = [{"type": "text", "text": user_text + "\n\n" + JSON_SHAPE}]
    content += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images]
    body = {"model": model, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}],
            "response_format": {"type": "json_object"}}
    headers = {"Authorization": f"Bearer {key}"}
    try:
        r = httpx.post(url, json=body, timeout=900, headers=headers)
        if r.status_code == 400 and (images or "response_format" in r.text) and task is CLIP_TASK:
            # some gateways/models reject images or JSON mode: retry plain text, JSON asked for in the prompt
            body2 = {"model": model, "messages": [{"role": "system", "content": SYSTEM},
                                                  {"role": "user", "content": user_text + "\n\n" + JSON_SHAPE}]}
            r = httpx.post(url, json=body2, timeout=900, headers=headers)
    except httpx.HTTPError:
        raise AIError(f"Không kết nối được tới {name} ({base}). Kiểm tra mạng hoặc địa chỉ API.")
    if r.status_code != 200:
        raise _http_error(name, r)
    try:
        msg = r.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError):
        raise AIError(f"{name} trả về dữ liệu không đúng chuẩn OpenAI. Kiểm tra lại địa chỉ API (thường kết thúc bằng /v1).")
    if msg.get("refusal"):
        raise AIError(f"{name} từ chối xử lý nội dung này.")
    return _parse_json(msg.get("content"))


def _openai_call(key, model, user_text, images, task=CLIP_TASK):
    return _chat_call(key, model, user_text, images, task=task)


def _list_chat_models(key, base, name):
    try:
        r = httpx.get(base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    except httpx.HTTPError:
        raise AIError(f"Không kết nối được tới {name} ({base}). Kiểm tra mạng hoặc địa chỉ API.")
    if r.status_code != 200:
        raise _http_error(name, r)
    try:
        return r.json().get("data", [])
    except ValueError:
        raise AIError(f"{name} không trả về danh sách model. Địa chỉ API thường có dạng https://.../v1")


def _openai_models(key):
    ids = [m["id"] for m in _list_chat_models(key, OPENAI_BASE, "ChatGPT")]
    skip = ("audio", "realtime", "tts", "transcribe", "image", "search", "embedding", "instruct", "moderation",
            "whisper", "dall-e", "davinci", "babbage", "codex")
    ok = [i for i in ids if (i.startswith(("gpt-", "chatgpt-")) or (i[:1] == "o" and i[1:2].isdigit()))
          and not any(s in i for s in skip)]
    return sorted(ok, reverse=True)


# ---------------- Gemini ----------------

GEMINI = "https://generativelanguage.googleapis.com/v1beta"


def _check_google_key(key):
    if key and not key.startswith("AIza"):
        raise AIError("Key này không phải key Google Gemini (key của Google bắt đầu bằng 'AIza'). Nếu key lấy từ "
                      "cổng trung gian như vilao.ai, hãy chọn 'API tuỳ chỉnh' và nhập địa chỉ API của cổng đó "
                      "(Cài đặt → Tài khoản AI → API tuỳ chỉnh → bấm vilao.ai).")


def _gemini_call(key, model, user_text, images, task=CLIP_TASK):
    _check_google_key(key)
    parts = [{"text": user_text + "\n\n" + task["shape"]}]
    parts += [{"inlineData": {"mimeType": "image/jpeg", "data": b}} for b in images]
    body = {"systemInstruction": {"parts": [{"text": task["system"]}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"}}
    model = model.removeprefix("models/")
    try:
        r = httpx.post(f"{GEMINI}/models/{model}:generateContent", json=body, timeout=900,
                       headers={"x-goog-api-key": key})
    except httpx.HTTPError:
        raise AIError("Không kết nối được tới Gemini. Kiểm tra mạng.")
    if r.status_code != 200:
        raise _http_error("Gemini", r)
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "không rõ")
        raise AIError(f"Gemini không trả lời (lý do: {reason}).")
    text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []) if not p.get("thought"))
    return _parse_json(text)


def _gemini_models(key):
    _check_google_key(key)
    try:
        r = httpx.get(f"{GEMINI}/models", params={"pageSize": 1000}, headers={"x-goog-api-key": key}, timeout=30)
    except httpx.HTTPError:
        raise AIError("Không kết nối được tới Gemini. Kiểm tra mạng.")
    if r.status_code != 200:
        raise _http_error("Gemini", r)
    out = []
    for m in r.json().get("models", []):
        name = m.get("name", "").removeprefix("models/")
        if "generateContent" in m.get("supportedGenerationMethods", []) and name.startswith("gemini") \
                and not any(s in name for s in ("embedding", "image", "tts", "live", "audio")):
            out.append(name)
    return sorted(out, reverse=True)


# ---------------- public API ----------------

def _custom_call(key, model, user_text, images, base=None, task=CLIP_TASK):
    if not base:
        raise AIError("Chưa nhập địa chỉ API cho 'API tuỳ chỉnh' (ví dụ https://api.vilao.ai/v1).")
    return _chat_call(key, model, user_text, images, base=base, name="API tuỳ chỉnh", task=task)


def _custom_models(key, base=None):
    if not base:
        raise AIError("Nhập địa chỉ API trước (ví dụ https://api.vilao.ai/v1).")
    data = _list_chat_models(key, base, "API tuỳ chỉnh")
    ids = [m.get("id") for m in data if m.get("id") and m.get("active", True)]
    chat = [i for i in ids if not any(x in i for x in ("embedding", "tts", "whisper", "dall-e", "image", "audio"))]
    return chat or ids


_CALL = {"claude": _claude_call, "openai": _openai_call, "gemini": _gemini_call, "custom": _custom_call}
_LIST = {"claude": _claude_models, "openai": _openai_models, "gemini": _gemini_models, "custom": _custom_models}


def list_models(provider, key, base=None):
    if not key:
        raise AIError("Nhập API key trước.")
    return _LIST[provider](key, base) if provider == "custom" else _LIST[provider](key)


PER_REQUEST = 10   # clips asked for in one request (keeps answers well inside the output limit)


def _split_lines(lines, k):
    """Split transcript lines into k parts of about equal duration (lines start '[#id mm:ss.s-...')."""
    import re
    if k <= 1 or len(lines) < k:
        return [lines]

    def t(ln):
        m = re.match(r"\[#?\d*\s*(\d+):([\d.]+)", ln)
        return int(m.group(1)) * 60 + float(m.group(2)) if m else None
    times = [t(ln) for ln in lines]
    known = [x for x in times if x is not None]
    if not known:
        size = -(-len(lines) // k)
        return [lines[i:i + size] for i in range(0, len(lines), size)]
    lo, hi = known[0], known[-1]
    step = (hi - lo) / k or 1
    parts = [[] for _ in range(k)]
    cur = 0
    for ln, x in zip(lines, times):
        if x is not None:
            cur = min(k - 1, int((x - lo) / step))
        parts[cur].append(ln)
    return [p for p in parts if p]


def select_clips(provider, model, key, ctx, log=print, base=None):
    """Ask the model for clips. Long transcripts, or many clips, are split into parts of the video (like OpusClip,
    which curates the whole timeline): each part is asked for its share of the clips."""
    if not key:
        raise AIError("Chưa nhập API key cho " + PROVIDERS[provider])
    if not model:
        raise AIError("Chưa chọn model. Bấm 'Tải danh sách model' rồi chọn một model.")
    transcript = ctx.get("transcript_txt", "")
    limit = CHUNK_CHARS[provider]
    lines = transcript.splitlines()
    want = int(ctx["options"].get("num_clips") or 0)
    k = max(-(-len(transcript) // limit), -(-want // PER_REQUEST), 1)
    parts = ["\n".join(p) for p in _split_lines(lines, k)] if lines else [""]
    images = [_jpeg_b64(p) for p in (ctx.get("sheets") or [])[:4]]

    all_clips, notes = [], []
    total_len = sum(len(p) for p in parts) or 1
    asked = 0
    for i, part in enumerate(parts):
        c = dict(ctx)
        info = ""
        if len(parts) > 1:
            info = f"This is part {i + 1} of {len(parts)} of the transcript (in time order); propose clips from this part only."
            if want:
                share = want - asked if i == len(parts) - 1 else max(1, round(want * len(part) / total_len))
                asked += share
                c["options"] = dict(ctx["options"], num_clips=share)
        log(f"Đang hỏi {PROVIDERS[provider]} ({model})" + (f" - phần {i + 1}/{len(parts)}" if len(parts) > 1 else "") + "...")
        args = (key, model, build_user_text(c, part, info), images if i == 0 else [])
        data = _CALL[provider](*args, base=base) if provider == "custom" else _CALL[provider](*args)
        all_clips += data.get("clips") or []
        if data.get("notes"):
            notes.append(str(data["notes"]))
    return all_clips, " ".join(notes)


def frame_shots(provider, model, key, sheet_path, ids, base=None):
    """AI camera operator: one contact sheet of numbered shots -> {id: {layout, focus_x, zoom, focus}}."""
    text = ("Frames to reframe (numbers printed top-left of each frame): " + ", ".join(f"#{i}" for i in ids) +
            ". The yellow box is the current automatic crop; improve it where it misses the face, the expression "
            "or the action.")
    args = (key, model, text, [_jpeg_b64(sheet_path, max_w=1600)])
    data = _CALL[provider](*args, base=base, task=FRAME_TASK) if provider == "custom" else \
        _CALL[provider](*args, task=FRAME_TASK)
    out = {}
    for sh in data.get("shots") or []:
        try:
            lay = sh.get("layout") if sh.get("layout") in ("fit", "split") else "fill"
            out[int(sh["id"])] = {"layout": lay,
                                  "crop_x": max(0.0, min(1.0, float(sh.get("focus_x", 0.5)))),
                                  "crop_x2": max(0.0, min(1.0, float(sh.get("focus_x2", sh.get("focus_x", 0.5))))),
                                  "zoom": min(1.4, max(1.0, float(sh.get("zoom") or 1.0))),
                                  "focus": str(sh.get("focus", ""))[:60]}
        except (TypeError, ValueError, KeyError):
            continue
    return out


# ---------------- localization (target markets) ----------------

LOCALIZE_SYSTEM = """You localize short vertical videos (TikTok, Reels, Shorts) for a specific country so they reach
and convince viewers THERE organically. You are a native creator of that market, not a translator.
For every clip you receive the on-screen hook, the post copy and the subtitle lines (in order, with times).
- lines: one output line per input line, same count and order. Natural spoken subtitles a native would write;
  keep each line about as short as the original (it is shown for the same seconds). Keep names, brands, numbers.
  Convert money/units the viewer would not understand by adding the local equivalent, e.g.
  "800 triệu" -> "800M VND (~$32K)". Never add claims the speaker did not make.
- hook_title: <= 8 words, punchy, in the market's language and humour; not a literal translation.
- caption_tiktok: FIRST LINE = the search phrase people in that market actually type (TikTok/Reels search SEO),
  then 1 short line of value or curiosity. caption_reels: hook line + 1-3 lines + soft CTA. caption_shorts:
  searchable title-like line <= 70 chars. youtube_title (<= 70 chars) and youtube_description (2-4 lines) for
  YouTube's title/description translation.
- hashtags: 3-6 that natives in THAT country follow: 1 broad topic tag, 2-3 niche tags in the market's language,
  optionally 1 community/geo tag used there. No #fyp/#viral spam, no tags in the source language.
- search_keywords: 3-5 phrases natives type into search for this topic.
- If the market speaks the source language, keep the lines as they are (copy them) and only adapt the copy,
  hashtags and keywords to that country. Answer with JSON only."""

LOCALIZE_SCHEMA = {
    "type": "object",
    "properties": {"clips": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "hook_title": {"type": "string"}, "title": {"type": "string"},
                       "caption_tiktok": {"type": "string"}, "caption_reels": {"type": "string"},
                       "caption_shorts": {"type": "string"}, "youtube_title": {"type": "string"},
                       "youtube_description": {"type": "string"},
                       "hashtags": {"type": "array", "items": {"type": "string"}},
                       "search_keywords": {"type": "array", "items": {"type": "string"}},
                       "lines": {"type": "array", "items": {"type": "string"}}},
        "required": ["id", "hook_title", "title", "caption_tiktok", "caption_reels", "caption_shorts",
                     "youtube_title", "youtube_description", "hashtags", "search_keywords", "lines"],
        "additionalProperties": False}},
        "notes": {"type": "string"}},
    "required": ["clips", "notes"], "additionalProperties": False,
}

LOCALIZE_TASK = {"system": LOCALIZE_SYSTEM, "schema": LOCALIZE_SCHEMA,
                 "shape": 'Return exactly: {"clips": [{"id": int, "hook_title": str, "title": str, "caption_tiktok": '
                          'str, "caption_reels": str, "caption_shorts": str, "youtube_title": str, '
                          '"youtube_description": str, "hashtags": [str], "search_keywords": [str], "lines": [str]}], '
                          '"notes": str}'}


def localize(provider, model, key, market, source_lang, clips, base=None, log=print):
    """clips: [{"id", "title", "hook_title", "captions": {...}, "hashtags", "lines": [{"s","e","text"}]}]
    market: markets.MARKETS entry. Returns {id: localized dict} with exactly len(lines) lines per clip."""
    if not key or not model:
        raise AIError("Bản địa hoá cần AI: chọn Claude/ChatGPT/Gemini/API tuỳ chỉnh và nhập API key.")
    out = {}
    batch, size = [], 0
    batches = []
    for c in clips:  # keep requests a reasonable size
        n = sum(len(x["text"]) for x in c["lines"]) + 600
        if batch and size + n > 24000:
            batches.append(batch)
            batch, size = [], 0
        batch.append(c)
        size += n
    if batch:
        batches.append(batch)
    for b in batches:
        payload = [{"id": c["id"], "title": c.get("title", ""), "hook_title": c.get("hook_title", ""),
                    "captions": c.get("captions", {}), "hashtags": c.get("hashtags", []),
                    "lines": [f"[{_fmt(x['s'])}-{_fmt(x['e'])}] {x['text']}" for x in c["lines"]]} for c in b]
        text = (f"Target market: {market['country']}. Write in: {market['lang_name']}. "
                f"Source language of the video: {source_lang or 'unknown'}.\n"
                f"Return the subtitle lines WITHOUT the [time] prefixes.\n\n"
                + json.dumps(payload, ensure_ascii=False))
        log(f"AI đang bản địa hoá {len(b)} clip cho {market['label']}...")
        args = (key, model, text, [])
        data = _CALL[provider](*args, base=base, task=LOCALIZE_TASK) if provider == "custom" else \
            _CALL[provider](*args, task=LOCALIZE_TASK)
        for item in data.get("clips") or []:
            try:
                cid = int(item["id"])
            except (KeyError, TypeError, ValueError):
                continue
            src = next((c for c in b if c["id"] == cid), None)
            if not src:
                continue
            lines = [str(x).strip() for x in item.get("lines") or []]
            n = len(src["lines"])
            lines = (lines + [x["text"] for x in src["lines"][len(lines):]])[:n]  # same count, whatever happens
            item["lines"] = [__import__("re").sub(r"^\[[\d:.\-– ]+\]\s*", "", x) for x in lines]
            out[cid] = item
    return out
