import threading
import subprocess
import json
from pathlib import Path

import av
import imageio_ffmpeg
import pytest

from removebg.application import youtube_download
from removebg.infrastructure import youtube_video
from removebg.infrastructure import browser_capture, public_network


@pytest.mark.parametrize("url", [
    "https://fcaimg.com/v/XKpZWWoH1",
    "https://media.twimg.date/UZtntO1w1.mp4",
    "https://108.181.6.9/video/",
])
def test_generic_download_accepts_public_video_urls(url):
    assert youtube_video.platform_url(url, "Link umum") == url


def test_generic_download_unwraps_cpo_proxy_page_to_source_url():
    proxy_url = (
        "https://108.181.6.9/video-68JiF1TSNZF/booty-beauty-of-the-week-07-26/"
        "?__cpo=aHR0cHM6Ly93d3cuZXBvcm5lci5jb20"
    )
    assert youtube_video.platform_url(proxy_url, "Link umum") == (
        "https://www.eporner.com/video-68JiF1TSNZF/booty-beauty-of-the-week-07-26/"
    )


@pytest.mark.parametrize("url", [
    "file:///video.mp4",
    "http://127.0.0.1:7860/api/health",
    "http://192.168.1.1/video.mp4",
    "https://localhost/video.mp4",
    "https://user:pass@example.com/video.mp4",
])
def test_generic_download_rejects_local_or_invalid_urls(url):
    with pytest.raises(ValueError):
        youtube_video.platform_url(url, "Link umum")


@pytest.mark.parametrize("url", [
    "https://example.com/video-page",
    "http://8.8.8.8/video.mp4",
])
def test_browser_capture_accepts_public_http_urls(url, monkeypatch):
    monkeypatch.setattr(public_network.socket, "getaddrinfo", lambda *_args, **_kwargs: [(None, None, None, None, ("93.184.216.34", 0))])
    assert browser_capture.is_public_http_url(url)


@pytest.mark.parametrize("url", [
    "file:///C:/secret.txt",
    "http://127.0.0.1:7860/api/health",
    "http://192.168.1.1/video.mp4",
    "https://localhost/video",
    "https://user:pass@example.com/video",
])
def test_browser_capture_rejects_non_public_urls(url):
    assert not browser_capture.is_public_http_url(url)


def test_browser_capture_rejects_hosts_resolving_to_private_addresses(monkeypatch):
    monkeypatch.setattr(public_network.socket, "getaddrinfo", lambda *_args, **_kwargs: [(None, None, None, None, ("10.0.0.4", 0))])
    assert not browser_capture.is_public_http_url("https://example.com/video")


def test_browser_capture_reports_dns_failures_as_connection_issues(monkeypatch):
    def fail_dns(*_args, **_kwargs):
        raise public_network.socket.gaierror("name resolution failed")

    monkeypatch.setattr(public_network.socket, "getaddrinfo", fail_dns)
    assert "DNS" in browser_capture.public_http_url_error("https://example.com/video")


def test_youtube_bot_check_retries_with_android_client(tmp_path, monkeypatch):
    calls = []

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options
            calls.append(options)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def extract_info(self, url, download):
            assert url == "https://youtu.be/video-id"
            assert download is True
            if len(calls) == 1:
                raise Exception("Sign in to confirm you’re not a bot")
            (tmp_path / "video.mp4").write_bytes(b"video")
            return {"title": "Test video"}

    monkeypatch.setattr(youtube_video, "YoutubeDL", FakeYoutubeDL)
    progress = []
    result = youtube_video.download_video(
        "https://youtu.be/video-id", "YouTube", "Terbaik", tmp_path,
        lambda value, message: progress.append((value, message)), threading.Event(),
    )

    assert len(calls) == 2
    assert "extractor_args" not in calls[0]
    assert calls[1]["extractor_args"] == {"youtube": {"player_client": ["android"]}}
    assert result == (tmp_path / "video.mp4", "Test video")
    assert "mode tanpa login" in progress[-1][1]


def test_tiktok_download_uses_public_provider_and_streams_video(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    monkeypatch.setattr(youtube_download, "OUTPUTS", output_dir)
    monkeypatch.setattr(youtube_download, "prepare_dirs", lambda: output_dir.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(youtube_download, "_transcode_tiktok_to_h264", lambda source, target, *_: source.replace(target))
    calls = []

    class Response:
        def __init__(self, payload=None, headers=None, chunks=()):
            self.payload = payload
            self.headers = headers or {}
            self.chunks = chunks

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload if self.payload is not None else json.loads(self.text)

        def iter_content(self, chunk_size):
            assert chunk_size == 256 * 1024
            yield from self.chunks

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        if url == "https://www.tikwm.com/api/":
            return Response({
                "code": 0,
                "data": {
                    "id": "1234567890123456789",
                    "title": "Demo clip",
                    "hdplay": "https://v16m.tiktokcdn-us.com/video.mp4?token=demo",
                },
            })
        return Response(
            headers={"Content-Type": "video/mp4", "Content-Length": "10"},
            chunks=[b"video", b"bytes"],
        )

    monkeypatch.setattr(youtube_download.requests, "get", fake_get)
    updates = []
    result = youtube_download.run_tiktok_video_download(
        "https://www.tiktok.com/@creator/video/1234567890123456789",
        "my-video", lambda value, message: updates.append((value, message)), threading.Event(),
    )

    assert len(calls) == 2
    assert calls[0][0] == "https://www.tikwm.com/api/"
    assert calls[0][1]["params"]["url"].endswith("1234567890123456789")
    assert calls[1][0].startswith("https://v16m.tiktokcdn-us.com/")
    assert result["title"] == "my-video"
    assert result["size"] == 10
    assert Path(result["path"]).read_bytes() == b"videobytes"
    assert updates[-1] == (1, "Unduhan TikTok selesai.")


def test_instagram_public_graphql_downloads_carousel_without_login(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    monkeypatch.setattr(youtube_download, "OUTPUTS", output_dir)
    monkeypatch.setattr(youtube_download, "prepare_dirs", lambda: output_dir.mkdir(parents=True, exist_ok=True))
    image_urls = [f"https://scontent.cdninstagram.com/photo-{index}.jpg?stp=dst-jpg_e35_p1080x1080" for index in (1, 2)]

    class Response:
        headers = {"Content-Type": "image/jpeg"}

        def __init__(self, payload=None, text=""):
            self.payload = payload
            self.text = text

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

        def iter_content(self, chunk_size):
            assert chunk_size == 256 * 1024
            yield b"photo"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class Cookies:
        def get(self, key):
            return "csrf-token" if key == "csrftoken" else None

    class FakeSession:
        def __init__(self):
            self.headers = {}
            self.cookies = Cookies()
            self.get_calls = []

        def get(self, url, **kwargs):
            self.get_calls.append(url)
            if url == "https://www.instagram.com/":
                return Response(text='["LSD",[],{"token":"lsd-token"}')
            if "get_ruling_for_content" in url:
                return Response(payload={"status": "ok"})
            return Response()

        def post(self, url, **kwargs):
            assert url == "https://www.instagram.com/api/graphql"
            assert kwargs["data"]["doc_id"] == youtube_download._INSTAGRAM_POLARIS_POST_QUERY
            assert json.loads(kwargs["data"]["variables"]) == {"media_id": "4021496157832799036"}
            return Response(payload={"data": {"xig_polaris_media": {"if_not_gated_logged_out": {
                "code": "DfPOXLhOOM8",
                "carousel_media": [
                    {"image_versions2": {"candidates": [
                        {"url": image_url.replace("1080x1080", "320x320")},
                        {"url": image_url},
                    ]}}
                    for image_url in image_urls
                ],
            }}}})

        def close(self):
            return None

    session = FakeSession()
    monkeypatch.setattr(youtube_download.requests, "Session", lambda: session)
    result = youtube_download.run_instagram_photo_download(
        "https://www.instagram.com/p/DfPOXLhOOM8/", "ig-carousel",
        lambda *_: None, threading.Event(),
    )

    assert [image["filename"] for image in result["images"]] == ["ig-carousel-01.jpg", "ig-carousel-02.jpg"]
    assert [Path(image["path"]).read_bytes() for image in result["images"]] == [b"photo", b"photo"]
    assert session.get_calls[-2:] == image_urls


def test_instagram_non_json_response_falls_back_to_public_preview(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    monkeypatch.setattr(youtube_download, "OUTPUTS", output_dir)
    monkeypatch.setattr(youtube_download, "prepare_dirs", lambda: output_dir.mkdir(parents=True, exist_ok=True))
    thumbnail = "https://scontent.cdninstagram.com/preview.jpg"

    class Response:
        headers = {"Content-Type": "image/jpeg"}

        def __init__(self, payload=None, text=""):
            self.payload = payload
            self.text = text

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload if self.payload is not None else json.loads(self.text)

        def iter_content(self, chunk_size):
            assert chunk_size == 256 * 1024
            yield b"preview"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class Cookies:
        def get(self, key):
            return "csrf-token" if key == "csrftoken" else None

    class FakeSession:
        def __init__(self):
            self.headers = {}
            self.cookies = Cookies()
            self.query_attempts = 0

        def get(self, url, **_):
            if url == "https://www.instagram.com/":
                return Response(text='["LSD",[],{"token":"lsd-token"}')
            if "get_ruling_for_content" in url:
                return Response(payload={"status": "ok"})
            if "oembed" in url:
                return Response(payload={"type": "rich", "thumbnail_url": thumbnail})
            return Response()

        def post(self, *_args, **_kwargs):
            self.query_attempts += 1
            return Response(text="<html>Instagram page</html>")

        def close(self):
            return None

    session = FakeSession()
    monkeypatch.setattr(youtube_download.requests, "Session", lambda: session)
    result = youtube_download.run_instagram_photo_download(
        "https://www.instagram.com/p/DfPOXLhOOM8/", "ig-preview",
        lambda *_: None, threading.Event(),
    )

    assert session.query_attempts == 2
    assert len(result["images"]) == 1
    assert result["notice"].startswith("Instagram hanya memberikan pratinjau")
    assert Path(result["images"][0]["path"]).read_bytes() == b"preview"


def test_tiktok_hd_hevc_is_converted_to_h264_at_same_resolution(tmp_path):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    source = tmp_path / "hevc.mp4"
    target = tmp_path / "h264.mp4"
    subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=red:s=64x48:r=5:d=0.5",
        "-c:v", "libx265", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p", str(source),
    ], check=True)

    dimensions = youtube_download._transcode_tiktok_to_h264(
        source, target, threading.Event(), lambda *_: None,
    )

    with av.open(str(target)) as container:
        stream = next(stream for stream in container.streams if stream.type == "video")
        assert stream.codec_context.name == "h264"
        assert (stream.codec_context.width, stream.codec_context.height) == dimensions == (64, 48)


@pytest.mark.parametrize("url", [
    "http://v16m.tiktokcdn-us.com/video.mp4",
    "https://evil.example/video.mp4",
    "https://tiktok.com/video.mp4",
])
def test_tiktok_media_url_must_use_https_cdn(url):
    assert not youtube_download._is_tiktok_cdn_url(url)


def test_tiktok_media_url_accepts_tiktok_cdn_subdomain():
    assert youtube_download._is_tiktok_cdn_url("https://v16m.tiktokcdn-us.com/video.mp4")


@pytest.mark.parametrize("ad_url", [
    "https://googleads.g.doubleclick.net/pagead/ads",
    "https://ve.samletfalco.com/r2ZFo1QowXYGy0Q5G/121024",
    "https://738f74658a.c101f81619.com/f0f80e0ab8f41c5a7ba953da6906ef8b.js",
    "https://cdn.exoclick.com/ads.js",
    "https://randomads.example/vast.xml",
])
def test_ad_blocker_flags_ad_and_popunder_urls(ad_url):
    assert browser_capture.is_ad_or_tracker_url(ad_url, "serverhoss.com")


@pytest.mark.parametrize("safe_url", [
    "https://serverhoss.com/stream.php?id=abc",
    "https://mp4-10.overfetch.video/s/token/12345/i/clip",
    "https://cdnjs.cloudflare.com/ajax/libs/jquery/3.5.1/jquery.min.js",
])
def test_ad_blocker_preserves_video_and_player_urls(safe_url):
    assert not browser_capture.is_ad_or_tracker_url(safe_url, "serverhoss.com")


def test_hls_classifier_distinguishes_master_media_and_drm():
    master = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\n720p.m3u8\n"
    media = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg0.ts\n"
    drm = b"#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI=\"skd://widevine\"\n#EXTINF:6.0,\nseg0.ts\n"

    assert browser_capture._classify_hls_body(master)["kind"] == "hls_master"
    assert browser_capture._classify_hls_body(master)["drm"] is False
    assert browser_capture._classify_hls_body(media)["kind"] == "hls_media"
    assert browser_capture._classify_hls_body(drm)["drm"] is True
    assert browser_capture._classify_hls_body(b"<html>not hls</html>") is None


def test_sanitize_download_headers_filters_unsafe_and_disallowed_headers():
    cleaned = browser_capture.sanitize_download_headers({
        "referer": "https://serverhoss.com/",
        "User-Agent": "Mozilla/5.0",
        "X-Evil": "drop-me",
        "Cookie": "a=1\r\nInjected: bad",
        "Origin": "https://serverhoss.com",
    })
    assert cleaned == {
        "Referer": "https://serverhoss.com/",
        "User-Agent": "Mozilla/5.0",
        "Origin": "https://serverhoss.com",
    }


def test_generic_link_falls_back_to_headless_adfree_extractor_with_headers(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    monkeypatch.setattr(youtube_download, "OUTPUTS", output_dir)
    monkeypatch.setattr(youtube_download, "prepare_dirs", lambda: output_dir.mkdir(parents=True, exist_ok=True))

    download_calls = []

    def fake_download_video(url, platform, quality, folder, progress, cancel, http_headers=None, fallback_title=None, referer=None):
        download_calls.append({"url": url, "headers": http_headers, "title": fallback_title})
        if len(download_calls) == 1:
            raise ValueError("Unsupported URL")
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / "video.mp4"
        out.write_bytes(b"mp4-video-data")
        return out, fallback_title or "Video"

    def fake_extract(url, progress, cancel):
        assert url == "https://embed.example/e/abc123"
        return {
            "url": "https://cdn.example/stream/abc123",
            "type": "Video MP4 · 5.5 MB",
            "headers": {"Referer": "https://embed.example/", "User-Agent": "Mozilla/5.0"},
            "title": "Demo Embed Clip",
            "blocked_ads": 9,
        }

    monkeypatch.setattr(youtube_download, "download_video", fake_download_video)
    monkeypatch.setattr(youtube_download, "extract_media_from_page", fake_extract)

    result = youtube_download.run_video_download(
        "https://embed.example/e/abc123",
        "Link umum",
        "Terbaik",
        "",
        lambda *_: None,
        threading.Event(),
    )

    assert len(download_calls) == 2
    assert download_calls[1]["url"] == "https://cdn.example/stream/abc123"
    assert download_calls[1]["headers"] == {"Referer": "https://embed.example/", "User-Agent": "Mozilla/5.0"}
    assert result["title"] == "Demo Embed Clip"
    assert result["blocked_ads"] == 9
    assert Path(result["path"]).read_bytes() == b"mp4-video-data"


def test_generic_link_with_fake_mp4_html_extension_still_falls_back_to_extractor(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    monkeypatch.setattr(youtube_download, "OUTPUTS", output_dir)
    monkeypatch.setattr(youtube_download, "prepare_dirs", lambda: output_dir.mkdir(parents=True, exist_ok=True))

    calls = []

    def fake_download_video(url, platform, quality, folder, progress, cancel, http_headers=None, fallback_title=None, referer=None):
        calls.append(url)
        if len(calls) == 1:
            raise ValueError("Unsupported URL: https://cdn3.videy.example/5a4aa6d5.mp4")
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / "video.mp4"
        out.write_bytes(b"real-video-bytes")
        return out, fallback_title or "Video"

    monkeypatch.setattr(youtube_download, "download_video", fake_download_video)
    monkeypatch.setattr(
        youtube_download,
        "extract_media_from_page",
        lambda url, progress, cancel: {
            "url": "https://cdn2.real.example/be4qbt5x1.mp4",
            "type": "Video MP4 · 73.5 MB",
            "headers": {"Referer": "https://cdn3.videy.example/"},
            "title": "Real Videy Clip",
            "blocked_ads": 2,
        },
    )

    result = youtube_download.run_video_download(
        "https://cdn3.videy.example/5a4aa6d5.mp4",
        "Link umum",
        "Terbaik",
        "",
        lambda *_: None,
        threading.Event(),
    )

    assert calls == [
        "https://cdn3.videy.example/5a4aa6d5.mp4",
        "https://cdn2.real.example/be4qbt5x1.mp4",
    ]
    assert result["title"] == "Real Videy Clip"
    assert result["blocked_ads"] == 2
    assert Path(result["path"]).read_bytes() == b"real-video-bytes"


def test_universal_ad_filter_blocks_popups_and_allows_embed_hosts():
    from removebg.infrastructure import universal_video

    assert universal_video.is_ad_url("https://cdn.popads.net/pop.js")
    assert universal_video.is_ad_url("https://syndication.exoclick.com/splash.php")
    assert universal_video.is_ad_url("https://example.org/ads/vast/preroll.mp4")
    assert not universal_video.is_ad_url("https://serverhoss.com/e/7vin23qc9irl")
    assert not universal_video.is_ad_url("https://cdn.streamhost.org/hls/master.m3u8")


def test_universal_packer_unpacks_dean_edwards_without_eval():
    from removebg.infrastructure import universal_video

    packed = (
        "eval(function(p,a,c,k,e,d){e=function(c){return c};if(!''.replace(/^/,String))"
        "{while(c--){d[c]=k[c]||c}k=[function(e){return d[e]}];e=function(){return'\\\\w+'};"
        "c=1};while(c--){if(k[c]){p=p.replace(new RegExp('\\\\b'+e(c)+'\\\\b','g'),k[c])}}return p}"
        "('0.1({2:\"3://4.5/6/7.8\"});',9,9,'player|setup|file|https|cdn|example|hls|master|m3u8'.split('|'),0,{}))"
    )
    unpacked = universal_video.unpack_packer_scripts(packed)
    assert len(unpacked) == 1
    assert 'https://cdn.example/hls/master.m3u8' in unpacked[0]


def test_universal_html_extraction_ranks_master_hls_and_skips_ads_and_private_urls():
    from removebg.infrastructure import universal_video

    html = """
    <html>
      <head><title>Sample Embed Clip</title></head>
      <body>
        <script>
          var ad = "https://popads.net/vast/preroll.mp4";
          var secret = "http://127.0.0.1:7860/internal.mp4";
          var preview = "https://cdn.example.org/thumb_preview.mp4";
          eval(function(p,a,c,k,e,d){return p}('0:\"1://2.3.4/5/6.7\"',8,8,'file|https|cdn|example|org|hls|master|m3u8'.split('|'),0,{}));
        </script>
        <iframe src="https://embed2.example.org/frame/abc"></iframe>
        <iframe src="https://ads.exoclick.com/banner"></iframe>
      </body>
    </html>
    """
    candidates, iframes, title = universal_video.extract_media_from_html(
        html, "https://serverhoss.com/e/7vin23qc9irl"
    )
    assert title == "Sample Embed Clip"
    assert candidates[0]["url"] == "https://cdn.example.org/hls/master.m3u8"
    assert candidates[0]["referer"] == "https://serverhoss.com/e/7vin23qc9irl"
    assert all("popads.net" not in item["url"] for item in candidates)
    assert all("127.0.0.1" not in item["url"] for item in candidates)
    assert iframes == ["https://embed2.example.org/frame/abc"]


def test_universal_referer_sanitization_and_content_length():
    from removebg.infrastructure import universal_video

    assert universal_video.sanitize_referer("https://serverhoss.com/e/7vin23qc9irl") == "https://serverhoss.com/e/7vin23qc9irl"
    assert universal_video.sanitize_referer("http://127.0.0.1:7860/api") is None
    assert universal_video.sanitize_referer("https://localhost/embed") is None
    assert universal_video.sanitize_referer("https://user:pass@example.com/embed") is None
    assert universal_video.sanitize_referer("https://example.com/e\r\nX-Injected: 1") is None
    assert universal_video.parse_content_length("4096") == 4096
    assert universal_video.parse_content_length("not-a-number") == 0
    assert universal_video.parse_content_length("-10") == 0


def test_universal_fallback_uses_static_candidate_and_forwards_referer(tmp_path, monkeypatch):
    calls = []

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options
            calls.append(options)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def extract_info(self, url, download):
            assert download is True
            if url == "https://serverhoss.com/e/7vin23qc9irl":
                raise Exception("Unsupported URL")
            assert url == "https://cdn.example.org/hls/master.m3u8"
            assert self.options["http_headers"]["Referer"] == "https://serverhoss.com/e/7vin23qc9irl"
            assert self.options["http_headers"]["Origin"] == "https://serverhoss.com"
            (tmp_path / "video.mp4").write_bytes(b"mp4data")
            return {"title": "master"}

    monkeypatch.setattr(youtube_video, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(
        youtube_video,
        "discover_static_candidates",
        lambda *_args, **_kwargs: (
            [{
                "url": "https://cdn.example.org/hls/master.m3u8",
                "type": "application/vnd.apple.mpegurl",
                "label": "HLS Master (.m3u8)",
                "score": 113,
                "referer": "https://serverhoss.com/e/7vin23qc9irl",
                "origin": "https://serverhoss.com",
            }],
            "Clean Embed Video",
        ),
    )

    progress = []
    downloaded, title = youtube_video.download_video(
        "https://serverhoss.com/e/7vin23qc9irl",
        "Link umum",
        "Terbaik",
        tmp_path,
        lambda value, message: progress.append((value, message)),
        threading.Event(),
    )

    assert downloaded == tmp_path / "video.mp4"
    assert title == "Clean Embed Video"
    assert len(calls) == 2


def test_batch_download_job_runs_mixed_platforms_and_handles_partial_failures(tmp_path, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from removebg import api

    monkeypatch.setattr(api, "OUTPUTS", tmp_path)
    monkeypatch.setattr(api, "JOB_STORE", tmp_path / "jobs.json")
    monkeypatch.setattr(api, "jobs", {})

    def fake_run_video_download(url, platform, quality, name, progress, cancel, **_kwargs):
        if "broken" in url:
            raise ValueError("Tautan gagal diambil")
        out_dir = tmp_path / f"dl-{platform.lower().replace('/', '-')}"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{platform.lower().replace('/', '-')}.mp4"
        out_file.write_bytes(b"video-bytes-" + platform.encode())
        return {"path": str(out_file), "title": f"Judul {platform}", "size": out_file.stat().st_size}

    monkeypatch.setattr(api, "run_video_download", fake_run_video_download)

    client = TestClient(api.app, base_url="http://127.0.0.1:7860")
    token = client.get("/api/session-token").json()["token"]
    headers = {"X-MyTools-Token": token}

    # Reject invalid batch payload (non-http URL)
    bad_resp = client.post(
        "/api/jobs",
        data={"payload": json.dumps({"kind": "download", "urls": ["file:///etc/passwd"]})},
        headers=headers,
    )
    assert bad_resp.status_code == 400

    # Reject oversized batch (>20 URLs)
    too_many = client.post(
        "/api/jobs",
        data={"payload": json.dumps({"kind": "download", "urls": [f"https://example.org/v/{i}" for i in range(21)]})},
        headers=headers,
    )
    assert too_many.status_code == 400

    # Valid batch with 2 good URLs (YouTube + Link umum) and 1 failing URL -> partial completion
    resp = client.post(
        "/api/jobs",
        data={
            "payload": json.dumps({
                "kind": "download",
                "quality": "Terbaik",
                "urls": [
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "https://embed.example.org/e/clean123",
                    "https://embed.example.org/e/broken999",
                ],
            })
        },
        headers=headers,
    )
    assert resp.status_code == 200
    job_id = resp.json()["id"]

    snapshot = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        snapshot = client.get(f"/api/jobs/{job_id}").json()
        if snapshot["state"] not in {"queued", "running"}:
            break
        time.sleep(0.05)

    assert snapshot["state"] == "partial"
    assert snapshot["result"]["batch"] is True
    assert snapshot["result"]["total"] == 3
    assert snapshot["result"]["succeeded"] == 2
    items = snapshot["result"]["items"]
    assert items[0]["platform"] == "YouTube" and items[0]["status"] == "completed"
    assert items[1]["platform"] == "Link umum" and items[1]["status"] == "completed"
    assert items[2]["status"] == "failed" and "Tautan gagal diambil" in items[2]["error"]
    assert "item_1_result" in snapshot["result"]["files"]
    assert "item_2_result" in snapshot["result"]["files"]


def test_ytdlp_status_and_update_endpoints(monkeypatch):
    from fastapi.testclient import TestClient
    from removebg import api
    from removebg.infrastructure import ytdlp_updater

    monkeypatch.setattr(ytdlp_updater, "get_installed_version", lambda: "2026.01.01")
    monkeypatch.setattr(ytdlp_updater, "_fetch_latest_version_from_pypi", lambda: "2026.12.22")
    ytdlp_updater._state.update(latest_version=None, last_checked_ts=0.0, restart_recommended=False, last_error=None)

    client = TestClient(api.app, base_url="http://127.0.0.1:7860")
    token = client.get("/api/session-token").json()["token"]

    # Local status check
    st = client.get("/api/system/ytdlp?check=1&force=1")
    assert st.status_code == 200
    body = st.json()
    assert body["installed_version"] == "2026.01.01"
    assert body["latest_version"] == "2026.12.22"
    assert body["update_available"] is True

    # Unauthenticated POST update must be rejected
    assert client.post("/api/system/ytdlp/update").status_code == 403

    # Mocked pip upgrade succeeds
    class DummyProc:
        returncode = 0
        stdout = "Successfully installed yt-dlp-2026.12.22"
        stderr = ""

    versions = iter(["2026.01.01", "2026.12.22", "2026.12.22"])
    monkeypatch.setattr(ytdlp_updater, "get_installed_version", lambda: next(versions, "2026.12.22"))
    monkeypatch.setattr(ytdlp_updater.subprocess, "run", lambda *a, **k: DummyProc())

    upd = client.post("/api/system/ytdlp/update", headers={"X-MyTools-Token": token})
    assert upd.status_code == 200
    upd_body = upd.json()
    assert upd_body["upgraded"] is True
    assert upd_body["installed_version"] == "2026.12.22"
    assert upd_body["restart_recommended"] is True
