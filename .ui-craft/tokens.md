# Quant Platform Token Decisions

## Dark Theme

- Canvas: `#131722`
- Navigation/topbar: `#171b26`
- Panel: `#1e222d`
- Raised/hover: `#252a37` / `#2a2e39`
- Border: `#2f3440`
- Strong border: `#3b414e`
- Text: `#d1d4dc`
- Secondary text: `#b2b5be`
- Muted text: `#9aa0ad`
- Interactive blue: `#2962ff`
- Blue text/focus: `#8fb1ff`
- Market up: `#f23645`
- Market down: `#089981`

## Light Theme

- Canvas: `#f4f5f8`
- Navigation: `#eef1f5`
- Panel: `#ffffff`
- Raised/hover: `#f0f2f6` / `#e8ebf0`
- Border: `#dfe3eb`
- Strong border: `#c8ceda`
- Text: `#131722`
- Secondary text: `#454955`
- Muted text: `#6a6d78`
- Interactive blue: `#2962ff`
- Market up: `#d32f2f`
- Market down: `#007a63`

## Type And Shape

- Body/UI and numeric data share one system UI stack (Segoe UI Variable / Segoe UI,
  PingFang SC, HarmonyOS Sans SC, Microsoft YaHei UI, Noto Sans CJK SC) so Chinese and
  Latin numerals keep the same baseline and x-height.
- Numeric alignment uses `tabular-nums` and `slashed-zero` instead of a separate display font.
- Code, identifiers and timestamps use the system mono stack (`ui-monospace`, Cascadia Mono,
  JetBrains Mono, Consolas).
- UI 13px, dense data 12px, metadata 11px minimum.
- Standard font weights only: 400 / 500 / 600 / 700.
- Spacing: 4/8/12/16/24/32.
- Controls 4px radius, panels 6px, overlays 8px.
- Desktop controls may stay dense; mobile interactive targets are at least 36px, with
  header icon targets 40px.
- Motion: 120ms feedback, 200ms small UI, 280ms overlays; respect reduced motion.
