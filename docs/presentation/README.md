# Repository presentation

Open `index.html` in a modern browser. It is a single, portable HTML presentation with inline styles, scripts, diagrams, and content. You can copy that file alone; no build, package installation, server, or network connection is required to view its content. External GitHub source/evidence links require internet access.

## Contents

- Repository goal, proposed OKR, and six implementation highlights.
- Interactive workflow scenarios: checks pass, check rejects, worker crash, and provider limit.
- Clickable architecture map across control, execution, trust/learning, and evidence layers.
- 23 component deep dives covering all 23 Python modules, with responsibilities, inputs, outputs, behavior, boundaries, and pinned source links.
- Memory policy, durable recovery, harness comparison, measured progress, and quick start.

The source/evidence snapshot is commit `da9b0ce`, dated 28 November 2026. Numbers are historical observations rather than live status. The presentation preserves the distinction between eight checked model completions and two local recoveries, the unmet seven-day reliability target, and the local Harness²-inspired pilot versus the upstream framework.

## Controls

- Use chapter links, the compact chapter picker, or Previous / Next.
- Left / Right or Page Up / Page Down move between chapters when focus is outside interactive controls.
- **F** toggles presentation mode; **Escape** exits it.
- Presentation mode removes the sidebar and widens the reading area; it does not request browser fullscreen.
- **Print** opens the browser print dialog. Print styles include every component panel, even when it is hidden in the interactive view. Browser-specific pagination may vary.
- On a small screen, use the component dropdown. On desktop, scroll the component selector to see every component.

Without JavaScript, the chapters and all component panels remain readable; the interactive controls require JavaScript.

## Optional local preview

From the repository root:

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory docs/presentation
```

Open `http://127.0.0.1:8000`, then stop the server when finished. The runtime worker is not needed to view the presentation.

## Validation

- Browser-checked at desktop 1440 × 960 and mobile 390 × 844, plus the in-app browser's default compact viewport.
- All 23 component selectors, all four scenarios, architecture-to-component navigation, presentation mode, Escape, chapter controls, and keyboard navigation exercised.
- JavaScript syntax checked with `node --check`; unique IDs, internal anchor targets, chapter count, module-source coverage, and absence of external page assets checked structurally.
- Direct `file://` navigation is blocked by the in-app browser's protocol policy, so browser QA used localhost. The file's self-contained structure was checked; direct local-file loading and printed pagination were not browser-verified.

`preview.jpg` is a desktop screenshot for documentation. The HTML does not load it and remains independent of that image.
