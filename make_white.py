from playwright.sync_api import sync_playwright
from rlottie_python import LottieAnimation

paths = {
    "gift": "M3 10h18v-5H3z M5 10v11h14V10 M12 5v16 M12 5Q5 -2 6 5 M12 5Q19 -2 18 5",
    "calendar": "M3 6Q3 4 5 4H19Q21 4 21 6V19Q21 21 19 21H5Q3 21 3 19Z M3 9h18M8 2v4M16 2v4M8 13h1M13 13h3M8 17h5",
    "trophy": "M6 3h12v6a6 6 0 0 1-12 0Z M6 5H2Q2 12 7 12 M18 5h4Q22 12 17 12 M12 15v6M7 21h10",
    "bell": "M4 17Q6 14 6 9a6 6 0 0 1 12 0Q18 14 20 17Z M10 21q2 1 4 0 M12 2v1",
    "bell_off": "M3 3l18 18M6 9Q6 14 4 17h13M9 4Q18 1 18 10l1 3M10 21q2 1 4 0",
    "grid": "M3 3h6v6H3z M15 3h6v6h-6z M3 15h6v6H3z M15 15h6v6h-6z",
    "users": "M13 8a4 4 0 1 1-8 0a4 4 0 1 1 8 0 M2 20q0-5 7-5t7 5 M17 5q6 3 0 6M18 15q4 1 4 5",
    "dashboard": "M3 4h8v16H3z M16 4h5v6h-5zM16 15h5v5h-5z",
    "clipboard": "M6 5H4v16h16V5h-2M9 3h6v4H9zM8 12h8M8 16h5",
    "shield": "M12 2l8 3q1 12-8 17Q3 17 4 5Z M8 11l3 3 5-5",
    "history": "M3 10a9 9 0 1 1 1 7M3 5v5h5M12 7v6l4 2",
    "calendar_check": "M3 5h18v16H3zM8 2v5M16 2v5M8 14l3 3 5-6",
    "heart": "M12 21C-7 9 6-2 12 7C18-2 31 9 12 21Z",
    "arrow_left": "M21 12H3M11 4l-8 8 8 8",
    "palette": "M12 3a9 9 0 1 0 0 18q3 0 2-3q-2-4 3-4Q26 14 19 6Q16 3 12 3ZM7 11h.5M11 7h.5M16 9h.5",
    "headphones": "M3 15v-3a9 9 0 0 1 18 0v3M3 13h4v7H3zM17 13h4v7h-4z",
    "cart": "M2 3h3l3 12h11l3-9H6M9 20h1M18 20h1",
    "user_plus": "M13 8a4 4 0 1 1-8 0a4 4 0 1 1 8 0M2 20q0-5 7-5t7 5M19 7v6M16 10h6",
    "cross": "M5 5l14 14M19 5L5 19",
    "send": "M2 10l20-8-8 20-4-8ZM10 14l11-11",
    "chat": "M3 5h18v13H10l-6 4v-4H3Z M8 10h8M8 14h4",
}
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    t = b.new_page(viewport={"width": 100, "height": 100})
    for name, d in paths.items():
        t.set_content(
            f'<body style="margin:0"><svg width="100" height="100" viewBox="-1 -1 26 26"><path d="{d}" stroke="white" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        )
        t.screenshot(path=f"icons/{name}.png", omit_background=True)
    b.close()
LottieAnimation.from_tgs("star.tgs").save_frame(
    "icons/star.png", frame_num=0, width=100, height=100
)
