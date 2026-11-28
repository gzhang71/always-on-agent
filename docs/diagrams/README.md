# Workflow diagram

- `agent-workflow.svg`: scalable README diagram.
- `agent-workflow.png`: visually checked raster preview.
- `agent-workflow.excalidraw`: editable native scene.

Regenerate the SVG and editable scene from the shared layout:

```sh
python3 scripts/draw_workflow.py
```

On macOS, regenerate the preview with Quick Look and an isolated Pillow dependency:

```sh
uv run --with pillow python scripts/draw_workflow.py --png
```

Pillow is a diagram-authoring dependency only. It is not added to the agent runtime. The generator is the source for generated assets; if you edit the Excalidraw file directly, export the corresponding SVG/PNG yourself to preserve those edits.
