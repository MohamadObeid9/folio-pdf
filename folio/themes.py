"""Selectable colour themes (pure CSS on top of libadwaita's named colours)."""
from __future__ import annotations

THEMES: dict[str, tuple[str, str, str]] = {}   # key -> (label, colour scheme, css)
ORDER = ["default"]


def _theme(key, label, scheme, bg, fg, view, hdr, hdr2, pop, card, side, a1, a2, a1l, canvas, tool_bg, glow):
    ORDER.append(key)
    THEMES[key] = (label, scheme, f"""
@define-color window_bg_color {bg}; @define-color window_fg_color {fg};
@define-color view_bg_color {view}; @define-color view_fg_color {fg};
@define-color headerbar_bg_color {hdr}; @define-color headerbar_fg_color {fg};
@define-color headerbar_border_color alpha({a1}, 0.4);
@define-color popover_bg_color {pop}; @define-color popover_fg_color {fg};
@define-color card_bg_color {card}; @define-color sidebar_bg_color {side}; @define-color sidebar_fg_color {fg};
@define-color accent_bg_color {a1}; @define-color accent_color {a1l}; @define-color accent_fg_color white;
window.background {{ background-color: {bg}; }}
popover.background, popover.background:backdrop {{ background: none; background-color: transparent; box-shadow: none; }}
popover > contents {{ background-color: {pop}; color: {fg}; }}
headerbar {{ background-image: linear-gradient(90deg, {hdr}, {hdr2}); box-shadow: 0 1px 0 alpha({a1}, .45), 0 6px 22px alpha({a1}, .16); }}
headerbar button {{ border-radius: 11px; transition: all 160ms ease; }}
headerbar button:hover {{ background-color: alpha({a1}, .18); }}
headerbar button:checked {{ background-image: linear-gradient(135deg, {a1}, {a2}); color: white; box-shadow: 0 2px 10px alpha({a1}, .55); }}
headerbar .linked > button {{ border-radius: 0; }}
headerbar .linked > button:first-child {{ border-radius: 11px 0 0 11px; }}
headerbar .linked > button:last-child {{ border-radius: 0 11px 11px 0; }}
tabbar .box {{ background-color: transparent; border: none; padding: 5px 8px 3px 8px; }}
tabbar tab {{ border-radius: 12px; margin: 2px 3px; min-height: 30px; background-color: alpha({a1}, .06); transition: all 160ms ease; }}
tabbar tab:hover {{ background-color: alpha({a1}, .15); }}
tabbar tab:selected {{ background-color: alpha({a1}, .20); box-shadow: inset 0 -3px 0 {a1}; }}
.folio-canvas {{ background-image: {canvas}; }}
.folio-thumb {{ border-radius: 4px; box-shadow: 0 3px 10px alpha(black, .35); }}
.navigation-sidebar row {{ border-radius: 12px; margin: 2px 6px; }}
.navigation-sidebar row:selected {{ background-image: linear-gradient(135deg, alpha({a1}, .30), alpha({a2}, .25)); box-shadow: inset 0 0 0 1.5px alpha({a1}, .7); }}
.linked > togglebutton:checked {{ background-image: linear-gradient(135deg, {a1}, {a2}); color: white; }}
.folio-vtoolbar, .folio-palette {{ background-color: {tool_bg}; border-radius: 20px; padding: 7px; box-shadow: 0 8px 30px {glow}, 0 0 0 1px alpha({a1}, .35); }}
.folio-palette {{ border-radius: 99px; }}
.folio-vtoolbar button {{ border-radius: 13px; min-width: 38px; min-height: 38px; transition: all 160ms ease; }}
.folio-vtoolbar button:hover {{ background-color: alpha({a1}, .20); }}
.folio-vtoolbar button:checked {{ background-image: linear-gradient(135deg, {a1}, {a2}); color: white; box-shadow: 0 3px 12px alpha({a1}, .6); }}
.folio-vtoolbar .color-dot {{ border: 2px solid white; box-shadow: 0 0 0 2px {a1}, 0 2px 8px alpha(black,.3); }}
.folio-editor {{ background-color: {tool_bg}; border-radius: 18px; box-shadow: 0 10px 34px {glow}, 0 0 0 1px alpha({a1}, .4); }}
button.suggested-action {{ background-image: linear-gradient(135deg, {a1}, {a2}); color: white; }}
scrollbar slider {{ background-color: alpha({a1}, .55); }}
""")


_theme("aurora", "Aurora (dark violet)", "dark", "#12101f", "#f1eeff", "#171428", "#1b1736", "#241a47", "#221d3f",
       "#241f3f", "#19152e", "#8b5cf6", "#ec4899", "#b69cff",
       "radial-gradient(circle at 20% 10%, #2b2160 0%, #151229 55%, #0e0c1b 100%)",
       "alpha(#241f45, .93)", "alpha(#8b5cf6, .38)")
_theme("citrus", "Citrus (warm light)", "light", "#fff7ee", "#33261b", "#ffffff", "#ffffff", "#fff1e0", "#ffffff",
       "#ffffff", "#fff3e6", "#ff6b35", "#f5a623", "#e0551f",
       "linear-gradient(135deg, #ffe3c8 0%, #ffd6d0 50%, #ffeacb 100%)",
       "alpha(#ffffff, .96)", "alpha(#ff6b35, .30)")
_theme("ocean", "Ocean (cool light)", "light", "#eef6ff", "#14263d", "#ffffff", "#ffffff", "#e6f2ff", "#ffffff",
       "#ffffff", "#e8f3ff", "#0ea5e9", "#6366f1", "#0b7fb8",
       "linear-gradient(160deg, #cfe6ff 0%, #d8e9ff 45%, #e3dcff 100%)",
       "alpha(#ffffff, .95)", "alpha(#0ea5e9, .30)")
_theme("mint", "Mint (dark teal)", "dark", "#0c1c1a", "#e7fbf6", "#10241f", "#0f2623", "#14332d", "#133029",
       "#163630", "#0e211e", "#14b8a6", "#a3e635", "#5eead4",
       "radial-gradient(circle at 80% 0%, #124a42 0%, #0d2622 50%, #091816 100%)",
       "alpha(#12302b, .94)", "alpha(#14b8a6, .38)")

LABELS = {"default": "Folio Default (follow system)", **{k: v[0] for k, v in THEMES.items()}}
