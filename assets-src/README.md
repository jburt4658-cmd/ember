# Source assets

- `xbox-controller.glb`: Xbox One S controller model, **CC0** (public domain).
  Rendered into the setup animation with:

      blender -b --python tools/render-controller.py -- assets-src/xbox-controller.glb overlay/opt/ember/launcher/assets/controller 32

  The script mirrors the model left-to-right (this export needs it), stands it
  upright, lights it, and writes the frames plus `anim.json` (button positions).
