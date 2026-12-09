// Test mode: the page reports its own state so tests read behaviour, never internals.
export function exposeTestMode(stage, layers, extra, roles) {
  const small = document.createElement("canvas"); // picture()'s scaled-down copy
  window.__world = {
    ready: false,
    // The walker and walkable-map layers used by the sidecar.
    roles,
    // random per page load, so a test can prove a change happened without a reload
    loadId: Math.random().toString(36).slice(2),
    presets: stage.presets,
    setCamera: name => stage.setCamera(name),
    orbit: deg => stage.orbit(deg),
    // a free camera for close-up review shots: view([x, y, z], [tx, ty, tz])
    view(position, target) {
      const { camera, controls } = stage;
      camera.position.fromArray(position); controls.target.fromArray(target);
      controls.minDistance = Math.min(controls.minDistance, camera.position.distanceTo(controls.target));
      controls.update();
      stage.state.cameraView = "custom";
    },
    benchmark: frames => stage.benchmark(frames),
    // run `seconds` of world time at once, in fixed steps of dt, without drawing: the layers'
    // own update(dt) runs exactly as in the render loop. Returns how long the steps took.
    advance(seconds, dt = 1 / 30) {
      const times = [];
      for (let t = 0; t < seconds - 1e-9; t += dt) {
        const t0 = performance.now();
        stage.tick(dt);
        times.push(performance.now() - t0);
      }
      const sorted = [...times].sort((a, b) => a - b);
      const at = q => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? 0;
      return { steps: times.length, median: at(0.5), p95: at(0.95), max: at(1) };
    },
    // N03: draw one frame now, as the render loop would, and return it as a JPEG data URL (quality 0..1), so the
    //sidecar can record a picture between two ticks of advance; drawing moves nothing in the world
    //
    //Sharper pictures: when the page draws at more pixels than it shows (?ss=2: 2560 by 1440 for a 1280
    // by 720 page), the picture is scaled back down to the page's size on a 2D canvas (each output pixel the average of
    // the 2 by 2 drawn under it, on top of the renderer's 4x MSAA), so the frame keeps its size and gains detail.
    // opts.pixelRatio draws this one picture at another scale (1: as before), for before and after comparisons.
    picture(quality = 0.9, opts = {}) {
      const r = stage.renderer, keep = r.getPixelRatio(), want = opts.pixelRatio ?? keep;
      if (want !== keep) r.setPixelRatio(want);
      stage.controls.update();
      r.render(stage.scene, stage.camera);
      const src = r.domElement;
      const w = src.clientWidth || Math.round(src.width / want), h = src.clientHeight || Math.round(src.height / want);
      let url;
      if (src.width > w) {
        small.width = w; small.height = h;
        const g = /** @type {CanvasRenderingContext2D} */ (small.getContext("2d"));
        g.imageSmoothingEnabled = true; g.imageSmoothingQuality = "high";
        g.drawImage(src, 0, 0, w, h);
        url = small.toDataURL("image/jpeg", quality);
      } else url = src.toDataURL("image/jpeg", quality);
      if (want !== keep) r.setPixelRatio(keep);
      return url;
    },
    // where a world point lands on screen: ndc x, y in -1..1 and whether the camera sees it
    inView(x, y, z) {
      const { camera, THREE } = stage;
      camera.updateMatrixWorld();
      const p = new THREE.Vector3(x, y, z).project(camera);
      const ahead = new THREE.Vector3(x, y, z).applyMatrix4(camera.matrixWorldInverse).z < 0;
      return { x: p.x, y: p.y, inView: ahead && Math.abs(p.x) <= 1 && Math.abs(p.y) <= 1 };
    },
    // call a layer's public action, for example act("buildings", "hide", id)
    act: (id, name, ...args) => layers.get(id)?.actions?.[name]?.(...args),
    state() {
      const size = stage.drawSize();
      return {
        ...layers.report(),
        camera: stage.cameraInfo(),
        settings: { fps: stage.state.fps, quality: stage.state.quality, people: stage.state.people, traffic: stage.state.traffic,
          mouse: stage.state.mouse, look: stage.state.look, invert: stage.state.invert, captured: stage.state.captured },
        drawSize: { width: size.x, height: size.y },
        measuredFps: stage.state.measuredFps,
        render: stage.renderInfo(),
        ...extra(),
      };
    },
  };
  return window.__world;
}
