"""Build the Solik Silver custom emoji using Edge and FFmpeg."""

from pathlib import Path
import math, base64, subprocess
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parent / "silver"
ROOT.mkdir(exist_ok=True)
logo = '<path fill="#142b57" d="M3 33.3L30.57 59.33H40.98L51.25 40.67H37.99L30.19 33.3L37.99 25.93H81.44V7.26H30.57Z"/><path fill="#375d97" d="M62.01 59.33L69.81 66.7L62.01 74.07H18.56V92.74H69.43L97 66.7L69.43 40.67H56.86L46.59 59.33Z"/>'
paths = {
    "handle":"M68 49A18 18 0 1 1 32 49A18 18 0 1 1 68 49 M68 32V59C68 78 90 67 90 48A40 40 0 1 0 69 84",
    "support":"M12 55V48A38 38 0 0 1 88 48V66Q88 88 55 88H47 M12 50H28V72H16Q12 72 12 67Z M88 50H72V72H84Q88 72 88 67Z",
    "sponsor":"M12 38H32L80 15V79L32 57H12Z M32 38V57L40 85H26L19 58 M90 39V54",
    "ticket":"M12 25H88V40Q70 50 88 60V75H12V60Q30 50 12 40Z M57 28V34 M57 47V53 M57 66V72",
    "search":"M72 42A30 30 0 1 1 12 42A30 30 0 1 1 72 42 M64 64L89 89",
    "person":"M68 29A18 18 0 1 1 32 29A18 18 0 1 1 68 29 M16 86Q17 58 50 58Q83 58 84 86Z",
    "home":"M10 45L50 12 90 45 M20 38V85H40V61H60V85H80V38",
    "reply":"M39 21L11 48 39 74V57Q73 55 89 82Q88 35 39 36Z",
    "shield":"M50 10L84 23V45Q84 73 50 90Q16 73 16 45V23Z M34 47L46 59 67 37",
    "settings":"M14 28H31 M51 28H86 M14 72H51 M71 72H86 M51 28A10 10 0 1 1 31 28A10 10 0 1 1 51 28 M71 72A10 10 0 1 1 51 72A10 10 0 1 1 71 72",
    "coin": "",
    "nft": "M50 8 87 29V71L50 92 13 71V29Z M13 29 50 51 87 29 M50 51V92 M31 19 68 40",
    "gift": "M12 38H88V53H12Z M20 53V86H80V53 M50 38V86 M50 36C7 37 22 -11 50 36C78 -11 93 37 50 36",
    "bell": "M14 72Q24 62 24 42A26 26 0 0 1 76 42Q76 62 86 72Z M43 84Q50 91 57 84 M50 14V9",
    "premium": "M13 72 8 27 33 46 50 15 67 46 92 27 87 72Z M23 85H77",
    "clock": "M50 12A38 38 0 1 0 50.01 12 M50 30V51L65 61",
    "wallet": "M15 30 68 11 76 30 M17 30H83V82H17Q11 82 11 76V36Q11 30 17 30 M86 47H67A9 9 0 0 0 67 65H86Z",
    "friends": "M36 15A15 15 0 1 0 36.1 15 M9 80C9 44 63 44 63 80 M65 20Q85 31 65 43 M73 55Q90 60 90 76",
    "star": "M50 10 63 36 92 40 71 60 76 89 50 75 24 89 29 60 8 40 37 36Z",
    "check": "M50 12A38 38 0 1 0 50.01 12 M32 50 45 63 70 37",
}


def frame(k, t):
    a = t * math.tau
    if k == "coin":
        w = max(0.035, abs(math.cos(a)))
        edge = 10 * abs(math.sin(a))
        body = f'<rect x="{50 - 44 * w - edge / 2}" y="5" width="{88 * w + edge}" height="90" rx="{44 * w}" fill="#587db8"/><g transform="translate({50 + edge / 2} 50) scale({w} 1) translate(-50 -50)"><circle cx="50" cy="50" r="44" stroke="white" stroke-width="3" fill="url(#g)"/><circle cx="50" cy="50" r="38" stroke="#7193c2" stroke-width="2" fill="none"/><g transform="translate(16 16) scale(.68)">{logo}</g></g>'
    else:
        body = f'<g transform="translate(0 {3 * math.sin(a)}) rotate({(10 if k == "bell" else 4) * math.sin(a)} 50 50)" stroke-linejoin="round" stroke-linecap="round" fill="none"><path d="{paths[k]}" stroke="#385684" stroke-width="12"/><path d="{paths[k]}" stroke="url(#g)" stroke-width="9"/></g>'
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><defs><linearGradient id="g" x2="0.35" y2="1"><stop stop-color="#d2e6ff"/><stop offset=".48" stop-color="white"/><stop offset="1" stop-color="#8cbafa"/></linearGradient></defs>{body}</svg>'


FPS = 24
FRAMES = 36

with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge")
    p = b.new_page()
    for k in paths:
        frames = p.evaluate(
            """async list=>Promise.all(list.map(async svg=>{const i=new Image();i.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);await i.decode();const c=document.createElement('canvas');c.width=c.height=100;c.getContext('2d').drawImage(i,0,0);return c.toDataURL().split(',')[1]}))""",
            [frame(k, i / FRAMES) for i in range(FRAMES)],
        )
        data = b"".join(map(base64.b64decode, frames))
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "image2pipe",
                "-framerate",
                str(FPS),
                "-i",
                "-",
                "-c:v",
                "libvpx-vp9",
                "-pix_fmt",
                "yuva420p",
                "-auto-alt-ref",
                "0",
                "-crf",
                "48" if list(paths).index(k)<10 else "38",
                "-b:v",
                "0",
                "-an",
                str(ROOT / (k + ".webm")),
            ],
            input=data,
            check=True,
        )
        size = (ROOT / (k + ".webm")).stat().st_size
        if size > 30_000:
            raise ValueError(f"{k}.webm exceeds the Solik upload budget ({size} bytes)")
        (ROOT / (k + ".png")).write_bytes(base64.b64decode(frames[0]))
    p.set_viewport_size({"width": 670, "height": 540})
    p.set_content(
        '<body style="background:#12223c;padding:22px;display:grid;grid-template-columns:repeat(5,1fr);align-items:center">'
        + "".join(frame(k, 0) for k in paths)
    )
    p.screenshot(path="orbit-sheet.png")
    b.close()
