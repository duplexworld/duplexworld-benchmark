# The pointing hand: a robot hand in the 3D scene

Setting `hand_pointer: robot_hand` (the default). Code in `src/pointer/` and `scripts/pointer/`, the meshes in
`data/pointer/`, tests in `tests/test_pointer.py` and `tests/test_plug_motion.py`.

## In one line

When the user points ("is it this one?"), a robot hand rises into her glasses view from below with its fingertip on the
lamp. It is a real object in the 3D room, so it is lit, shadowed and hidden by furniture like everything else, and the
smooth replay draws the very same hand.

An analogy for a non-technical audience: a drawn pointer is a sticker put on a photo after it was taken; the robot hand
is an actor standing in the room when the photo is taken.

## Why it lives in the scene

The assistant gets frames at 1 fps or less, while the call page shows a smooth 24 fps re-render. Anything pasted on the
frame afterwards looks inconsistent between the two, so the hand is an AI2-THOR object. The older pointers (`finger_flat`,
a drawn hand; `gaze_dot`, an eye-tracking ring) are drawn on the frame by `src/sim/glasses.py`, are selected by the
`pointer` setting and are not used by the final tasks.

How the mesh gets into the house on the 5.0.0 build (also in `data/assets/PIPELINE.md`): `CreateObjectPrefab` needs the
procedural asset database, which the house scenes lack, so the sidecar loads the `Procedural` scene, creates both hands
there, loads the house again (the database survives the scene load) and `SpawnAsset`s them after every `reset`.
`TeleportObject` (kinematic) places the hand before each picture.

## The hand

`scripts/pointer/robot_hand_blender.py` (Blender, CPU) builds it from rounded boxes, cylinders and ball joints, nothing
downloaded: off-white shells, graphite joints, a lavender ring at the wrist; the index finger straight, three fingers
curled, the thumb tucked. It is written as THOR assets `robot_hand_R.json` and `robot_hand_L.json` (the left one mirrored)
with the origin at the index fingertip and +z along the finger. `scripts/pointer/preview_blender.py` renders the exported
asset in Blender for a quick look.

## Where the hand goes (`src/pointer/hand.py`, pure math)

- The fingertip sits on the line from her eye to the device's target point, 0.48 m from the eye, so in the picture it is
  on the device at every distance. The target point is the device's box, 18% down from its top.
- The finger is tilted 38 degrees off that line, so it is seen side on; the arm enters below the frame. The back of the
  hand faces her eye.
- A device in the left 15% of the picture gets the right hand, one in the right 15% the left hand; between, the right hand
  unless the device she does not mean is to the right of the target.
- Over time: reach-in over 0.6 s, held while the pointing row is up, lowered over 0.5 s after it ends.

Both renderers call one function, so the call and the replay match:

```python
from homeworld.pointer.hand import hand_state, target_point
h = hand_state(pose, t, rows, targets, width=1280, height=720, vfov=60.0, agent_y=agent_y)
```

## Head wobble

The glasses picture carries a slight head wobble (1.2 degrees of yaw, 0.6 degrees of nod, 4 cm of sway, each slow and out
of step with the others; `src/user/head_wobble.py`, setting `head_wobble`). It is a pure function of call time, so the live
call and the replay compute the same pose.

## Plug motion

When the user plugs a lamp in on the assistant's word, the robot hand visibly does it in the 3D scene: she gets up from the
bed, crouches by the nightstand, picks the plug up off the floor, pushes it into the wall socket and goes back to her seat
(about 6 s, `src/pointer/plug_motion.py`, pure math). The lamp gets power only once the plug is seated (a `set_power`
before that is refused "did not start"), then fades up over 0.8 s. The cord follows the plug (36 cord shapes baked in
Blender, `data/pointer/plug_props/`, built by `scripts/pointer/plug_props_blender.py`). The state machine is
`src/pointer/live_plug.py`, installed by `run.py` for bedroom calls; the replay applies the same function in the same
order (walk, trip, wobble).
