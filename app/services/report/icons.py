"""Inline SVG icon set (stroke icons, 24×24, Lucide-style) + visual identity per body system / section.

Inline so the PDF renders offline and the CSP stays strict. Icons are decorative (aria-hidden);
every use sits next to a text label.
"""

from markupsafe import Markup

_P: dict[str, str] = {
    "heart": '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>',
    "droplet": '<path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5C6 11.1 5 13 5 15a7 7 0 0 0 7 7z"/>',
    "activity": '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2m-7.07-14.07 1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    "moon": '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    "leaf": '<path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z"/><path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/>',
    "utensils": '<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2M7 2v20M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>',
    "flask": '<path d="M10 2v7.5L4.7 20.5a1 1 0 0 0 .9 1.5h12.8a1 1 0 0 0 .9-1.5L14 9.5V2M8.5 2h7M7 16h10"/>',
    "clipboard": '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>',
    "book": '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2zM22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>',
    "gauge": '<path d="m12 14 4-4M3.34 19a10 10 0 1 1 17.32 0"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.7 9a1 1 0 0 1-.6 0C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.2-2.7a1.2 1.2 0 0 1 1.6 0C14.5 3.8 17 5 19 5a1 1 0 0 1 1 1z"/>',
    "zap": '<path d="M4 14a1 1 0 0 1-.8-1.6l9.9-10.2a.5.5 0 0 1 .9.5l-1.9 6A1 1 0 0 0 13 10h7a1 1 0 0 1 .8 1.6l-9.9 10.2a.5.5 0 0 1-.9-.5l1.9-6A1 1 0 0 0 11 14z"/>',
    "flame": '<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.4-.5-2-1-3-1.1-2.1-.2-4.1 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.2.4-2.3 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>',
    "bone": '<path d="M17 10c.7-.7 1.7 0 2.5 0a2.5 2.5 0 1 0 0-5 .5.5 0 0 1-.5-.5 2.5 2.5 0 1 0-5 0c0 .8.7 1.8 0 2.5l-7 7c-.7.7-1.7 0-2.5 0a2.5 2.5 0 0 0 0 5c.3 0 .5.2.5.5a2.5 2.5 0 1 0 5 0c0-.8-.7-1.8 0-2.5Z"/>',
    "thyroid": '<path d="M12 7c-1-2-4-3-6-2s-2 5 0 7c1.5 1.5 4 1 6-1 2 2 4.5 2.5 6 1 2-2 2-6 0-7s-5 0-6 2ZM12 7v12"/>',
    "kidney": '<path d="M15 3c3 0 5 3 5 7s-2 11-6 11-4-4-4-6c0-1 1-2 1-3s-3-1-3-4 4-5 7-5Z"/>',
    "liver": '<path d="M3 9c0-3 3-5 8-5s10 1 10 4-3 6-7 8-6 4-8 4-3-4-3-11Z"/>',
    "wind": '<path d="M12.8 19.6A2 2 0 1 0 14 16H2M17.5 8a2.5 2.5 0 1 1 2 4H2M9.8 4.4A2 2 0 1 1 11 8H2"/>',
    "tube": '<path d="M14.5 2v17.5a2.5 2.5 0 0 1-5 0V2M8.5 2h7M14.5 16h-5"/>',
    "calendar": '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    "stethoscope": '<path d="M11 2v2M5 2v2M5 3H4a2 2 0 0 0-2 2v4a6 6 0 0 0 12 0V5a2 2 0 0 0-2-2h-1M8 15a6 6 0 0 0 12 0v-3"/><circle cx="20" cy="10" r="2"/>',
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    "check": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "alert": '<path d="m21.7 18-8-14a2 2 0 0 0-3.5 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3ZM12 9v4M12 17h.01"/>',
    "layers": '<path d="m12.8 2.2 8.6 3.9a1 1 0 0 1 0 1.8l-8.6 3.9a2 2 0 0 1-1.6 0L2.6 7.9a1 1 0 0 1 0-1.8l8.6-3.9a2 2 0 0 1 1.6 0ZM22 17.6l-9.2 4.2a2 2 0 0 1-1.6 0L2 17.6M22 12.6l-9.2 4.2a2 2 0 0 1-1.6 0L2 12.6"/>',
    "list": '<path d="M3 6h.01M3 12h.01M3 18h.01M8 6h13M8 12h13M8 18h13"/>',
    "trend": '<path d="M22 7 13.5 15.5l-5-5L2 17M16 7h6v6"/>',
    "target": '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
    "body": '<circle cx="12" cy="4" r="2"/><path d="M10 22v-7l-2-2V9a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v4l-2 2v7"/>',
    "sparkles": '<path d="M9.9 15.5A2 2 0 0 0 8.5 14l-6.1-1.6a.5.5 0 0 1 0-1L8.5 9.9A2 2 0 0 0 9.9 8.5l1.6-6.1a.5.5 0 0 1 1 0l1.6 6.1a2 2 0 0 0 1.4 1.4l6.1 1.6a.5.5 0 0 1 0 1l-6.1 1.6a2 2 0 0 0-1.4 1.4l-1.6 6.1a.5.5 0 0 1-1 0z"/>',
    "apple": '<path d="M12 20.9c1.5 0 2.8 1.1 5 .1 2.5-1.2 4-6 4-9.5 0-3.5-2.5-5-4.5-5-1.5 0-3 1-4.5 1S9 6.5 7.5 6.5c-2 0-4.5 1.5-4.5 5 0 3.5 1.5 8.3 4 9.5 2.2 1 3.5-.1 5-.1ZM12 7c0-2 1-4 3-5"/>',
}


def icon(name: str, cls: str = "h-5 w-5") -> Markup:
    body = _P.get(name, _P["info"])
    return Markup(  # noqa: S704 — static, trusted markup
        f'<svg viewBox="0 0 24 24" class="{cls}" fill="none" stroke="currentColor" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{body}</svg>'
    )


# Body-system identity: (icon, gradient-from, gradient-to). Gradients are decorative only.
GROUP_STYLE: dict[str, tuple[str, str, str]] = {
    "lipid": ("heart", "#F43F5E", "#FB923C"),
    "cardiac_risk": ("activity", "#E11D48", "#F472B6"),
    "thyroid": ("thyroid", "#7C3AED", "#A78BFA"),
    "diabetes": ("flame", "#F59E0B", "#F97316"),
    "liver": ("liver", "#B45309", "#F59E0B"),
    "kidney": ("kidney", "#0EA5E9", "#22D3EE"),
    "electrolytes": ("zap", "#0891B2", "#2DD4BF"),
    "cbc": ("droplet", "#DC2626", "#F87171"),
    "iron": ("shield", "#475569", "#94A3B8"),
    "vitamins": ("sun", "#EAB308", "#F97316"),
    "inflammation": ("flame", "#EA580C", "#FB7185"),
    "urine": ("tube", "#0D9488", "#5EEAD4"),
    "other": ("flask", "#1456A8", "#06B6D4"),
    "general": ("sparkles", "#1456A8", "#06B6D4"),
}

SECTION_STYLE: dict[str, tuple[str, str, str]] = {
    "how_to_read": ("book", "#1456A8", "#06B6D4"),
    "contents": ("list", "#334155", "#64748B"),
    "overview": ("layers", "#1456A8", "#7C3AED"),
    "body_map": ("body", "#0EA5E9", "#7C3AED"),
    "oor_summary": ("alert", "#E5484D", "#F59E0B"),
    "oor_details": ("target", "#E11D48", "#7C3AED"),
    "detailed_results": ("flask", "#0F766E", "#06B6D4"),
    "weight": ("gauge", "#0891B2", "#22C55E"),
    "diet": ("utensils", "#16A34A", "#84CC16"),
    "nutrients": ("leaf", "#0D9488", "#84CC16"),
    "eat_avoid": ("apple", "#DC2626", "#F59E0B"),
    "lifestyle": ("activity", "#7C3AED", "#EC4899"),
    "prescription": ("stethoscope", "#0B1F4D", "#1456A8"),
    "followups": ("calendar", "#1456A8", "#0EA5E9"),
    "references": ("book", "#475569", "#94A3B8"),
    "disclaimer": ("info", "#475569", "#94A3B8"),
}

LIFESTYLE_STYLE: dict[str, tuple[str, str, str]] = {
    "activity": ("activity", "#16A34A", "#22D3EE"),
    "sleep": ("moon", "#4F46E5", "#7C3AED"),
    "stress": ("sparkles", "#DB2777", "#F472B6"),
    "hydration": ("droplet", "#0284C7", "#22D3EE"),
    "sunlight": ("sun", "#EAB308", "#F97316"),
    "habits": ("check", "#0F766E", "#14B8A6"),
}


def badge(style: tuple[str, str, str], cls: str = "icon-badge", icon_cls: str = "h-5 w-5") -> Markup:
    name, a, b = style
    return Markup(  # noqa: S704 — static, trusted markup
        f'<span class="{cls}" style="background:linear-gradient(135deg,{a},{b})">{icon(name, icon_cls)}</span>'
    )


def group_badge(group: str, cls: str = "icon-badge", icon_cls: str = "h-5 w-5") -> Markup:
    return badge(GROUP_STYLE.get(group, GROUP_STYLE["other"]), cls, icon_cls)


def section_badge(key: str, cls: str = "icon-badge", icon_cls: str = "h-5 w-5") -> Markup:
    return badge(SECTION_STYLE.get(key, ("info", "#1456A8", "#06B6D4")), cls, icon_cls)


def lifestyle_badge(cat: str) -> Markup:
    return badge(LIFESTYLE_STYLE.get(cat, ("check", "#1456A8", "#06B6D4")))


def icon_paths(name: str) -> str:
    """Raw inner SVG of an icon (24×24 coordinate space), for embedding inside larger SVGs."""
    return _P.get(name, _P["info"])
