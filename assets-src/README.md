# Source assets

The setup animation was rendered from a CC0 Xbox One S controller model that
isn't kept in this repository. To re-render it, export the model as .glb and run:

    blender -b --python tools/render-controller.py -- MODEL.glb overlay/opt/ember/launcher/assets/controller 32

The script mirrors the model left-to-right (that export needed it), stands it
upright, lights it, and writes the frames plus `anim.json` (button positions).
