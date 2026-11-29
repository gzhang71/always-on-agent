# Repository slide presentation

Open `index.html` in a modern browser and refresh an already-open copy after updates. It now opens directly in **slide mode**: exactly one slide is visible, and the complete canvas fits the available viewport without page scrolling.

The file contains its own styles, scripts, vector-like diagrams, favicon, and content. Copy `index.html` alone to share it; no build, packages, server, or network connection are required for the presentation content. External source/evidence links require internet access.

## Slides and layout

- **42 landscape slides**, including a separate slide for every one of the 23 components.
- **81 portrait slides** on narrow/tall screens. Dense topics and component deep dives split into shorter pages, preserving readable type instead of squeezing a widescreen deck onto a phone.
- A 1280 × 720 landscape canvas or 440 × 800 portrait canvas scales uniformly inside the available stage. Resize handling preserves the current slide or its corresponding topic/component when layouts change.
- Dense highlights, architecture, memory, recovery, harness, evidence, and getting-started content have separate slides.
- A dark presentation stage, forest/lime palette, framed slides, stronger typography, architecture routing diagrams, and restrained transitions give the deck a consistent visual system. Reduced-motion preferences disable slide animations.
- Reading view retains the original continuous document with all component details. Print uses that complete reading document, not the currently selected slide.

The content covers goals/proposed OKR, highlights, workflow, architecture, every runtime/experiment module, memory policy, recovery, harness evaluation, measured progress, and getting started. Implementation/evidence links remain pinned to runtime snapshot `da9b0ce`, dated 28 November 2026. The numbers are historical observations, not live status.

## Controls

| Control | Behavior |
| --- | --- |
| Previous / Next | Change the visible slide. |
| Left / Right, Page Up / Page Down | Navigate outside text-entry controls. |
| Space | Advance when focus is outside a button/link or text-entry control. |
| Home / End | First / last slide. |
| Contents | Open the contents list; choose any slide. |
| Chapter picker | Jump to the first slide of a topic; shown where header space permits. |
| Component directory / architecture cards | Jump directly to a component's deep dive. |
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

[slide-validation.json](slide-validation.json) records the browser checks:

- **369 slide/viewport checks** across 1440 × 960, 1366 × 768, 1280 × 720, 390 × 844, 677 × 989, and 768 × 1024.
- Every checked slide had exactly one visible slide, content within its canvas, a canvas within the viewport, and no page scroll in slide mode.
- All four workflow states also fit on both desktop and portrait decision slides.
- Contents/Escape, keyboard navigation, chapter controls, architecture links, both component-directory pages, responsive component continuity, reading view, and mobile component selection were exercised.
- JavaScript syntax, unique IDs, internal anchors, all 23 source-module links, and absence of external page assets passed structural checks.
- The preview environment denied a fullscreen request; the UI handled it gracefully and retained the fitted deck. Fullscreen availability depends on the browser/embedding environment.
- Browser QA used localhost because the in-app browser policy disallows direct `file://` navigation. Direct file loading and printed pagination were not browser-verified.

Retained screenshots: [opening slide](preview.jpg), [workflow slide](workflow-preview.jpg), and [portrait decision slide](mobile-preview.jpg). The HTML does not load these images.
