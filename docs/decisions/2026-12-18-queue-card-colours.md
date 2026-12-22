# The Queue's card: quiet colours (2026-12-18)

**Status:** agreed with Paul on 2026-12-18 from the mockup `docs/mockups/reviews/td3492-src/queue-card.html`; the
design is TD-3492 (§4.5 screen 12 *The ticket card*: *Colour, on every page*), to be built by TD-3493.

## The problem

Paul, of the mockup's first colours, which were the app's own: the orange, *while it draws attention well, is too
bright in contrast to both dark and light background*; *we may need to use a darker/lighter orange and/or less
contrasting accent colors in general*. The amber, `#f59e0b` in both themes, filled a block 140 px wide and up to
450 px tall on every card that needs the person, and stood at 8:1 against a dark card.

## What others do

A study by a Sonnet research agent on 2026-12-18, from published design tokens; the values below were read again at
their sources the same day.

| system | a large area | a small solid | amber as text |
|---|---|---|---|
| [GitHub Primer](https://unpkg.com/@primer/primitives@latest/dist/css/functional/themes/light.css) | `#fff8c5`; dark, amber at 15% | `#9a6700`; dark `#9e6a03` | |
| [Atlassian](https://unpkg.com/@atlaskit/tokens@latest/dist/esm/artifacts/tokens-raw/atlassian-light.js) | `#FFF5DB`; dark `#3A2C1F` | `#FBC828` in both | `#9E4C00`; dark `#FBC828` |
| [Grafana](https://github.com/grafana/grafana/blob/main/packages/grafana-data/src/themes/createColors.ts) | | `#ff9900` in both | `#B04E0C`; dark `#fbad37` |
| [Sentry](https://unpkg.com/@sentry/scraps@latest/dist/theme/variables.css) | a thin wash | `#ffce00` in both | `#a45200`; dark `#ffce00` |
| [Shopify Polaris](https://unpkg.com/@shopify/polaris-tokens@latest/dist/css/styles.css), light only | `#fff1e3` | `#ffb800` | |
| [IBM Carbon](https://unpkg.com/@carbon/themes@latest/lib/index.js) | | `#f1c21b` in both | |
| [Radix Colors](https://unpkg.com/@radix-ui/colors@latest/amber.css) | `#fff7c2`; dark `#302008` | `#ffc53d` in both | `#ab6400`; dark `#ffca16` |

None fills a large area with a bright amber. A large area takes a quiet tint with coloured words; the bright one is for
a badge, a button or a dot. Vercel and Linear publish no values a reader could take, and no token source was found for
Stripe, Notion, Slack or Raycast, so nothing is claimed of them.

## What was tried

| palette | **You**, dark | **You**, light | contrast of its words | |
|---|---|---|---|---|
| as it was | `#f59e0b` | `#f59e0b` | 8.3 | too bright |
| deep solid | `#a3600a`, white | `#b45f06`, white | 5.0, 4.6 | heavy where several stand in a row |
| **tint** | `#5b3d0a`, `#fcd34d` | `#fcdc8a`, `#5c3000` | 6.9, 8.4 | **chosen** |
| neutral, a coloured edge | `#2a2216`, `#fbbf24` | `#fff4d6`, `#7a4100` | 9.4, 7.4 | **You** no longer stands out |

Paul took the tint, without the bright edge it came with (*it adds noise*), and with the block's colour as a thin
outline round the card. The black and white buttons became grey, since they *don't really look like they are part of
the card*. The tint's weak point: against a dark card it stands at 1.7:1, so it is found by being the only warm block
and by its word, not by its brightness. With red-green colour blindness simulated it was still the first thing seen in
the dark theme; the light theme was not looked at so.
