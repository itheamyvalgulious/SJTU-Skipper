import * as THREE from 'three';
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js';
import { ShaderPass } from 'three/examples/jsm/postprocessing/ShaderPass.js';

export const LOGICAL_WIDTH = 1920;
export const LOGICAL_HEIGHT = 1080;

export interface FrameInfo {
  readonly dt: number;
  readonly time: number;
  readonly frame: number;
}

export type FrameCallback = (info: FrameInfo) => void;

export interface StageOptions {
  canvas: HTMLCanvasElement;
  /** devicePixelRatio 上限（Intel 核显预算，默认 1.5） */
  pixelRatioCap?: number;
  /** 阴影贴图总开关（默认关；全场景最多一盏带阴影的灯 + 1024 贴图） */
  shadows?: boolean;
  clearColor?: THREE.ColorRepresentation;
}

export interface PostFxOptions {
  /** 暗角强度 0..1，默认 0.45 */
  vignette?: number;
  /** 颗粒强度，默认 0.03 */
  grain?: number;
}

/** 暗角 + 轻颗粒（廉价后处理；默认关闭，由步骤按需启用） */
const VignetteGrainShader = {
  name: 'VignetteGrainShader',
  uniforms: {
    tDiffuse: { value: null as THREE.Texture | null },
    uTime: { value: 0 },
    uVignette: { value: 0.45 },
    uGrain: { value: 0.03 },
    uResolution: { value: new THREE.Vector2(LOGICAL_WIDTH, LOGICAL_HEIGHT) },
  },
  vertexShader: /* glsl */ `
    varying vec2 vUv;
    void main() {
      vUv = uv;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    }
  `,
  fragmentShader: /* glsl */ `
    uniform sampler2D tDiffuse;
    uniform float uTime;
    uniform float uVignette;
    uniform float uGrain;
    uniform vec2 uResolution;
    varying vec2 vUv;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }

    void main() {
      vec4 color = texture2D(tDiffuse, vUv);
      vec2 d = vUv - 0.5;
      float mask = 1.0 - smoothstep(0.35, 0.9, length(d));
      color.rgb *= mix(1.0 - uVignette, 1.0, mask);
      float g = hash(vUv * uResolution + vec2(fract(uTime) * 133.0, fract(uTime * 1.7) * 217.0)) - 0.5;
      color.rgb += g * uGrain;
      gl_FragColor = color;
    }
  `,
};

/**
 * 唯一 WebGLRenderer 持有者。
 * - ACES tone mapping + sRGB 输出 + pixelRatio 上限 1.5；
 * - 逻辑画布固定 1920×1080，CSS 尺寸 100%，由 scaling.ts 缩放；
 * - 每帧回调 onFrame(cb(dt, t, frame))；
 * - 可选 EffectComposer 轻后处理（暗角 + 颗粒）。
 */
export class Stage {
  readonly renderer: THREE.WebGLRenderer;
  readonly canvas: HTMLCanvasElement;
  readonly pixelRatioCap: number;

  private scene: THREE.Scene | null = null;
  private camera: THREE.Camera | null = null;
  private readonly callbacks = new Set<FrameCallback>();
  private readonly clock = new THREE.Clock();
  private rafHandle = 0;
  private frameCount = 0;
  private fpsSmooth = 0;
  private composer: EffectComposer | null = null;
  private renderPass: RenderPass | null = null;
  private vignettePass: ShaderPass | null = null;
  private postFxOn = false;
  private disposed = false;

  constructor(options: StageOptions) {
    this.canvas = options.canvas;
    this.pixelRatioCap = options.pixelRatioCap ?? 1.5;

    this.renderer = new THREE.WebGLRenderer({
      canvas: options.canvas,
      antialias: true,
      alpha: false,
      powerPreference: 'high-performance',
    });
    this.renderer.setPixelRatio(this.effectivePixelRatio());
    this.renderer.setSize(LOGICAL_WIDTH, LOGICAL_HEIGHT, false);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.0;
    this.renderer.setClearColor(new THREE.Color(options.clearColor ?? 0x090c10), 1);
    this.renderer.shadowMap.enabled = options.shadows ?? true;
    // three r186 起 PCFSoftShadowMap 已弃用（内核改为 PCF+PCSS 近似），用 PCFShadowMap。
    this.renderer.shadowMap.type = THREE.PCFShadowMap;

    window.addEventListener('resize', this.handleResize);
    this.rafHandle = window.requestAnimationFrame(this.tick);
  }

  /** 平滑后的 FPS（约 1 秒窗口） */
  get fps(): number {
    return this.fpsSmooth;
  }

  get frames(): number {
    return this.frameCount;
  }

  get elapsed(): number {
    return this.clock.elapsedTime;
  }

  get postFxEnabled(): boolean {
    return this.postFxOn;
  }

  get currentScene(): THREE.Scene | null {
    return this.scene;
  }

  get currentCamera(): THREE.Camera | null {
    return this.camera;
  }

  get renderInfo(): THREE.WebGLRenderer['info']['render'] {
    return this.renderer.info.render;
  }

  setScene(scene: THREE.Scene | null, camera?: THREE.Camera): void {
    this.scene = scene;
    if (camera) this.camera = camera;
    this.syncComposerRefs();
  }

  setCamera(camera: THREE.Camera): void {
    this.camera = camera;
    this.syncComposerRefs();
  }

  /** 注册每帧回调；返回取消函数。 */
  onFrame(cb: FrameCallback): () => void {
    this.callbacks.add(cb);
    return () => {
      this.callbacks.delete(cb);
    };
  }

  /** 开关轻后处理（暗角 + 颗粒）。默认关闭。 */
  setPostFx(enabled: boolean, options: PostFxOptions = {}): void {
    this.postFxOn = enabled;
    if (!enabled) return;
    this.ensureComposer();
    if (this.vignettePass) {
      if (options.vignette !== undefined) {
        this.vignettePass.uniforms.uVignette.value = options.vignette;
      }
      if (options.grain !== undefined) {
        this.vignettePass.uniforms.uGrain.value = options.grain;
      }
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    window.cancelAnimationFrame(this.rafHandle);
    window.removeEventListener('resize', this.handleResize);
    this.callbacks.clear();
    this.composer?.dispose();
    this.renderer.dispose();
  }

  private effectivePixelRatio(): number {
    return Math.min(window.devicePixelRatio || 1, this.pixelRatioCap);
  }

  private ensureComposer(): void {
    if (this.composer) return;
    this.renderPass = new RenderPass(new THREE.Scene(), new THREE.PerspectiveCamera());
    this.vignettePass = new ShaderPass(VignetteGrainShader);
    const composer = new EffectComposer(this.renderer);
    composer.setPixelRatio(this.effectivePixelRatio());
    composer.setSize(LOGICAL_WIDTH, LOGICAL_HEIGHT);
    composer.addPass(this.renderPass);
    composer.addPass(this.vignettePass);
    this.composer = composer;
    this.syncComposerRefs();
  }

  private syncComposerRefs(): void {
    if (!this.renderPass) return;
    if (this.scene) this.renderPass.scene = this.scene;
    if (this.camera) this.renderPass.camera = this.camera;
  }

  /**
   * 同步渲染一帧（不等待 rAF）。用于场景切换的无缝衔接与截图：
   * 先把新场景渲染出来，再让 DOM 层淡出，避免看到旧帧。
   */
  renderNow(): void {
    if (this.disposed || !this.scene || !this.camera) return;
    if (this.postFxOn && this.composer) {
      if (this.vignettePass) this.vignettePass.uniforms.uTime.value = this.clock.elapsedTime;
      this.composer.render(0);
    } else {
      this.renderer.render(this.scene, this.camera);
    }
  }

  private readonly handleResize = (): void => {
    const dpr = this.effectivePixelRatio();
    if (Math.abs(dpr - this.renderer.getPixelRatio()) > 1e-3) {
      this.renderer.setPixelRatio(dpr);
      this.renderer.setSize(LOGICAL_WIDTH, LOGICAL_HEIGHT, false);
      if (this.composer) {
        this.composer.setPixelRatio(dpr);
        this.composer.setSize(LOGICAL_WIDTH, LOGICAL_HEIGHT);
      }
    }
  };

  private readonly tick = (): void => {
    if (this.disposed) return;
    this.rafHandle = window.requestAnimationFrame(this.tick);

    const dt = Math.min(this.clock.getDelta(), 0.1);
    const time = this.clock.elapsedTime;
    this.frameCount += 1;
    if (dt > 0) this.fpsSmooth += (1 / dt - this.fpsSmooth) * 0.06;

    const info: FrameInfo = { dt, time, frame: this.frameCount };
    for (const cb of this.callbacks) {
      try {
        cb(info);
      } catch (err) {
        console.error('[stage] 每帧回调异常:', err);
      }
    }

    if (this.postFxOn && this.composer && this.scene && this.camera) {
      if (this.vignettePass) this.vignettePass.uniforms.uTime.value = time;
      this.composer.render(dt);
    } else if (this.scene && this.camera) {
      this.renderer.render(this.scene, this.camera);
    }
    // scene === null：不渲染（DOM 步骤释放 GPU；canvas 保留最后一帧内容）。
  };
}
