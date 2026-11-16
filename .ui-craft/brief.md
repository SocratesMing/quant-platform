# Quant Platform Design Brief

## Product

Quant Research Platform is a desktop-first multi-market research terminal for
Chinese quant researchers and strategy operators. Users need to understand the
market, inspect an instrument, develop a strategy, and review a backtest without
losing context.

## Direction

- Dark-first professional trading terminal inspired by TradingView's visual
  hierarchy, not a pixel copy.
- Graphite-blue neutral surfaces, a single interactive blue, and dense but
  readable data presentation.
- Domestic market semantics: red is up, green is down.
- The product UI is the visual identity; no decorative illustration or marketing
  imagery is needed.

## Signature

The global command palette is always discoverable in the top bar and supports
cross-market symbol search plus application commands.

## Learned Constraints

- Preserve all existing routes, query parameters, APIs, and business behavior.
- Keep the desktop workspace dense, but do not use tiny text to create density.
- Mobile keeps core navigation, search, reading, and chart interaction.
- A user's selected chart period and drawings must survive a reload locally.
- Strategy-code technical indicators use TA-Lib; the K-line chart continues to
  use klinecharts' built-in indicator calculations.
