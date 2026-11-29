# Repository slide presentation

Open `index.html` in a modern browser and refresh an already-open copy after updates. It now opens directly in **slide mode**: exactly one slide is visible, and the complete canvas fits the available viewport without page scrolling.

The file contains its own styles, scripts, vector-like diagrams, favicon, and content. Copy `index.html` alone to share it; no build, packages, server, or network connection are required for the presentation content. External source/evidence links require internet access.

## Slides and layout

The deck has **19 slides on desktop and portrait screens**, with the same order and no extra slide appendix. The 23 component references are consolidated into eight themed deep dives rather than one or two slides per component.

| Slides | Content |
| --- | --- |
| 1–5 | Idea, goal, highlights, workflow, architecture |
| 6–10 | Control/persistence; execution/providers; isolation/capture; verification/delivery; memory |
| 11–14 | Recovery; harness improvement; evaluation; operational experiments |
| 15–18 | Measured results; remaining gaps; quick start; source links |
| 19 | Where to use it: repository maintenance, recurring local workflows, and service health checks |

The 1280 × 720 landscape or 440 × 800 portrait canvas still fits uniformly inside the viewport. Portrait copy is concentrated without adding pages. Grouped slides retain the component responsibilities and key boundaries; **Full reference / Reference** opens the corresponding detailed entry in Reading view. All 23 full entries remain available offline, and print includes the complete reading document.

The dark stage, forest/lime palette, framed slides, typography, contents navigation, transitions, and reduced-motion behavior are preserved. The historical implementation/evidence snapshot remains `da9b0ce`, dated 28 November 2026. The evidence numbers are observations, not live status.

## Controls

| Control | Behavior |
| --- | --- |
| Previous / Next | Change the visible slide. |
| Left / Right, Page Up / Page Down | Navigate outside text-entry controls. |
| Space | Advance when focus is outside a button/link or text-entry control. |
| Home / End | First / last slide. |
| Contents | Open the contents list; choose any slide. |
| Chapter picker | Jump to the first slide of a topic; shown where header space permits. |
| Architecture cards | Jump to the corresponding grouped deep dive. |
| Full reference / Reference | Open the relevant full component entry in Reading view. |
| Reading view / Read | Switch to the continuous document. |
| F | Toggle slide / reading view outside text-entry controls. |
| Escape | Close Contents first; otherwise leave slide mode. |
| Fullscreen | Request browser fullscreen where allowed; fitting does not depend on it. |
| Print, in reading view | Open the browser print dialog; all component panels are included. |

Touch swipe navigation is implemented for the slide stage. Its gesture behavior was not exercised by the automated desktop browser input tools. Normal touch buttons are available throughout.

Without JavaScript, the original chapters and every component panel remain readable. The slide engine and interactive controls require JavaScript.

## Optional local preview

From the repository root:

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory docs/presentation
```

Open `http://127.0.0.1:8000`; stop the server when finished. The runtime worker is not needed to view the presentation.

## Validation

[slide-validation.json](slide-validation.json) records the current browser checks:

- Exactly **19 slides in all six viewports**: 1440 × 960, 1366 × 768, 1280 × 720, 390 × 844, 677 × 989, and 768 × 1024.
- **114 slide/viewport checks** passed: one visible slide, no canvas/content overflow, and no page scrolling in slide mode.
- The new final slide fits on desktop, phone, and tablet. End and Contents reach it, and Next is disabled on slide 19.
- Architecture navigation still reaches the grouped verification slide. Prior workflow-state, full-reference, keyboard, and bookmark checks are preserved in the [18-slide validation report](../../reports/presentation-validation-18-slides.json).
- JavaScript syntax, unique IDs, internal anchors, all 23 source-module links, and self-contained assets passed structural checks.
- Browser QA used localhost; direct `file://` navigation is blocked by the in-app preview policy. Unchanged workflow scenarios, printed pagination, fullscreen, and touch gestures were not retested for this added page.

The earlier 42/81-slide validation is retained separately in [the archived report](../../reports/presentation-validation-42-slides.json).

Screenshots: [opening slide](preview.jpg), [grouped deep dive](grouped-preview.jpg), [workflow](workflow-preview.jpg), and [portrait grouped deep dive](mobile-preview.jpg). New final-slide previews: [desktop](use-cases-preview.jpg) and [portrait](use-cases-mobile-preview.jpg). The HTML does not load these images.
