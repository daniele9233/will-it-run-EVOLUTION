import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { t } from "../lib/i18n";

export default function PrismStudioViewport({ data }: { data: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const parent = host.current;
    if (!parent) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch {
      const notify = window.setTimeout(() => setFailed(true), 0);
      return () => window.clearTimeout(notify);
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x182122);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    parent.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, .01, 1000);
    const controls = new OrbitControls(camera, renderer.domElement);
    const generator = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    const environment = generator.fromScene(room, .04);
    scene.environment = environment.texture;
    room.dispose();
    generator.dispose();
    const draw = () => renderer.render(scene, camera);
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
    let disposed = false;

    function disposeModel(object: THREE.Object3D) {
      const materials = new Set<THREE.Material>();
      const textures = new Set<THREE.Texture>();
      object.traverse(node => {
        if (!(node instanceof THREE.Mesh)) return;
        node.geometry.dispose();
        const slots = Array.isArray(node.material) ? node.material : [node.material];
        slots.forEach(material => materials.add(material));
      });
      materials.forEach(material => {
        Object.values(material).forEach(value => { if (value instanceof THREE.Texture) textures.add(value); });
        material.dispose();
      });
      textures.forEach(texture => texture.dispose());
    }

    const loader = new GLTFLoader();
    // The local GLB is parsed from bytes. Embedded textures use image elements under Tauri's img-src policy.
    loader.register(parser => {
      parser.textureLoader = new THREE.TextureLoader(parser.options.manager);
      return { name: "PrismEmbeddedTextures" };
    });
    const load = async () => {
      const binary = atob(data.slice(data.indexOf(",") + 1));
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
      const gltf = await loader.parseAsync(bytes.buffer, "");
      if (disposed) { disposeModel(gltf.scene); return; }
      scene.add(gltf.scene);
      const volume = new THREE.Box3().setFromObject(gltf.scene);
      const sphere = volume.getBoundingSphere(new THREE.Sphere());
      const radius = Math.max(.001, sphere.radius);
      controls.target.copy(sphere.center);
      controls.minDistance = radius * .15;
      controls.maxDistance = radius * 14;
      camera.position.copy(sphere.center).addScaledVector(new THREE.Vector3(.38, .32, 1).normalize(), radius * 3);
      camera.near = radius * .004;
      camera.far = radius * 40;
      camera.updateProjectionMatrix();
      controls.update();
      draw();
    };
    void load().catch(() => { if (!disposed) setFailed(true); });

    return () => {
      disposed = true;
      observer.disconnect();
      controls.removeEventListener("change", draw);
      controls.dispose();
      disposeModel(scene);
      environment.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [data]);

  return failed ? <div role="alert">{t("3D preview unavailable")}</div>
    : <div className="prism-studio-viewport" ref={host} aria-label={t("Interactive 3D")}/>;
}
