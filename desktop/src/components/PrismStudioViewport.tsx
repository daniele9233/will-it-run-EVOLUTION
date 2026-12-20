import { useEffect, useRef, useState, type MutableRefObject } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { t } from "../lib/i18n";
import type { ViewportCameraPose } from "../lib/studio3d";

export type ViewportShading = "pbr" | "clay" | "wireframe";
export type ViewportViewMode = "3d" | "render" | "split";

export interface ViewportMeshStats {
  triangles: number;
  meshes: number;
  sizeM: [number, number, number];
  boneCount: number;
  animationNames: string[];
}

interface ViewportProps {
  /** Legacy base64 data URL (kept for PrismStudio3D.tsx backwards compatibility). */
  data?: string;
  /** Preferred raw binary `.glb` buffer (zero-Base64 IPC path). */
  buffer?: ArrayBuffer | null;
  /** Changing sceneKey re-frames the camera; keeping sceneKey preserves user camera across hot-swapped steps. */
  sceneKey?: string;
  shading?: ViewportShading;
  viewMode?: ViewportViewMode;
  renderUrl?: string | null;
  /** Toggle Three.js SkeletonHelper bone overlay when a rigged skeleton is present. */
  showSkeleton?: boolean;
  /** Selected animation clip name from the loaded GLB (e.g. "TPose", "Idle_Breath"). */
  activeAnimation?: string | null;
  /** Activity-gated animation playback (ZERO RAF loop when false!). */
  animationPlaying?: boolean;
  /** Activity-gated turntable rotation (ZERO RAF loop when false!). */
  turntable?: boolean;
  /** Increment to force camera re-centering on the loaded model. */
  resetCameraTick?: number;
  cameraRef?: MutableRefObject<ViewportCameraPose | null>;
  onStats?: (stats: ViewportMeshStats) => void;
}

function disposeObjectTree(object: THREE.Object3D, skipMaterials?: Set<THREE.Material>) {
  const materials = new Set<THREE.Material>();
  const textures = new Set<THREE.Texture>();
  object.traverse(node => {
    if (node instanceof THREE.Mesh || node instanceof THREE.LineSegments || node instanceof THREE.Line) {
      node.geometry.dispose();
      const orig = node.userData.__studioOrigMat as THREE.Material | THREE.Material[] | undefined;
      const current = node.material as THREE.Material | THREE.Material[] | undefined;
      const collect = (mat: THREE.Material | THREE.Material[] | undefined) => {
        if (!mat) return;
        const list = Array.isArray(mat) ? mat : [mat];
        for (const m of list) {
          if (!skipMaterials?.has(m)) materials.add(m);
        }
      };
      collect(current);
      collect(orig);
    }
  });
  materials.forEach(material => {
    Object.values(material).forEach(value => {
      if (value instanceof THREE.Texture) textures.add(value);
    });
    material.dispose();
  });
  textures.forEach(texture => texture.dispose());
}

function computeStats(root: THREE.Object3D, clips: THREE.AnimationClip[]): ViewportMeshStats {
  let triangles = 0;
  let meshes = 0;
  const bones = new Set<string>();
  root.traverse(node => {
    if (node instanceof THREE.Bone) {
      bones.add(node.uuid);
    }
    if (!(node instanceof THREE.Mesh)) return;
    meshes += 1;
    const geo = node.geometry;
    if (geo.index) {
      triangles += Math.round(geo.index.count / 3);
    } else if (geo.attributes.position) {
      triangles += Math.round(geo.attributes.position.count / 3);
    }
  });
  const box = new THREE.Box3().setFromObject(root);
  const size = new THREE.Vector3();
  if (!box.isEmpty()) box.getSize(size);
  return {
    triangles,
    meshes,
    sizeM: [Number(size.x.toFixed(2)), Number(size.y.toFixed(2)), Number(size.z.toFixed(2))],
    boneCount: bones.size,
    animationNames: clips.map(c => c.name).filter(Boolean),
  };
}

function decodeBase64ToArrayBuffer(dataUrl: string): ArrayBuffer {
  const binary = atob(dataUrl.slice(dataUrl.indexOf(",") + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

export default function PrismStudioViewport({
  data,
  buffer,
  sceneKey = "default",
  shading = "pbr",
  viewMode = "3d",
  renderUrl,
  showSkeleton = false,
  activeAnimation = null,
  animationPlaying = false,
  turntable = false,
  resetCameraTick = 0,
  cameraRef,
  onStats,
}: ViewportProps) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const [splitPct, setSplitPct] = useState(50);

  const engineRef = useRef<{
    renderer: THREE.WebGLRenderer;
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    controls: OrbitControls;
    modelHolder: THREE.Group;
    skeletonHolder: THREE.Group;
    clayMaterial: THREE.MeshStandardMaterial;
    wireMaterial: THREE.MeshBasicMaterial;
    mixer: THREE.AnimationMixer | null;
    clips: THREE.AnimationClip[];
    activeAction: THREE.AnimationAction | null;
    draw: () => void;
    frameCurrent: () => void;
    rebuildSkeletonHelper: (visible: boolean) => void;
    framedKey: string | null;
  } | null>(null);

  const shadingRef = useRef<ViewportShading>(shading);
  shadingRef.current = shading;
  const showSkeletonRef = useRef<boolean>(showSkeleton);
  showSkeletonRef.current = showSkeleton;
  const activeAnimRef = useRef<string | null>(activeAnimation);
  activeAnimRef.current = activeAnimation;
  const onStatsRef = useRef(onStats);
  onStatsRef.current = onStats;
  const cameraOutRef = useRef(cameraRef);
  cameraOutRef.current = cameraRef;

  function applyShading(root: THREE.Object3D, mode: ViewportShading, clay: THREE.Material, wire: THREE.Material) {
    root.traverse(node => {
      if (!(node instanceof THREE.Mesh)) return;
      if (!node.userData.__studioOrigMat) {
        node.userData.__studioOrigMat = node.material;
      }
      if (mode === "clay") {
        node.material = clay;
      } else if (mode === "wireframe") {
        node.material = wire;
      } else {
        node.material = node.userData.__studioOrigMat as THREE.Material | THREE.Material[];
      }
    });
  }

  function selectAnimationClip(
    eng: NonNullable<typeof engineRef.current>,
    clipName: string | null,
  ) {
    if (!eng.mixer || eng.clips.length === 0) return;
    eng.mixer.stopAllAction();
    eng.activeAction = null;
    const chosen = clipName
      ? eng.clips.find(c => c.name === clipName) ?? eng.clips[0]
      : eng.clips[0];
    if (!chosen) return;
    const action = eng.mixer.clipAction(chosen);
    action.reset();
    action.play();
    eng.activeAction = action;
    eng.mixer.update(0);
    eng.draw();
  }

  // Mount persistent WebGLRenderer once (prevents WebGL context churn across step hot-swaps!)
  useEffect(() => {
    const parent = host.current;
    if (!parent) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    } catch {
      const notify = window.setTimeout(() => setFailed(true), 0);
      return () => window.clearTimeout(notify);
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x111413, 1);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.05;
    parent.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.01, 1000);
    camera.position.set(2.4, 1.8, 3.2);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = false; // Strictly on-demand rendering (zero idle RAF loop!)

    const generator = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    const environment = generator.fromScene(room, 0.04);
    scene.environment = environment.texture;
    room.dispose();
    generator.dispose();

    const grid = new THREE.GridHelper(12, 24, 0x3b4d34, 0x1d211f);
    grid.position.y = -0.002;
    scene.add(grid);

    const hemi = new THREE.HemisphereLight(0xeef5ea, 0x1a1e1c, 0.65);
    scene.add(hemi);
    const keyLight = new THREE.DirectionalLight(0xfff6ea, 1.15);
    keyLight.position.set(4, 7, 5);
    scene.add(keyLight);

    const modelHolder = new THREE.Group();
    const skeletonHolder = new THREE.Group();
    scene.add(modelHolder);
    scene.add(skeletonHolder);

    const clayMaterial = new THREE.MeshStandardMaterial({
      color: 0xc9c3b8,
      roughness: 0.62,
      metalness: 0.04,
    });
    const wireMaterial = new THREE.MeshBasicMaterial({
      color: 0xa6d17c,
      wireframe: true,
    });

    const syncCameraOut = () => {
      if (cameraOutRef.current) {
        cameraOutRef.current.current = {
          position: [
            Number(camera.position.x.toFixed(4)),
            Number(camera.position.y.toFixed(4)),
            Number(camera.position.z.toFixed(4)),
          ],
          target: [
            Number(controls.target.x.toFixed(4)),
            Number(controls.target.y.toFixed(4)),
            Number(controls.target.z.toFixed(4)),
          ],
          fov: camera.fov,
        };
      }
    };

    const draw = () => {
      syncCameraOut();
      renderer.render(scene, camera);
    };

    const rebuildSkeletonHelper = (visible: boolean) => {
      while (skeletonHolder.children.length > 0) {
        const old = skeletonHolder.children[0]!;
        skeletonHolder.remove(old);
        disposeObjectTree(old);
      }
      if (!visible || modelHolder.children.length === 0) {
        draw();
        return;
      }
      let hasBones = false;
      modelHolder.traverse(obj => {
        if (obj instanceof THREE.Bone) hasBones = true;
      });
      if (hasBones) {
        const helper = new THREE.SkeletonHelper(modelHolder);
        const mat = helper.material as THREE.LineBasicMaterial;
        mat.depthTest = false;
        mat.transparent = true;
        mat.opacity = 0.92;
        helper.renderOrder = 999;
        skeletonHolder.add(helper);
      }
      draw();
    };

    const frameCurrent = () => {
      if (modelHolder.children.length === 0) {
        draw();
        return;
      }
      const volume = new THREE.Box3().setFromObject(modelHolder);
      if (volume.isEmpty()) {
        draw();
        return;
      }
      const sphere = volume.getBoundingSphere(new THREE.Sphere());
      const radius = Math.max(0.05, sphere.radius);
      controls.target.copy(sphere.center);
      controls.minDistance = radius * 0.15;
      controls.maxDistance = radius * 16;
      camera.position
        .copy(sphere.center)
        .addScaledVector(new THREE.Vector3(0.48, 0.34, 1.0).normalize(), radius * 2.85);
      camera.near = Math.max(0.002, radius * 0.004);
      camera.far = Math.max(100, radius * 50);
      camera.updateProjectionMatrix();
      controls.update();
      draw();
    };

    controls.addEventListener("change", draw);
    const observer = new ResizeObserver(() => {
      const { clientWidth: width, clientHeight: height } = parent;
      if (!width || !height) return;
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height);
      draw();
    });
    observer.observe(parent);
    draw();

    engineRef.current = {
      renderer,
      scene,
      camera,
      controls,
      modelHolder,
      skeletonHolder,
      clayMaterial,
      wireMaterial,
      mixer: null,
      clips: [],
      activeAction: null,
      draw,
      frameCurrent,
      rebuildSkeletonHelper,
      framedKey: null,
    };

    return () => {
      const cur = engineRef.current;
      if (cur?.mixer) cur.mixer.stopAllAction();
      engineRef.current = null;
      observer.disconnect();
      controls.removeEventListener("change", draw);
      controls.dispose();
      const shared = new Set<THREE.Material>([clayMaterial, wireMaterial]);
      disposeObjectTree(skeletonHolder);
      disposeObjectTree(modelHolder, shared);
      clayMaterial.dispose();
      wireMaterial.dispose();
      grid.geometry.dispose();
      (grid.material as THREE.Material).dispose();
      environment.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, []);

  // Off-screen GLB parse + atomic camera-preserving hot-swap + Skeleton/Animation setup
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng) return;
    if (!buffer && !data) {
      if (eng.mixer) {
        eng.mixer.stopAllAction();
        eng.mixer = null;
      }
      eng.clips = [];
      eng.activeAction = null;
      eng.rebuildSkeletonHelper(false);
      const shared = new Set<THREE.Material>([eng.clayMaterial, eng.wireMaterial]);
      while (eng.modelHolder.children.length > 0) {
        const old = eng.modelHolder.children[0]!;
        eng.modelHolder.remove(old);
        disposeObjectTree(old, shared);
      }
      eng.framedKey = null;
      eng.draw();
      return;
    }

    let cancelled = false;
    const loader = new GLTFLoader();
    loader.register(parser => {
      parser.textureLoader = new THREE.TextureLoader(parser.options.manager);
      return { name: "PrismEmbeddedTextures" };
    });

    const load = async () => {
      const rawBuffer = buffer ? buffer.slice(0) : decodeBase64ToArrayBuffer(data!);
      const gltf = await loader.parseAsync(rawBuffer, "");
      const shared = new Set<THREE.Material>([eng.clayMaterial, eng.wireMaterial]);
      if (cancelled || engineRef.current !== eng) {
        disposeObjectTree(gltf.scene, shared);
        return;
      }

      applyShading(gltf.scene, shadingRef.current, eng.clayMaterial, eng.wireMaterial);
      const stats = computeStats(gltf.scene, gltf.animations ?? []);

      if (eng.mixer) {
        eng.mixer.stopAllAction();
        eng.mixer = null;
      }
      eng.activeAction = null;

      // Atomic swap: add new group, then remove & dispose old children
      const previousChildren = [...eng.modelHolder.children];
      eng.modelHolder.add(gltf.scene);
      for (const old of previousChildren) {
        eng.modelHolder.remove(old);
        disposeObjectTree(old, shared);
      }

      eng.clips = gltf.animations ?? [];
      if (eng.clips.length > 0) {
        eng.mixer = new THREE.AnimationMixer(gltf.scene);
        selectAnimationClip(eng, activeAnimRef.current);
      }
      eng.rebuildSkeletonHelper(showSkeletonRef.current);

      setFailed(false);
      onStatsRef.current?.(stats);

      if (eng.framedKey !== sceneKey) {
        eng.framedKey = sceneKey;
        eng.frameCurrent();
      } else {
        eng.draw();
      }
    };

    void load().catch(() => {
      if (!cancelled) setFailed(true);
    });
    return () => {
      cancelled = true;
    };
  }, [buffer, data, sceneKey]);

  // Live shading switch (PBR / Clay / Wireframe) without re-parsing GLB
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng) return;
    applyShading(eng.modelHolder, shading, eng.clayMaterial, eng.wireMaterial);
    eng.draw();
  }, [shading]);

  // Live SkeletonHelper overlay toggle
  useEffect(() => {
    engineRef.current?.rebuildSkeletonHelper(showSkeleton);
  }, [showSkeleton]);

  // Switch active animation clip on demand (static pose frame 0 when paused!)
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng || !eng.mixer) return;
    selectAnimationClip(eng, activeAnimation);
  }, [activeAnimation]);

  // Explicit camera reset trigger
  useEffect(() => {
    if (!resetCameraTick) return;
    engineRef.current?.frameCurrent();
  }, [resetCameraTick]);

  // Activity-gated loop: ZERO requestAnimationFrame unless turntable OR rig animationPlaying is active!
  useEffect(() => {
    const eng = engineRef.current;
    const animActive = Boolean(animationPlaying && eng?.mixer && eng.clips.length > 0);
    if (!eng || viewMode === "render" || (!turntable && !animActive)) return;
    let rafId = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - lastTs) / 1000);
      lastTs = now;
      if (turntable) {
        const offset = eng.camera.position.clone().sub(eng.controls.target);
        offset.applyAxisAngle(new THREE.Vector3(0, 1, 0), dt * 0.45);
        eng.camera.position.copy(eng.controls.target).add(offset);
        eng.controls.update();
      }
      if (animActive && eng.mixer) {
        eng.mixer.update(dt);
      }
      eng.draw();
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [turntable, animationPlaying, activeAnimation, viewMode]);

  if (failed) {
    return <div className="prism-studio-viewport-fallback" role="alert">{t("3D preview unavailable")}</div>;
  }

  const showRenderFull = viewMode === "render" && Boolean(renderUrl);
  const showSplit = viewMode === "split" && Boolean(renderUrl);

  return (
    <div className="prism-studio-viewport-shell">
      <div
        className="prism-studio-viewport"
        ref={host}
        aria-label={t("Interactive 3D")}
        style={showRenderFull ? { visibility: "hidden" } : undefined}
      />
      {showRenderFull && renderUrl && (
        <img className="prism-studio-render-layer" src={renderUrl} alt={t("Final render")} />
      )}
      {showSplit && renderUrl && (
        <>
          <img
            className="prism-studio-render-layer prism-studio-split-img"
            src={renderUrl}
            alt={t("Final render")}
            style={{ clipPath: `inset(0 0 0 ${splitPct}%)` }}
          />
          <div className="prism-studio-split-divider" style={{ left: `${splitPct}%` }} aria-hidden="true" />
          <input
            type="range"
            className="prism-studio-split-slider"
            min={5}
            max={95}
            value={splitPct}
            aria-label={t("Compare 3D viewport and final render")}
            onChange={e => setSplitPct(Number(e.target.value))}
          />
        </>
      )}
    </div>
  );
}
