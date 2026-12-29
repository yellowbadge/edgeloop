# Design System

A research terminal: dense, calm, explicit. No exchange branding, profit celebration or one-click
order affordance. This document describes `frontend/src/styles.css` and `frontend/src/common.tsx`
as actually implemented (UI-06/RP-2 pass) -- not an aspirational spec. Where an earlier version of
this document described something not yet built, that description has been corrected or removed.

## Layout (desktop-first, ≥ 56rem)
A fixed left sidebar (brand + section nav) beside a scrolling main column, which itself has a
sticky top bar (mode badge, active paper run context, theme toggle) above the page content:
```
┌──────────┬──────────────────────────────────────────────────────────────────┐
│ EdgeLoop │ SIMULATION ONLY   [PAPER · SYNTHETIC] Risk: RUNNING  Last data: … │ ← sticky topbar
├──────────┤──────────────────────────────────────────────────────────────────┤
│ Command  │ ┌ Current paper run ─────────────────────────────────────────┐   │
│  Centre  │ │ Risk status  NAV  Cash  Drawdown  Progress   [NAV chart]    │   │
│ Market   │ └──────────────────────────────────────────────────────────┘   │
│  Scout   │ ┌ Datasets ──────────────────┐ ┌ Latest research replay ────┐ │
│ Portfolio│ └────────────────────────────┘ └────────────────────────────┘ │
│ & Risk   │                                                                 │
│ Trade    │                                                                 │
│  Journal │                                                                 │
│ Research │                                                                 │
│  Lab     │                                                                 │
│ Approval │                                                                 │
│  Centre  │                                                                 │
│ Settings │                                                                 │
└──────────┴──────────────────────────────────────────────────────────────────┘
```
Seven sections, each its own view: Command Centre, Market Scout, Portfolio & Risk, Trade Journal,
Research Lab, Approval Centre (UI-06), Settings. Every section is a plain, keyboard-reachable nav
button (`aria-current="page"` on the active one) -- no single-letter or chorded shortcuts (`g s`
etc.) exist; an earlier draft of this document described some that were never built.

## Approval Centre (UI-06)
Read-only: active champion (resolved config hash, or an honest "no promotion has ever been
approved"), an on-demand, independently re-derived eligibility/reproducibility check against any
closed shadow run, the full append-only promotion history, and a table of the exact CLI commands
for the three human-only mutating acts (`promotion approve` / `rollback` / `activate`). No button
on this page can approve, roll back or activate anything -- there is no mutating API route for any
of the three, by design (`src/trader/api/app.py`'s own module docstring and
`tests/integration/test_promotion_api.py`).

## Responsive
≥56rem: sidebar + content, as above. <56rem: the sidebar collapses to a horizontal, wrapping nav
strip above the content; tables scroll horizontally within their own bordered frame rather than
the whole page scrolling sideways.

## Tokens (`frontend/src/styles.css`)
Graphite palette, CSS custom properties on `:root`, overridden by `prefers-color-scheme: dark` and
by `[data-theme="light"|"dark"]` (the in-app toggle, persisted per-browser via `localStorage`,
falling back to "system" if storage is unavailable):

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` / `--bg-raised` | #F4F5F6 / #FFFFFF | #15171A / #1C1F23 | canvas / panel |
| `--text` / `--text-muted` | #15181C / #5B6168 | #E7E9EB / #A3A9B1 | body text / secondary |
| `--border` / `--border-strong` | #DDE0E3 / #C6CAD0 | #2A2E33 / #3A3F45 | hairlines |
| `--accent` (teal) | #0F766E | #2DD4BF | positive, focus, primary action |
| `--warn` (amber) | #9A6400 | #E3B341 | caution, in-between states |
| `--danger` (red) | #B3261E | #F2756B | breach, rejection, halted |

No gradients, drop shadows beyond a 1px hairline-equivalent, or decorative illustration. Numbers
use `font-variant-numeric: tabular-nums` throughout tables, `<dl>` definition lists and stat tiles.
Semantic `Badge`/`Stat` tone is conveyed by both colour and text (`RUNNING`/`HALTED`, `eligible`
badge text etc.), never colour alone.

## Components (`frontend/src/common.tsx`)
`Panel` (bordered, raised section), `StatGrid`/`Stat` (compact metric tiles with an optional
semantic tone), `Badge` (tone-aware label), `Table` (sticky, scrollable header), `Loading` (shared
loading/error/empty-data states), `useTheme` (persisted light/dark/system toggle).

## Accessibility
Every nav button, form control and table has a text label or `aria-label`; `:focus-visible` is
styled everywhere (never suppressed); colour is never the only signal for a verdict or risk state.
`@media (prefers-reduced-motion: no-preference)` gates the only transitions this stylesheet
defines (colour/border fades on hover and theme switch) -- reduced-motion users get instant state
changes, never a janky partial transition. WCAG AA contrast was checked visually in both themes
during the RP-1/UI-06 pass, not machine-verified against a formal AA test suite in this pass.
