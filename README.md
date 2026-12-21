# Auto Clipper

App Windows biến video dài thành clip dọc 9:16 cho TikTok, Reels và Shorts, theo cách OpusClip làm. Dán link YouTube (hoặc chọn file), bấm **Tạo clip**, nhận về clip đã cắt, đổi khung và gắn phụ đề, kèm caption và hashtag.

Mọi bước xử lý chạy trên máy bạn: không cần gửi file lên đâu và không giới hạn dung lượng.

## Cài đặt

1. Vào mục **Releases** (hoặc **Actions → bản build mới nhất → Artifacts**) của repo này và tải `AutoClipper-Setup-x.y.z.exe`.
2. Chạy file cài. Nếu Windows SmartScreen cảnh báo, bấm **More info → Run anyway** (app chưa có chữ ký số).
3. Mở **Auto Clipper** từ Start Menu hoặc Desktop.

Lần chạy đầu, app tự tải các công cụ cần thiết (yt-dlp, ffmpeg, Deno; khoảng 200 MB, chỉ tải một lần) vào `%LOCALAPPDATA%\AutoClipper\tools`.

## Cách dùng

1. **Video**: dán link YouTube, TikTok, Instagram, Facebook, Twitch..., hoặc bấm *Tải file lên*.
   Bài Instagram/TikTok giới hạn đối tượng cần đăng nhập: app tự thử lấy đăng nhập từ trình duyệt trên máy; hoặc chọn
   trình duyệt / file `cookies.txt` trong **Cài đặt → Tải video**.
2. **AI chọn đoạn hay**:
   - *Offline*: miễn phí, chọn đoạn theo âm lượng, chuyển động và câu mở đầu.
   - *Claude / ChatGPT / Gemini*: dán API key, bấm **Tải danh sách** rồi chọn model. AI chọn đoạn, chấm điểm viral, viết tiêu đề hook và caption. Bạn trả phí cho nhà cung cấp theo lượt dùng.
     - Lấy API key Claude: https://console.anthropic.com/settings/keys
     - Lấy API key ChatGPT: https://platform.openai.com/api-keys
     - Lấy API key Gemini: https://aistudio.google.com/apikey
3. **Clip**: số clip, độ dài, và ô *Chỉ lấy* để chọn theo chủ đề (ví dụ "những đoạn hài hước", "đoạn nói về marketing").
4. Bấm **Tạo clip**. Clip, ảnh bìa và `report.md` (điểm viral, caption, hashtag) được lưu vào
   `Videos\AutoClipper\<ngày>\<giờ> - <tên video>\`.
5. Mỗi clip có nút **Xem clip**, **✎ Sửa**, **Copy** caption và **Vị trí** (mở thư mục, chọn sẵn file).
   Trình **✎ Sửa** có khung xem trước trực tiếp: kéo tiêu đề/phụ đề để di chuyển, lăn chuột để đổi cỡ, kéo ngang hình để
   dời khung dọc của từng cảnh, nhấp đúp để đổi Lấp đầy ↔ Nền mờ, nút zoom 1x/1.2x/1.4x; 10 kiểu chữ phụ đề, 6 phông và
   7 kiểu khung tiêu đề.
6. Trang **Dự án**: xem theo ngày, tìm theo tên, xem dung lượng, đổi tên, dọn file tạm (video gốc đã tải) hoặc xoá dự án.

API key được mã hoá bằng Windows DPAPI (gắn với tài khoản Windows của bạn) và chỉ gửi tới nhà cung cấp AI bạn chọn.

## Thị trường mục tiêu (bản địa hoá, phân phối organic)

Nền tảng chọn người xem dựa trên ngôn ngữ nói/phụ đề/chữ trên video, caption và từ khoá, hashtag, giờ đăng, khu vực
của tài khoản và vị trí gắn kèm. Ở trang Tạo clip, chọn nước muốn nhắm tới (Mỹ, Anh, Úc, Philippines, Ấn Độ,
Indonesia, Malaysia, Brazil, Mexico/Mỹ Latinh, Tây Ban Nha, Pháp, Đức, Việt Nam). Với AI, mỗi clip có thêm 1 bản cho
mỗi nước:

- Phụ đề viết lại bằng tiếng bản địa (giữ đúng thời gian; đổi tiền tệ/đơn vị sang thứ người xem hiểu), tuỳ chọn
  **song ngữ** (dòng gốc nhỏ bên dưới).
- Tiêu đề hook, caption TikTok/Reels/Shorts, hashtag người bản địa theo dõi, từ khoá tìm kiếm (dòng đầu caption).
- File phụ đề `.srt` từng ngôn ngữ (`phu_de/`) và `youtube_localizations.txt` (tiêu đề/mô tả dịch cho YouTube Studio).
- **Lịch đăng** theo giờ cao điểm của từng nước, đổi sang giờ máy của bạn, và checklist tín hiệu phân phối trong
  `report.md`.

Lưu ý: TikTok phân phối trước hết tới khu vực của tài khoản; nên dùng tài khoản riêng đang hoạt động ở thị trường đó.
App không giả lập vị trí.

## Khám phá nguồn (tìm video để clip)

- **Chọn nền tảng để quét**: YouTube video dài, YouTube Shorts, TikTok, Instagram Reels, Twitch, Kick, Dailymotion,
  Bilibili, X (Twitter), Rumble. Nhiều từ khoá cách nhau bằng dấu phẩy.
  - TikTok/Instagram tìm theo hashtag và cần đăng nhập (trình duyệt hoặc `cookies.txt`).
  - Twitch/Kick/X/Rumble không có tìm kiếm công khai: gõ tên kênh, app lấy clip hot 7 ngày + VOD mới (Twitch).
- **Kênh theo dõi**: dán link kênh của các creator trong campaign; app gom video mới nhất của tất cả các kênh.
- **Bộ lọc viral**: lượt xem tối thiểu, view/giờ tối thiểu, điểm Hot tối thiểu, loại trừ từ, chỉ video **vượt trội**
  (nhiều view gấp ≥2 lần mức thường của kênh), sắp xếp theo Hot / view/giờ / vượt trội / lượt xem / mới nhất.
- Mỗi video có **điểm Hot** (tốc độ tăng view mỗi giờ, độ mới, độ dài phù hợp để cắt, tương tác, mức vượt trội) và nhãn
  *Vượt trội x5*, *Đang lên*, *Mới*, *Dài*, *Đã cắt*.
- **▶ Xem** ngay trong app (không cần mở trình duyệt): video, lượt xem/thích, **caption / mô tả** và **lời thoại** của
  video, có nút Copy caption / Copy hashtag / Copy link.
- **🔖 Lưu** link vào **Kho link**, chia theo dự án / campaign: xem lại, copy tất cả link, cắt cả dự án một lần,
  dán thêm link bằng tay.
- **Đăng nhập nền tảng ngay trong app** (TikTok, Instagram, X, Facebook, Twitch, YouTube): nút 🔒 mở cửa sổ đăng
  nhập, đăng nhập như trên web, app nhớ phiên cho mọi lần quét và tải sau. Nền tảng cần đăng nhập có dấu 🔒 trên nút chọn.
- Tick nhiều video → **Thêm vào hàng chờ**: app tự tải và cắt lần lượt với cài đặt ở trang Tạo clip.

## Tính năng

- Tự tải video và phụ đề từ link. Có phụ đề YouTube thì dùng luôn, không có thì tự chép lời bằng Whisper (chạy offline, hỗ trợ tiếng Việt).
- Đổi khung **theo từng cảnh** bằng bộ nhận diện khuôn mặt YuNet: bám người đang nói (nhận ra miệng đang mấp máy),
  lia theo mặt di chuyển, tự zoom 1.2–1.4x vào mặt nhỏ ở cảnh rộng, không có người thì bám vào chỗ có hành động; cảnh
  có nhiều người đứng xa nhau thì giữ nguyên khung trên nền mờ. Tự cắt viền đen có sẵn trong video.
- **AI chọn khung hình** (khi dùng Claude/ChatGPT/Gemini/API): AI xem ảnh từng cảnh để chọn mặt, biểu cảm hoặc hành động cần bám.
- **Nhịp dựng giữ chân người xem**: cắt khoảng lặng và từ đệm ("ừm", "à", "uh"), tô màu từ khoá (số, tiền, từ mạnh),
  thanh tiến trình dưới đáy video.
- Thẻ **tiêu đề hook** ở đầu clip và **phụ đề tô màu từng từ** với 10 kiểu chữ trend: Cổ điển vàng, Hormozi, MrBeast,
  Hộp màu, Neon, Karaoke, Từng chữ, Tối giản, Nền đen, Viết tay.
- Âm lượng chuẩn hoá -14 LUFS, giữ nguyên fps gốc (tối đa 60), kết thúc bằng màn đen.
- Chọn đoạn theo chủ đề, giống tính năng ClipAnything.

## Cắt clip theo cách OpusClip

- **Virality Score 0–99** gồm 4 điểm thành phần như OpusClip: *Hook* (3 giây đầu có giữ chân không), *Flow* (mạch
  lạc, kết thúc trọn ý), *Value* (giá trị, cảm xúc), *Trend* (hợp xu hướng); khi có câu lệnh chủ đề thì thêm điểm
  *Prompt* (độ khớp chủ đề). Clip xếp từ điểm cao xuống thấp.
- **Số clip tự động theo độ dài video** (để trống ô số clip): 0–3 phút 1–2 clip, 3–10 phút 3–9, 10–30 phút 9–20,
  30–60 phút 20–30, 1–2 giờ 30–40, trên 2 giờ 40–55. AI quét đều cả video theo từng phần thay vì chỉ đầu video.
- **Độ dài clip** như menu của OpusClip: Tự động (mặc định, 0–3 phút: AI để từng khoảnh khắc tự quyết, đa số 20–60
  giây), <30s, 30–59s, 60–89s, 90s–3 phút, 3–5, 5–10, 10–15 phút.
- **Cắt đúng đầu câu, cuối câu**: clip luôn mở bằng chữ đầu của một câu và kết thúc sau chữ cuối của một câu (theo dấu
  câu hoặc chỗ ngắt hơi), không bao giờ bắt đầu giữa ý hay dừng trước cao trào. Clip trùng phần lớn với một clip điểm cao
  hơn thì bị bỏ, không cắt cụt giữa chừng.
- **Dọn lời nói (Speech cleanup)**: bỏ khoảng lặng, tiếng đệm ("ờ", "ừm", "uh") và lần nói hỏng (nói lắp, nói lại cả
  cụm: "mình nghĩ, mình nghĩ là..." chỉ giữ lần nói sau). Từ láy tiếng Việt như "từ từ", "dần dần" được giữ nguyên.
- **Thể loại video** (`genre`): podcast, Q&A, webinar, listicle, vlog, bình luận, truyền cảm hứng, gaming, thể thao,
  giáo dục, hài. Mỗi thể loại có cách chọn mở đầu/kết thúc riêng.
- **Khoảng thời gian xử lý** (`range_start`/`range_end`, giây): chỉ cắt clip trong một đoạn của video.
- **Chia đôi màn hình** (split screen): hai người nói chuyện ở hai bên khung hình thì mỗi người một nửa màn hình
  (người bên trái ở trên), phụ đề đặt ở giữa đường chia như OpusClip.

## Lưu ý

- Chỉ cắt clip từ video bạn có quyền sử dụng (kênh của bạn hoặc đã được cho phép).
- Nếu YouTube bắt đăng nhập ("not a bot"), hãy mở YouTube bằng trình duyệt trên máy và đăng nhập, rồi thử lại. Có thể tải video bằng cách khác rồi dùng *Chọn file...*.
- Lần đầu dùng Whisper, app tải model nhận dạng giọng nói (khoảng 500 MB với model `small`).

## Giao diện Electron (từ bản 3.0)

Cửa sổ app là Electron (Chromium): cuộn, chuyển trang, xem clip mượt hơn bản Tk cũ. Phần xử lý video vẫn là Python,
chạy nền dưới dạng `AutoClipperBackend.exe` mà cửa sổ tự bật/tắt và nói chuyện qua `127.0.0.1` (cổng ngẫu nhiên,
có mã bảo vệ; không mở ra mạng ngoài).

- **Tạo clip**: đủ tuỳ chọn kiểu OpusClip: số clip *Tự động* theo độ dài video, độ dài *Tự động (0–3 phút)* / <30s /
  30–59s / 60–89s / 90s–3 phút / 3–5 / 5–10 / 10–15 phút, **thể loại video**, **khoảng thời gian xử lý** (Từ–Đến),
  câu lệnh chọn đoạn (ClipAnything), khung Tự động (có chia đôi màn hình khi hai người nói chuyện).
- **Kết quả**: lưới clip với **Virality Score** và 4 điểm thành phần *Hook / Flow / Value / Trend* (+ *Prompt* khi có
  câu lệnh), rê chuột lên ảnh để xem trước, **▶ Xem clip** ngay trong app kèm caption từng nền tảng để copy.
- Kéo thả file video vào trang Tạo clip; thanh tiến trình nhỏ ở góc trái khi đang ở trang khác.
- Trình **✎ Sửa** (khung xem trước trực tiếp) vẫn mở thành cửa sổ riêng như trước.
- Cửa sổ đăng nhập TikTok/Instagram/... vẫn dùng WebView2 như trước.

## Build từ mã nguồn

```bash
pip install -r requirements.txt pyinstaller
python build.py                                   # -> dist/AutoClipperBackend/ (bộ xử lý Python)
dist/AutoClipperBackend/AutoClipperBackend --selftest selftest   # tự kiểm tra toàn bộ quy trình

cd electron && npm ci
npm start                                         # chạy thử giao diện với mã Python (AUTOCLIPPER_PYTHON=python)
npx electron-builder --win --dir                  # -> dist-electron/win-unpacked/ (kèm bộ xử lý ở resources/backend)
```

Bộ cài (`installer/autoclipper.iss`) đóng gói `dist-electron/win-unpacked`, cùng AppId với bản cũ nên cài đè lên là
nâng cấp.

Bộ cài Windows được build tự động bằng GitHub Actions (`.github/workflows/build.yml`) mỗi khi đẩy code lên nhánh `main`, hoặc tạo tag `v*` để phát hành bản Release.

Phần xử lý trong `app/engine/` dùng chung với skill `auto-clipper` của Claude.

Font Inter, Anton, Bangers, Be Vietnam Pro, Paytone One và Patrick Hand được dùng theo giấy phép SIL Open Font License
(`assets/fonts/LICENSE-*.txt`). Model nhận diện khuôn mặt YuNet (OpenCV Zoo) theo giấy phép MIT
(`assets/models/LICENSE-yunet.txt`).
