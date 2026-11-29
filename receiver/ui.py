"""
ui.py - look of the receiver window: colors, fonts, icons and drawing helpers.

Design "Keys": every button is a small 3D keyboard key (it moves down when you
press it, glows in the brand colors when it is ON). Shortcuts are shown as
keycaps too. Colors match the Den-Dev Live phone apps (navy background,
blue->purple USB, teal Wi-Fi, red->orange LIVE).

Everything is drawn with pygame; icons come from the Windows font
"Segoe MDL2 Assets". Gradients, glows and keys are cached surfaces, so drawing
them 60 times a second costs almost nothing (low latency first).
Sizes follow the Windows display scale (100-200 %).
"""

import math
import os

import pygame

# ---- colors (same family as the phone apps) ----------------------------------
BG = (9, 10, 20)
BG_TOP = (14, 16, 32)          # window background gradient
BG_BOTTOM = (4, 4, 10)
PANEL = (20, 22, 38)
PANEL_2 = (32, 35, 56)
LINE = (48, 52, 78)
TEXT = (236, 238, 248)
DIM = (152, 158, 184)
FAINT = (96, 102, 130)
HOVER = (52, 56, 84)
PRESSED = (64, 68, 98)
ON = (51, 122, 255)
ACCENT = (82, 150, 255)
RED = (255, 72, 92)
GREEN = (46, 214, 120)
AMBER = (255, 186, 52)
ORANGE = (255, 128, 52)

# brand gradients (left -> right)
G_USB = ((51, 122, 255), (115, 77, 255))
G_WIFI = ((0, 199, 179), (26, 140, 242))
G_LIVE = ((255, 56, 92), (255, 122, 51))
G_GOOD = ((30, 200, 110), (0, 170, 150))
G_WARN = ((255, 176, 40), (255, 120, 50))
G_AUTO = ((92, 108, 255), (0, 170, 200))
G_KEY = ((58, 62, 92), (40, 43, 66))       # a normal key face (top -> bottom)
G_KEY_HOVER = ((74, 79, 116), (52, 56, 86))

HEAT_COLORS = {"nominal": GREEN, "fair": AMBER, "serious": ORANGE, "critical": RED}

ICON_FONT = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "segmdl2.ttf")

# Segoe MDL2 Assets glyphs
ICONS = {
    "stream": "\ue7f4", "full": "\ue740", "unfull": "\ue73f", "shot": "\ue722",
    "rec": "\ue7c8", "stop": "\ue71a", "flip": "\ue7ad", "pin": "\ue718", "unpin": "\ue77a",
    "vol": "\ue767", "mute": "\ue74f", "stats": "\ue9d9", "folder": "\ued25", "help": "\ue897",
    "menu": "\ue713", "info": "\ue946", "mic": "\ue720", "micoff": "\uf781",
    "back": "\ue72b", "home": "\ue80f", "apps": "\ue7c4", "wifi": "\ue701", "usb": "\ue88e", "linkauto": "\ue895",
    "phone": "\ue8ea", "laptop": "\ue7f8", "check": "\ue73e", "search": "\ue721", "keyboard": "\ue765",
    "sound": "\ue995", "link": "\ue71b", "warn": "\ue7ba", "sparkle": "\ue945",
}


def mix(a, b, t):
    """Color between a and b (t = 0..1)."""
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def darker(c, f=0.55):
    return tuple(int(v * f) for v in c[:3])


def lighter(c, f=0.25):
    return tuple(int(v + (255 - v) * f) for v in c[:3])


class Painter:
    def __init__(self, scale=1.0):
        self.scale = scale
        px = self.px
        self.f_ui = pygame.font.SysFont("segoeui", px(14))
        self.f_ui_b = pygame.font.SysFont("segoeuisemibold,segoeui", px(14), bold=False)
        self.f_small = pygame.font.SysFont("segoeui", px(12))
        self.f_small_b = pygame.font.SysFont("segoeuisemibold,segoeui", px(12))
        self.f_hd = pygame.font.SysFont("segoeui", px(12), bold=True)
        self.f_key = pygame.font.SysFont("segoeuisemibold,segoeui", px(11))
        self.f_tiny = pygame.font.SysFont("segoeuisemibold,segoeui", px(9))
        self.f_h1 = pygame.font.SysFont("segoeuiblack,segoeui", px(26), bold=False)
        self.f_hero = pygame.font.SysFont("segoeuiblack,segoeui", px(34), bold=False)
        self.f_h2 = pygame.font.SysFont("segoeui", px(16))
        self.f_h2_b = pygame.font.SysFont("segoeuisemibold,segoeui", px(16))
        self.f_mono = pygame.font.SysFont("consolas", px(13))
        try:
            self.f_icon = pygame.font.Font(ICON_FONT, px(16))
            self.f_icon_big = pygame.font.Font(ICON_FONT, px(40))
            self.f_icon_small = pygame.font.Font(ICON_FONT, px(12))
        except Exception:
            self.f_icon = self.f_icon_big = self.f_icon_small = None
        self._cache = {}
        self._surf = {}

    def px(self, v):
        return max(1, int(round(v * self.scale)))

    # ------------------------------------------------------------- text + icons
    def text(self, font, s, color=TEXT):
        """Rendered text surface (cached: drawing the same label 60x/s is free)."""
        key = (id(font), s, color)
        surf = self._cache.get(key)
        if surf is None:
            if len(self._cache) > 800:
                self._cache.clear()
            surf = font.render(s, True, color)
            self._cache[key] = surf
        return surf

    def icon(self, name, color=TEXT, size="normal"):
        font = {"normal": self.f_icon, "big": self.f_icon_big, "small": self.f_icon_small}[size]
        if font is None:
            return self.text(self.f_small, name[:3].upper(), color)
        return self.text(font, ICONS.get(name, "?"), color)

    def gradient_text(self, font, s, colors):
        """Text filled with a left->right gradient (titles)."""
        key = ("gt", id(font), s, colors)
        surf = self._surf.get(key)
        if surf is None:
            base = font.render(s, True, (255, 255, 255)).convert_alpha()
            g = self.gradient(base.get_size(), colors, horizontal=True).copy()
            g.blit(base, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
            surf = self._keep(key, g)
        return surf

    def wrap(self, font, text, width):
        """Split text into lines that fit the width."""
        lines, cur = [], ""
        for w in text.split(" "):
            t = f"{cur} {w}" if cur else w
            if font.size(t)[0] <= width or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines

    def blit_center(self, screen, surf, rect):
        screen.blit(surf, (rect.centerx - surf.get_width() // 2, rect.centery - surf.get_height() // 2))

    # ------------------------------------------------------------- cached shapes
    def _keep(self, key, surf):
        if len(self._surf) > 400:
            self._surf.clear()
        self._surf[key] = surf
        return surf

    def gradient(self, size, colors, horizontal=False, radius=0, alpha=255):
        """A gradient surface (optionally with rounded corners). Cached."""
        w, h = max(1, int(size[0])), max(1, int(size[1]))
        key = ("g", w, h, colors, horizontal, radius, alpha)
        surf = self._surf.get(key)
        if surf is not None:
            return surf
        n = w if horizontal else h
        line = pygame.Surface((n, 1) if horizontal else (1, n))
        c1, c2 = colors
        for i in range(n):
            c = mix(c1, c2, i / max(1, n - 1))
            line.set_at((i, 0) if horizontal else (0, i), c)
        surf = pygame.transform.scale(line, (w, h)).convert_alpha()
        if radius:
            mask = pygame.Surface((w, h), pygame.SRCALPHA)
            pygame.draw.rect(mask, (255, 255, 255, alpha), mask.get_rect(), border_radius=radius)
            surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        elif alpha < 255:
            surf.set_alpha(alpha)
        return self._keep(key, surf)

    def grad_rect(self, screen, rect, colors, radius=0, horizontal=True, alpha=255):
        screen.blit(self.gradient(rect.size, colors, horizontal, self.px(radius) if radius else 0, alpha), rect.topleft)

    def glow(self, color, radius, alpha=120):
        """Soft round glow (blurred circle). Cached."""
        r = max(2, int(radius))
        key = ("glow", color, r, alpha)
        surf = self._surf.get(key)
        if surf is not None:
            return surf
        size = r * 4
        s = pygame.Surface((size, size), pygame.SRCALPHA)
        # stacked circles = a cheap, smooth radial fade
        steps = 24
        for i in range(steps, 0, -1):
            t = i / steps
            a = int(alpha * (1 - t) ** 2)
            pygame.draw.circle(s, (*color[:3], a), (size // 2, size // 2), int(r * 2 * t))
        return self._keep(key, s)

    def blit_glow(self, screen, center, color, radius, alpha=120):
        g = self.glow(color, radius, alpha)
        screen.blit(g, (center[0] - g.get_width() // 2, center[1] - g.get_height() // 2))

    def background(self, screen, rect):
        """Window background: navy gradient + two soft brand glows (like the phone app)."""
        key = ("bg", rect.size)
        surf = self._surf.get(key)
        if surf is None:
            surf = self.gradient(rect.size, (BG_TOP, BG_BOTTOM)).copy()
            w, h = rect.size
            for (cx, cy, col, rr) in ((0.18, 0.12, G_USB[0], 0.32), (0.86, 0.92, G_USB[1], 0.30),
                                      (0.92, 0.10, G_WIFI[0], 0.16)):
                g = self.glow(col, max(w, h) * rr / 2, 46)
                surf.blit(g, (int(w * cx) - g.get_width() // 2, int(h * cy) - g.get_height() // 2))
            surf = self._keep(key, surf.convert())
        screen.blit(surf, rect.topleft)

    # ------------------------------------------------------------- panels
    def panel(self, screen, rect, color=PANEL, radius=10, border=LINE):
        pygame.draw.rect(screen, color, rect, border_radius=self.px(radius))
        if border:
            pygame.draw.rect(screen, border, rect, width=1, border_radius=self.px(radius))

    def card(self, screen, rect, accent=G_USB, radius=16):
        """Glass card: shadow, dark gradient body, thin brand line on top."""
        r = self.px(radius)
        sh = self.gradient((rect.w + self.px(8), rect.h + self.px(8)), ((0, 0, 0), (0, 0, 0)),
                           radius=r + self.px(4), alpha=90)
        screen.blit(sh, (rect.x - self.px(4), rect.y + self.px(2)))
        screen.blit(self.gradient(rect.size, ((26, 28, 50), (15, 16, 30)), radius=r), rect.topleft)
        pygame.draw.rect(screen, (58, 62, 96), rect, width=1, border_radius=r)
        if accent:
            line = pygame.Rect(rect.x + r, rect.y, rect.w - 2 * r, self.px(2))
            self.grad_rect(screen, line, accent)

    def pill(self, screen, x, cy, label, color, font=None, pulse=0.0):
        """Rounded label with a colored (optionally pulsing) dot; returns its width."""
        font = font or self.f_small_b
        t = self.text(font, label, TEXT)
        pad, dot = self.px(11), self.px(4)
        w = pad + dot * 2 + self.px(8) + t.get_width() + pad
        h = self.px(26)
        r = pygame.Rect(x, cy - h // 2, w, h)
        pygame.draw.rect(screen, (24, 26, 44), r, border_radius=h // 2)
        pygame.draw.rect(screen, mix(LINE, color, 0.35), r, width=1, border_radius=h // 2)
        c = (x + pad + dot, cy)
        if pulse:                                   # steps keep the glow cache small
            q = round(pulse * 4) / 4
            self.blit_glow(screen, c, color, self.px(4 + 4 * q), int(90 + 100 * q))
        pygame.draw.circle(screen, color, c, dot)
        screen.blit(t, (x + pad + dot * 2 + self.px(8), cy - t.get_height() // 2))
        return w

    def badge(self, screen, x, cy, label, colors, font=None):
        """Solid gradient pill (e.g. LIVE). Returns its width."""
        font = font or self.f_key
        t = self.text(font, label, (255, 255, 255))
        h = self.px(20)
        w = t.get_width() + self.px(16)
        self.grad_rect(screen, pygame.Rect(x, cy - h // 2, w, h), colors, radius=10)
        screen.blit(t, (x + self.px(8), cy - t.get_height() // 2))
        return w

    # ------------------------------------------------------------- keys
    def key(self, screen, rect, state="normal", colors=None, glow=False):
        """A 3D keyboard key. state: normal / hover / pressed / on.
        Returns the rect of the key's top face (put the icon there)."""
        px = self.px
        d = px(3)                                   # how tall the key is
        rad = px(8)
        on = state == "on" or colors is not None and state != "normal"
        face_cols = colors if colors else (G_KEY_HOVER if state == "hover" else G_KEY)
        if colors and state == "hover":
            face_cols = (lighter(colors[0], 0.15), lighter(colors[1], 0.15))
        depth = darker(face_cols[1], 0.45)
        pressed = state == "pressed"
        if glow and colors:
            self.blit_glow(screen, rect.center, colors[0], rect.w * 0.55, 70)
        # shadow + side of the key
        if not pressed:
            pygame.draw.rect(screen, (0, 0, 0), rect.move(0, px(1)), border_radius=rad)
        side = pygame.Rect(rect.x, rect.y + d, rect.w, rect.h - d)
        pygame.draw.rect(screen, depth, side, border_radius=rad)
        top = pygame.Rect(rect.x, rect.y + (d if pressed else 0), rect.w, rect.h - d)
        screen.blit(self.gradient(top.size, face_cols, radius=rad), top.topleft)
        # shine on the upper edge + thin rim
        hl = lighter(face_cols[0], 0.30 if on else 0.18)
        pygame.draw.line(screen, hl, (top.x + rad, top.y + 1), (top.right - rad - 1, top.y + 1))
        pygame.draw.rect(screen, darker(face_cols[1], 0.7), top, width=1, border_radius=rad)
        return top

    def keycap(self, screen, x, cy, label, colors=None, font=None):
        """Small keycap with a shortcut label (e.g. F2). Returns its width."""
        font = font or self.f_key
        t = self.text(font, label, (255, 255, 255) if colors else TEXT)
        h = self.px(22)
        w = max(h, t.get_width() + self.px(14))
        r = pygame.Rect(x, cy - h // 2, w, h)
        top = self.key(screen, r, "on" if colors else "normal", colors)
        screen.blit(t, (top.centerx - t.get_width() // 2, top.centery - t.get_height() // 2))
        return w

    def keycaps(self, screen, x, cy, keys, colors=None, sep=None):
        """Several keycaps in a row ("F11", "double-click"). Returns the total width."""
        x0 = x
        for i, k in enumerate(keys):
            if i:
                s = self.text(self.f_small, sep or "/", FAINT)
                x += self.px(5)
                screen.blit(s, (x, cy - s.get_height() // 2))
                x += s.get_width() + self.px(5)
            x += self.keycap(screen, x, cy, k, colors)
        return x - x0

    def keycaps_width(self, keys, sep=None):
        w = 0
        for i, k in enumerate(keys):
            if i:
                w += self.px(10) + self.f_small.size(sep or "/")[0]
            w += max(self.px(22), self.f_key.size(k)[0] + self.px(14))
        return w

    # ------------------------------------------------------------- small parts
    def check_circle(self, screen, center, done, active, number=None, colors=G_USB):
        """Step marker: green check (done), brand gradient (current), grey ring (later)."""
        r = self.px(14)
        if done:
            self.blit_glow(screen, center, GREEN, r, 60)
            pygame.draw.circle(screen, GREEN, center, r)
            x, y = center
            pts = [(x - self.px(6), y), (x - self.px(1), y + self.px(5)), (x + self.px(7), y - self.px(5))]
            pygame.draw.lines(screen, (8, 30, 18), False, pts, self.px(3))
        elif active:
            self.blit_glow(screen, center, colors[0], r * 1.3, 90)
            g = self.gradient((r * 2, r * 2), colors, horizontal=True, radius=r)
            screen.blit(g, (center[0] - r, center[1] - r))
            if number is not None:
                self.blit_center(screen, self.text(self.f_ui_b, str(number), (255, 255, 255)),
                                 pygame.Rect(center[0] - r, center[1] - r, 2 * r, 2 * r))
        else:
            pygame.draw.circle(screen, (30, 32, 52), center, r)
            pygame.draw.circle(screen, FAINT, center, r, self.px(2))
            if number is not None:
                self.blit_center(screen, self.text(self.f_ui_b, str(number), DIM),
                                 pygame.Rect(center[0] - r, center[1] - r, 2 * r, 2 * r))

    def meter_bar(self, screen, rect, frac, colors=G_GOOD):
        """Rounded level bar with a gradient fill."""
        rad = rect.h // 2
        pygame.draw.rect(screen, (30, 33, 54), rect, border_radius=rad)
        w = int(rect.w * max(0.0, min(1.0, frac)))
        if w > rect.h:
            screen.blit(self.gradient((w, rect.h), colors, horizontal=True, radius=rad), rect.topleft)


def pulse(period=1.6):
    """0..1..0 wave for little animations (live dot, waiting rings)."""
    import time
    return 0.5 - 0.5 * math.cos(2 * math.pi * (time.monotonic() % period) / period)


def make_window_icon():
    """App icon (icon.png, same logo as the iPhone app); drawn fallback."""
    try:
        return pygame.image.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png"))
    except Exception:   # noqa: BLE001
        pass
    s = pygame.Surface((32, 32), pygame.SRCALPHA)
    pygame.draw.rect(s, ACCENT, (0, 0, 32, 32), border_radius=7)
    pygame.draw.rect(s, (255, 255, 255), (10, 4, 12, 24), width=2, border_radius=3)
    pygame.draw.line(s, (255, 255, 255), (14, 7), (17, 7), 2)
    return s
