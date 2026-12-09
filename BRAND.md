# GucciClips brand guide

## Name & promise
**GucciClips** uses "gucci" in the slang sense: *good, great, sorted*. Your clips are gucci.
Tagline: **"Your best moments, made vertical."**
Voice: warm, confident and creator-friendly. Short sentences. Be honest about limits, such as upscaling, file sizes and caption accuracy.

> ⚠️ **Trademark note.** "Gucci" is a registered trademark of the Italian fashion house Gucci, which actively enforces it. Using it in a product name carries legal risk, especially if the app is sold, put in an app store or marketed widely. Before a public launch, talk to a trademark lawyer or pick a fallback name. Until then, never use Gucci's visual identity: no interlocking-G monogram, no green-red-green web stripe, no luxury serif logotype, and no implied endorsement. The name lives in one place in the code (`APP_NAME` in `app/paths.py`) plus the UI text, so a rename is easy.

## Logo
`static/logo.svg` (app icons in `packaging/icon.*`): a soft blush landscape frame (your long-form video) overlapped by a tilted hot-pink 9:16 card with a play button (the vertical clip), and a small sparkle. Keep clear space of ¼ of the icon's width around it. Minimum size 20 px. Don't recolour the card, flatten the tilt or add a monogram.

Wordmark: "Gucci" in white plus "Clips" in the Glow gradient, Poppins ExtraBold, tracking −2%.

## Colour
| Token | Hex | Use |
|---|---|---|
| Ink | `#14060E` | Background |
| Surface | `#1E0D17` | Cards |
| Surface 2 | `#2A1320` | Raised elements |
| Line | `#3D1D2F` | Borders |
| Text | `#FFF1F7` | Primary text |
| Muted | `#C9A3B6` | Secondary text |
| **Hot Pink** | `#FF3E9A` | Brand primary, focus, caption highlight |
| Candy | `#FF8FC7` | Gradient end, hovers |
| Blush | `#FFC2DE` | Soft accents, logo frame |
| Berry | `#C2186B` | Deep accent |
| Mint | `#39E6A8` | Success ("fits") |
| Amber | `#FFC857` | Warnings |
| **Glow gradient** | Hot Pink → Candy, 135° | Primary buttons, headline highlight, logo card |

Text on the Glow gradient is dark (`#2A0618`) for contrast.

## Type
- **UI headings and buttons:** Poppins ExtraBold, bundled.
- **Body:** the system UI font.
- **Caption fonts (burned into videos):** Montserrat Black (Pop), Anton (Punch) and Poppins ExtraBold (Clean). All are OFL-licensed and bundled, so captions look identical on every computer.

## UI patterns
Numbered steps (1 Source → 5 Your clips) in pink gradient squares, dark plum cards with 18 px corners, choice cards with a hot-pink outline when selected, status pills (mint = good, amber = caution, red = blocked), and a phone-shaped live preview with a pink glow.
