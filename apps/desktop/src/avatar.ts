import {
  AmbientLight, Box3, DirectionalLight, PerspectiveCamera, Scene, Vector3, WebGLRenderer,
} from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';

export interface AvatarAdapter {
  dispose(): void;
}

export function validateVrm(buffer: ArrayBuffer): void {
  if (buffer.byteLength < 20) throw new Error('Tệp VRM không hợp lệ.');
  const header = new DataView(buffer);
  const size = header.getUint32(12, true);
  if (header.getUint32(0, true) !== 0x46546c67 || header.getUint32(4, true) !== 2
      || header.getUint32(8, true) !== buffer.byteLength
      || header.getUint32(16, true) !== 0x4e4f534a || size > buffer.byteLength - 20) {
    throw new Error('Tệp VRM cần dùng định dạng GLB 2.');
  }
  const document = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, size))) as {
    buffers?: Array<{ uri?: string }>;
    images?: Array<{ uri?: string }>;
  };
  for (const resource of [...(document.buffers ?? []), ...(document.images ?? [])]) {
    if (resource.uri !== undefined && !resource.uri.startsWith('data:')) {
      throw new Error('Chọn tệp VRM có tài nguyên tích hợp.');
    }
  }
}

export function imageAvatar(file: File, host: HTMLElement): AvatarAdapter {
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
    throw new Error('Chọn ảnh PNG, JPEG hoặc WebP.');
  }
  const source = URL.createObjectURL(file);
  const image = new Image();
  image.alt = 'Avatar đã chọn';
  image.src = source;
  host.replaceChildren(image);
  return { dispose: () => { image.remove(); URL.revokeObjectURL(source); } };
}

export async function vrmAvatar(file: File, host: HTMLElement): Promise<AvatarAdapter> {
  const buffer = await file.arrayBuffer();
  validateVrm(buffer);
  const loader = new GLTFLoader().register(parser => new VRMLoaderPlugin(parser));
  const model = await loader.parseAsync(buffer, '');
  const vrm = model.userData.vrm;
  if (!vrm) {
    VRMUtils.deepDispose(model.scene);
    throw new Error('Không tìm thấy nhân vật VRM trong tệp.');
  }

  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({ alpha: true, antialias: true });
  } catch (error) {
    VRMUtils.deepDispose(vrm.scene);
    throw error;
  }
  VRMUtils.rotateVRM0(vrm);
  const scene = new Scene();
  const camera = new PerspectiveCamera(30, 1, 0.01, 100);
  const bounds = new Box3().setFromObject(vrm.scene);
  const center = bounds.getCenter(new Vector3());
  const height = bounds.getSize(new Vector3()).y || 1.5;
  camera.position.set(center.x, center.y + height * 0.13, center.z + height * 2.4);
  camera.lookAt(center.x, center.y + height * 0.13, center.z);
  scene.add(new AmbientLight(0xffffff, 1.7), vrm.scene);
  const lamp = new DirectionalLight(0xffffff, 2);
  lamp.position.set(2, 3, 4);
  scene.add(lamp);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  host.replaceChildren(renderer.domElement);
  const resize = new ResizeObserver(() => {
    const width = Math.max(host.clientWidth, 1);
    const height = Math.max(host.clientHeight, 1);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  });
  resize.observe(host);
  let previous = 0;
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  renderer.setAnimationLoop((time: number) => {
    const elapsed = previous ? Math.min((time - previous) / 1000, 0.05) : 0;
    previous = time;
    if (document.hidden || host.offsetParent === null) return;
    const state = host.dataset.state;
    const activity = host.dataset.computerState;
    const attending = state === 'idle' && (activity === 'observing' || activity === 'acting');
    const sway = Math.sin(time / 1850) * (state === 'thinking' ? 0.18 : 0.08);
    vrm.scene.rotation.y = reducedMotion.matches ? 0 : sway + (attending ? 0.10 : 0);
    const boundary = Number(host.dataset.speechBoundary);
    const recentBoundary = Number.isFinite(boundary) && performance.now() - boundary < 110;
    const mouth = state === 'speaking' ? (recentBoundary ? 0.48 : 0.10 + Math.abs(Math.sin(time / 87)) * 0.20) : 0;
    vrm.expressionManager?.setValue('aa', mouth);
    vrm.update(elapsed);
    renderer.render(scene, camera);
  });
  return {
    dispose() {
      resize.disconnect();
      renderer.setAnimationLoop(null);
      renderer.domElement.remove();
      renderer.dispose();
      VRMUtils.deepDispose(vrm.scene);
    },
  };
}
