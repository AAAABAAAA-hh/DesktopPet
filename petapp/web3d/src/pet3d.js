import {
  AmbientLight,
  AnimationMixer,
  BackSide,
  Box3,
  CanvasTexture,
  Color,
  DirectionalLight,
  DoubleSide,
  Euler,
  Group,
  HemisphereLight,
  LinearFilter,
  LinearMipmapNearestFilter,
  MathUtils,
  Mesh,
  MeshBasicMaterial,
  NoToneMapping,
  Object3D,
  PerspectiveCamera,
  PlaneGeometry,
  PMREMGenerator,
  Quaternion,
  Scene,
  SphereGeometry,
  SRGBColorSpace,
  TextureLoader,
  Vector3,
  WebGLRenderer,
} from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import { VRMAnimationLoaderPlugin } from '@pixiv/three-vrm-animation';
import {
  clamp,
  damp,
  EASE,
  IDLE_MICRO_NAMES,
  PoseSmoother,
  evaluateFramePose,
  lerp,
  smoothstep,
} from './pose_engine.js';
import { applyFeedingIK } from './arm_ik.js';
import { Anime25DMesh } from './anime25d.js';
import { BookPropController } from './book_prop.js';
import { FoodPropController } from './food_prop.js';
import { CoffeePropController, HeadphonePropController } from './props_extra.js';
import { AffectionAccessoriesController } from './accessories3d.js';
import { OutfitController } from './outfit_engine.js';
import { Live2DStageController } from './live2d_stage.js';
import { StagePropsController } from './stage_props.js';
import {
  applyViewportPadding,
  clampBoneRotationYXZ,
  computeCircadianLighting,
  computeRenderQualityProfile,
} from './stage_helpers.js';
import { STATE_MOCAP_MODES, VRMAController } from './vrma_controller.js';

/**
 * Deskling 3D Anime Desktop Pet Renderer (v3.1)
 *
 * Modularized into:
 *   - `pose_engine.js`: zero-GC keyframe tracks & 2nd-order spring smoother
 *   - `arm_ik.js`: VRM 0.x/1.0-safe analytical 2-bone feeding IK
 *   - `mixamo_retarget.js`: scale-accurate Mixamo FBX -> VRM retargeting
 *   - `vrma_controller.js`: deduplicated VRMA/FBX clip loader & clean quaternion slerp
 *   - `anime25d.js`: 2.5D deformable mesh with full GPU disposal
 *   - `food_prop.js`: bite-mask held food prop sprite
 */

const TEXTURE_PROPS = [
  'map',
  'shadeMultiplyTexture',
  'matcapTexture',
  'normalMap',
  'roughnessMap',
  'metalnessMap',
  'emissiveMap',
  'aoMap',
  'alphaMap',
  'bumpMap',
  'specularMap',
  'lightMap',
  'envMap',
];

const ONESHOT_HAPPY_SET = new Set([
  'wave',
  'dance',
  'jump',
  'shy',
  'bow',
  'equip_headwear',
  'equip_eyewear',
  'equip_aura',
  'heart_pose',
  'spin_twirl',
  'cheer_victory',
  'starlight_encore',
  'change_outfit',
  'eat_rice',
  'deep_think',
  'fish_slacking',
]);
const ACTIVE_MODES = new Set(['walk', 'drag', 'fall', 'eat', 'rage']);

function disposeMaterial(mat) {
  if (!mat) return;
  for (const prop of TEXTURE_PROPS) {
    const tex = mat[prop];
    if (tex && typeof tex.dispose === 'function') {
      tex.dispose();
    }
  }
  if (typeof mat.dispose === 'function') {
    mat.dispose();
  }
}

function disposeObject3D(root) {
  if (!root) return;
  root.traverse((obj) => {
    if (obj.geometry && typeof obj.geometry.dispose === 'function') {
      obj.geometry.dispose();
    }
    if (obj.material) {
      if (Array.isArray(obj.material)) {
        for (const m of obj.material) disposeMaterial(m);
      } else {
        disposeMaterial(obj.material);
      }
    }
  });
}

// Module-level scratch vectors to eliminate per-frame allocations
const _pL = new Vector3();
const _pR = new Vector3();
const _boxTmp = new Box3();
const _sizeTmp = new Vector3();
const _centerTmp = new Vector3();
const _springForce = new Vector3();
const _springTarget = new Vector3();
const _addEuler = new Euler(0, 0, 0, 'YXZ');
const _addQuat = new Quaternion();
const _invQuat = new Quaternion();
const _rimTint = new Color(0xefe4d8);

const FINGER_NAMES = ['Index', 'Middle', 'Ring', 'Little'];
const FINGER_CASCADE = [0.75, 1.0, 1.22, 1.42];
const VOWEL_KEYS = ['aa', 'ih', 'ou', 'ee'];

class DesklingStage3D {
  constructor() {
    this.canvas = document.getElementById('stage');
    this.renderer = this._createWebGLRenderer();
    if (!this.renderer) {
      throw new Error('WebGL context unavailable on this system');
    }
    this._isSoftwareRenderer = this._detectSoftwareRenderer();
    this._qualityMode = 'auto';
    this._petCount = 1;
    this._qualityProfile = computeRenderQualityProfile('auto', {
      devicePixelRatio: window.devicePixelRatio || 1,
      petCount: 1,
      isSoftwareRenderer: this._isSoftwareRenderer,
    });
    this._contextLost = false;
    this._bindWebGLContextEvents();
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(this._qualityProfile.pixelRatio);
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = NoToneMapping;

    this.scene = new Scene();
    this._studioEnvTarget = this._buildStudioEnvironment();
    if (this._studioEnvTarget) {
      this.scene.environment = this._studioEnvTarget.texture;
    }
    this.camera = new PerspectiveCamera(26, 1, 0.1, 40);
    this.camera.position.set(0, 0.80, 3.55);
    this.camera.lookAt(0, 0.72, 0);
    this.viewPad = { left: 0, top: 0, right: 0, bottom: 0 };

    // Warm collector-figurine 3-point softbox lighting (gentle sculptural shading, controlled speculars)
    this.keyLight = new DirectionalLight(0xfff3e4, 1.00);
    this.keyLight.position.set(1.65, 2.55, 2.40);
    this.scene.add(this.keyLight);

    this.hemiLight = new HemisphereLight(0xf6f0e8, 0xdccac0, 0.56);
    this.scene.add(this.hemiLight);

    this.rimLight = new DirectionalLight(0xf0e6da, 0.42);
    this.rimLight.position.set(-1.75, 1.85, -2.10);
    this.scene.add(this.rimLight);

    this.ambientLight = new AmbientLight(0xfff6ec, 0.18);
    this.scene.add(this.ambientLight);

    this._circadianOverrideHour = null;
    this._circadian = computeCircadianLighting(12);
    this._lastCircadianTime = -999;
    this._applyCircadianLighting(true);

    this.loader = new GLTFLoader();
    this.loader.register((parser) => new VRMLoaderPlugin(parser));
    this.loader.register((parser) => new VRMAnimationLoaderPlugin(parser));
    this.texLoader = new TextureLoader();

    // Soft radial cast shadow + crisp dual foot contact AO shadows
    this.shadowMesh = this._createContactShadow(0.92, 0.48, 0.56);
    this.scene.add(this.shadowMesh);
    this.lFootShadow = this._createContactShadow(0.24, 0.28, 0.78);
    this.rFootShadow = this._createContactShadow(0.24, 0.28, 0.78);
    this.lFootShadow.position.y = 0.006;
    this.rFootShadow.position.y = 0.006;
    this.scene.add(this.lFootShadow);
    this.scene.add(this.rFootShadow);
    this.shadowOpacity = 0.52;
    this.soleOffset = 0.07;
    this.groundOffset = 0;

    this.loadGen = 0;
    this.vrm = null;
    this.glbRoot = null;
    this.glbBones = null;
    this.glbIsVolumetric = false;
    this.quadParts = null;
    this.quadIsBipedBird = false;
    this.autoRigBones = null;
    this.autoRigIsBiped = false;
    this.glbHasClip = false;
    this.glbClips = null;
    this.glbActiveAction = null;
    this.glbActiveClipName = '';
    this.glbIsAnimalTemplate = false;
    this.glbMixer = null;
    this.anime25d = null;

    this.vrma = new VRMAController(this.loader);
    this.stageProps = new StagePropsController(this.scene, this.loader);
    this.foodProp = new FoodPropController(this.scene);
    this.bookProp = new BookPropController(this.scene);
    this.headphoneProp = new HeadphonePropController(this.scene);
    this.coffeeProp = new CoffeePropController(this.scene);
    this.accessories3d = new AffectionAccessoriesController(this.scene, this.loader);
    this.outfitController = new OutfitController(this.scene, {
      onOutfitChanged: ({ hatHidden, equipProp, propSlot }) => {
        if (this.accessories3d) {
          this.accessories3d.setHatHidden(hatHidden);
          this.accessories3d.setOutfitProp(equipProp, propSlot);
        }
      },
    });
    this.live2d = new Live2DStageController(document.getElementById('live2d-stage'));
    this.nextIdleVariation = 16.0;

    this.performName = '';
    this.performTime = 0;
    this.performDuration = 0;

    this.hangPivot = new Group();
    this.hangPivot.position.set(0, 1.38, 0);
    this.scene.add(this.hangPivot);

    this.modelRoot = new Group();
    this.modelRoot.position.set(0, -1.38, 0);
    this.hangPivot.add(this.modelRoot);

    this.hangAngle = 0;
    this.hangVel = 0;

    this.lookTarget = new Object3D();
    this.lookTarget.position.set(0, 1.38, 2.6);
    this.scene.add(this.lookTarget);

    this.signs = {
      lShoulderUpZ: 1,
      rShoulderUpZ: -1,
      lArmDownZ: -1,
      rArmDownZ: 1,
      lArmFwdX: -1,
      rArmFwdX: -1,
      lArmHorizY: -1,
      rArmHorizY: 1,
      lElbowInY: -1,
      rElbowInY: 1,
      lThighFwdX: -1,
      rThighFwdX: -1,
      lThighOutZ: 1,
      rThighOutZ: -1,
      lKneeBackX: 1,
      rKneeBackX: 1,
      lFootDownX: 1,
      rFootDownX: 1,
      spineFwdX: 1,
      spineRollZ: 1,
    };

    this.state = {
      mode: 'idle',
      expression: 'normal',
      lookX: 0,
      lookY: 0,
      vx: 0,
      vy: 0,
      direction: 1,
      tapScaleX: 1,
      tapScaleY: 1,
      patIntensity: 0,
      landSquash: 0,
      foodUrl: '',
      foodId: '',
      eatProgress: 0,
      foodSpicy: false,
      speaking: false,
      speakSeed: 0,
      voiceEnergy: 0,
      headTrackGain: 1.0,
      spineSwayGain: 1.0,
      windStrength: 1.0,
      affectionAccessories: [],
      voiceAa: 0,
      voiceIh: 0,
      voiceOu: 0,
      voiceEe: 0,
      musicActive: false,
      musicEnergy: 0,
      musicBeat: 0,
      perched: false,
      petHeight: 216,
      interactionZone: '',
      interactionPulse: 0,
      interactionSide: 1,
      idleTempo: 1.0,
      gazeBiasX: 0.0,
      gazeBiasY: 0.0,
      blinkInterval: 3.2,
      microInterval: 9.0,
    };

    this.poseSmoother = new PoseSmoother();
    this.lookX = 0;
    this.lookY = 0;
    this.patIntensity = 0;
    this.interactionPulse = 0;
    this.walkPhase = 0;
    this.walkAmp = 0;
    this.lastMode = 'idle';
    this.modeElapsed = 0;
    this.fingerCurl = 0.24;
    this._springBoneRest = [];
    this._vrmTailBones = [];
    this._vrmTailState = { amp: 0.16, speed: 2.6, lift: 0.02, phase: 0.0 };
    this._lastNeckAdd = new Quaternion();
    this._lastHeadAdd = new Quaternion();

    // Smooth model load / switch fade-in (eliminates initial T-pose or pop-in flash)
    this.fadeAlpha = 0;
    this._fadeActive = false;
    this._fadeDelayFrames = 0;
    if (this.canvas) {
      this.canvas.style.opacity = '0';
    }

    // Procedural idle micro-action scheduler
    this.idleMicroName = '';
    this.idleMicroTime = 0;
    this.idleMicroDuration = 0;
    this.nextIdleMicro = 6.5 + Math.random() * 4.5;

    this.lastNow = performance.now();
    this.paused = false;
    this.rafId = 0;
    this.throttleTimer = 0;
    this.elapsed = 0;
    this.nextBlink = 2.6;
    this.blinkTimer = 0;
    this.blinking = false;
    this._pendingDoubleBlink = false;
    this._vrmExpressions = {};
    this._lipVowels = { aa: 0, ih: 0, ou: 0, ee: 0 };
    this._animFrame = {};

    this._onResize();
    window.addEventListener('resize', () => this._onResize());
    document.addEventListener('visibilitychange', () => {
      this.setPaused(Boolean(document.hidden));
    });
    this._scheduleNextFrame(0);
  }

  _createWebGLRenderer() {
    const configs = [
      {
        canvas: this.canvas,
        alpha: true,
        antialias: true,
        preserveDrawingBuffer: false,
        powerPreference: 'default',
      },
      {
        canvas: this.canvas,
        alpha: true,
        antialias: false,
        preserveDrawingBuffer: false,
        powerPreference: 'low-power',
      },
    ];
    let lastErr = null;
    for (const opts of configs) {
      try {
        return new WebGLRenderer(opts);
      } catch (err) {
        lastErr = err;
      }
    }
    console.error('WebGLRenderer creation failed:', lastErr);
    return null;
  }

  _cancelScheduledFrame() {
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = 0;
    }
    if (this.throttleTimer) {
      clearTimeout(this.throttleTimer);
      this.throttleTimer = 0;
    }
  }

  _scheduleNextFrame(delayMs) {
    if (this.paused) return;
    if (delayMs > 0) {
      if (!this.throttleTimer && !this.rafId) {
        this.throttleTimer = setTimeout(() => {
          this.throttleTimer = 0;
          if (!this.paused && !this.rafId) {
            this.rafId = requestAnimationFrame(() => this._animate());
          }
        }, delayMs);
      }
    } else if (!this.rafId) {
      if (this.throttleTimer) {
        clearTimeout(this.throttleTimer);
        this.throttleTimer = 0;
      }
      this.rafId = requestAnimationFrame(() => this._animate());
    }
  }

  setPaused(paused) {
    const next = Boolean(paused);
    if (this.paused === next) return;
    this.paused = next;
    if (this.paused) {
      this._cancelScheduledFrame();
    } else {
      this.lastNow = performance.now();
      this._scheduleNextFrame(0);
    }
  }

  _buildStudioEnvironment() {
    // Warm museum-case soft vitrine dome for cohesive satin/metal/eye reflections across all figurines
    try {
      const pmrem = new PMREMGenerator(this.renderer);
      const envScene = new Scene();
      const domeGeo = new SphereGeometry(8, 24, 16);
      const domeCanvas = document.createElement('canvas');
      domeCanvas.width = 64;
      domeCanvas.height = 64;
      const ctx = domeCanvas.getContext('2d');
      if (ctx) {
        const grad = ctx.createLinearGradient(0, 0, 0, 64);
        grad.addColorStop(0.0, '#f3ece4');
        grad.addColorStop(0.48, '#fff7ee');
        grad.addColorStop(0.75, '#e8dad0');
        grad.addColorStop(1.0, '#cdbdb5');
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, 64, 64);
      }
      const domeTex = new CanvasTexture(domeCanvas);
      domeTex.colorSpace = SRGBColorSpace;
      const domeMat = new MeshBasicMaterial({ map: domeTex, side: BackSide });
      envScene.add(new Mesh(domeGeo, domeMat));
      const target = pmrem.fromScene(envScene, 0.04);
      domeGeo.dispose();
      domeTex.dispose();
      domeMat.dispose();
      pmrem.dispose();
      return target;
    } catch (_) {
      return null;
    }
  }

  _detectSoftwareRenderer() {
    try {
      const gl = this.renderer?.getContext?.();
      if (!gl) return false;
      const dbg = gl.getExtension('WEBGL_debug_renderer_info');
      const raw = dbg
        ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || '')
        : String(gl.getParameter(gl.RENDERER) || '');
      return /swiftshader|llvmpipe|softpipe|microsoft basic render/i.test(raw);
    } catch (_) {
      return false;
    }
  }

  _bindWebGLContextEvents() {
    if (!this.canvas) return;
    this.canvas.addEventListener(
      'webglcontextlost',
      (ev) => {
        ev.preventDefault();
        this._contextLost = true;
        this._cancelScheduledFrame();
        console.warn('DESKLING_WEBGL_CONTEXT_LOST');
      },
      false
    );
    this.canvas.addEventListener(
      'webglcontextrestored',
      () => {
        this._contextLost = false;
        this._onResize();
        this.lastNow = performance.now();
        if (!this.paused) {
          this._scheduleNextFrame(0);
        }
        console.info('DESKLING_WEBGL_CONTEXT_RESTORED');
      },
      false
    );
  }

  setRenderQuality(mode = 'auto', petCount = null) {
    if (mode !== null && mode !== undefined) {
      this._qualityMode = String(mode || 'auto').toLowerCase();
    }
    if (petCount !== null && petCount !== undefined && Number.isFinite(Number(petCount))) {
      this._petCount = Math.max(1, Math.floor(Number(petCount)));
    }
    this._qualityProfile = computeRenderQualityProfile(this._qualityMode, {
      devicePixelRatio: window.devicePixelRatio || 1,
      petCount: this._petCount,
      isSoftwareRenderer: this._isSoftwareRenderer,
    });
    this._onResize();
  }

  _currentHourFloat() {
    if (this._circadianOverrideHour !== null) {
      return this._circadianOverrideHour;
    }
    const now = new Date();
    return now.getHours() + now.getMinutes() / 60.0;
  }

  _onResize() {
    const w = Math.max(16, window.innerWidth);
    const h = Math.max(16, window.innerHeight);
    this._qualityProfile = computeRenderQualityProfile(this._qualityMode, {
      devicePixelRatio: window.devicePixelRatio || 1,
      petCount: this._petCount,
      isSoftwareRenderer: this._isSoftwareRenderer,
    });
    this.renderer.setPixelRatio(this._qualityProfile.pixelRatio);
    applyViewportPadding(this.camera, w, h, this.viewPad);
    this.renderer.setSize(w, h, false);
    if (this.live2d) {
      this.live2d.resize(w, h, this._qualityProfile.pixelRatio);
    }
  }

  setViewportPadding(pad) {
    if (!pad || typeof pad !== 'object') return;
    this.viewPad = {
      left: Math.max(0, Number(pad.left) || 0),
      top: Math.max(0, Number(pad.top) || 0),
      right: Math.max(0, Number(pad.right) || 0),
      bottom: Math.max(0, Number(pad.bottom) || 0),
    };
    this._onResize();
  }

  setCircadianHour(hour) {
    this._circadianOverrideHour = Number.isFinite(Number(hour)) ? Number(hour) : null;
    this._applyCircadianLighting(true);
  }

  _applyCircadianLighting(force = false) {
    if (!force && this.elapsed - this._lastCircadianTime < 20.0) return;
    this._lastCircadianTime = this.elapsed;
    let hourFloat = this._circadianOverrideHour;
    if (hourFloat === null) {
      const now = new Date();
      hourFloat = now.getHours() + now.getMinutes() / 60.0;
    }
    const lit = computeCircadianLighting(hourFloat, this._circadian);
    this.keyLight.color.copy(lit.keyColor);
    this.keyLight.intensity = lit.keyInt;
    this.hemiLight.color.copy(lit.hemiSky);
    this.hemiLight.groundColor.copy(lit.hemiGround);
    this.hemiLight.intensity = lit.hemiInt;
    this.rimLight.color.copy(lit.rimColor);
    this.rimLight.intensity = lit.rimInt;
    this.ambientLight.color.copy(lit.ambColor);
    this.ambientLight.intensity = lit.ambInt;
    if (this.anime25d && typeof this.anime25d.setAmbientTint === 'function') {
      this.anime25d.setAmbientTint(lit.tint25d);
    }
    if (this.live2d) {
      this.live2d.setCircadianTint(lit.tint25d);
    }
  }

  _resetFadeIn() {
    this.fadeAlpha = 0;
    this._fadeActive = false;
    this._fadeDelayFrames = 0;
    if (this.canvas) {
      this.canvas.style.opacity = '0';
    }
    if (this.live2d && this.live2d.canvas) {
      this.live2d.canvas.style.opacity = '0';
    }
  }

  _beginFadeIn() {
    this.fadeAlpha = 0;
    this._fadeDelayFrames = 2;
    this._fadeActive = true;
    if (this.canvas) {
      this.canvas.style.opacity = '0';
    }
    if (this.live2d && this.live2d.canvas) {
      this.live2d.canvas.style.opacity = '0';
    }
    this._scheduleNextFrame(0);
  }

  _stepFadeIn(dt) {
    if (!this._fadeActive || !this.canvas) return;
    if (this._fadeDelayFrames > 0) {
      this._fadeDelayFrames--;
      this.canvas.style.opacity = '0';
      if (this.live2d && this.live2d.canvas) {
        this.live2d.canvas.style.opacity = '0';
      }
      return;
    }
    this.fadeAlpha = clamp(this.fadeAlpha + dt / 0.36, 0, 1);
    const eased = EASE.outCubic(this.fadeAlpha);
    const opStr = eased >= 0.999 ? '1' : eased.toFixed(3);
    this.canvas.style.opacity = opStr;
    if (this.live2d && this.live2d.canvas) {
      this.live2d.canvas.style.opacity = opStr;
    }
    if (this.fadeAlpha >= 1) {
      this._fadeActive = false;
    }
  }

  _createContactShadow(w = 0.90, h = 0.46, coreAlpha = 0.60) {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 256;
    const ctx = c.getContext('2d');
    // Warm dark-umber grounded figurine contact shadow (never cold grey/muddy black)
    const g = ctx.createRadialGradient(128, 128, 8, 128, 128, 120);
    g.addColorStop(0.0, `rgba(34, 24, 22, ${coreAlpha})`);
    g.addColorStop(0.38, `rgba(38, 28, 26, ${coreAlpha * 0.58})`);
    g.addColorStop(0.72, `rgba(42, 32, 30, ${coreAlpha * 0.20})`);
    g.addColorStop(1.0, 'rgba(42, 32, 30, 0.0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 256, 256);
    const tex = new CanvasTexture(c);
    const mat = new MeshBasicMaterial({
      map: tex,
      transparent: true,
      depthWrite: false,
      opacity: 0.58,
    });
    const mesh = new Mesh(new PlaneGeometry(w, h), mat);
    mesh.rotation.x = -Math.PI / 2;
    mesh.position.set(0, 0.004, 0);
    return mesh;
  }

  clearModel() {
    this.loadGen++;
    this.vrma.detach();

    if (this.glbMixer) {
      this.glbMixer.stopAllAction();
      if (this.glbRoot) {
        this.glbMixer.uncacheRoot(this.glbRoot);
      }
      this.glbMixer = null;
    }

    if (this.vrm) {
      try {
        VRMUtils.deepDispose(this.vrm.scene);
      } catch (e) {
        console.warn('VRM deepDispose warning:', e);
        disposeObject3D(this.vrm.scene);
      }
      this.vrm = null;
    }
    if (this.glbRoot) {
      disposeObject3D(this.glbRoot);
      this.glbRoot = null;
    }
    if (this.anime25d) {
      this.anime25d.dispose();
      this.anime25d = null;
    }
    if (this.live2d) {
      this.live2d.clear();
    }

    while (this.modelRoot.children.length > 0) {
      this.modelRoot.remove(this.modelRoot.children[0]);
    }

    this.foodProp.hide();
    this.bookProp.hide();
    if (this.accessories3d) {
      this.accessories3d.resetCalibration();
    }
    if (this.outfitController) {
      this.outfitController.detach();
    }
    this._resetFadeIn();
    this.walkPhase = 0;
    this.walkAmp = 0;
    this._lastNeckAdd.identity();
    this._lastHeadAdd.identity();
    this.glbBones = null;
    this.glbIsVolumetric = false;
    this.quadParts = null;
    this.quadIsBipedBird = false;
    this.autoRigBones = null;
    this.autoRigIsBiped = false;
    this.glbHasClip = false;
    this.glbClips = null;
    this.glbActiveAction = null;
    this.glbActiveClipName = '';
    this.glbIsAnimalTemplate = false;
    this.performName = '';
    this.performTime = 0;
    this.performDuration = 0;
    this.idleMicroName = '';
    this.idleMicroTime = 0;
    this.idleMicroDuration = 0;
    this._vrmExpressions = {};
    this._springBoneRest = [];
    this._vrmTailBones = [];
    this._lastNeckAdd = new Quaternion();
    this._lastHeadAdd = new Quaternion();
    this.fingerCurl = 0.24;

    // Reset all scene/root transforms cleanly between models
    this.hangPivot.rotation.set(0, 0, 0);
    this.modelRoot.position.set(0, -1.38, 0);
    this.modelRoot.rotation.set(0, 0, 0);
    this.modelRoot.scale.set(1, 1, 1);
    this.shadowMesh.visible = true;
    this.shadowMesh.position.set(0, 0.004, 0);
    this.shadowMesh.scale.set(1, 1, 1);
    this.lFootShadow.visible = false;
    this.rFootShadow.visible = false;
    this.hangAngle = 0;
    this.hangVel = 0;
    this.groundOffset = 0;
    this.poseSmoother.reset();
  }

  setIdleVRMA(url) {
    return this.vrma.setIdleVRMA(url);
  }

  setVRMALibrary(map) {
    this.vrma.setVRMALibrary(map);
  }

  setCharacterProps(map) {
    if (this.stageProps) {
      this.stageProps.setPropsMap(map);
    }
  }

  setAccessoryAssets(map) {
    if (this.accessories3d) {
      this.accessories3d.setAccessoryUrls(map);
    }
  }

  setAccessoryCatalog(items) {
    if (this.accessories3d) {
      this.accessories3d.setAccessoryCatalog(items);
    }
  }

  setOutfit(spec, animate = false) {
    if (this.outfitController) {
      this.outfitController.setOutfit(spec, { animate: Boolean(animate) });
      if (animate) {
        this._scheduleNextFrame(0);
      }
    }
  }

  reloadVRMALibrary(idleUrl, map) {
    return this.vrma.reloadLibrary(idleUrl, map);
  }

  playVRMA(url, loop = false) {
    return this.vrma.playVRMA(url, loop);
  }

  triggerAction(name, duration = 2.6) {
    if (!name) {
      this.performName = '';
      this.performTime = 0;
      this.performDuration = 0;
      this.vrma.stopOneshot();
      return;
    }
    const key = String(name);
    const dur = Math.max(1.2, Number(duration) || 2.8);
    this._actionCounts = this._actionCounts || {};
    const prevCount = this._actionCounts[key] || 0;
    this._actionCounts[key] = prevCount + 1;
    this.performVariant = prevCount % 3;
    if (this.vrm && this.vrma.hasAvailableClip(key)) {
      this.performName = '';
      this.performTime = 0;
      this.performDuration = 0;
      const gen = this.loadGen;
      this.vrma.startClip(key, dur, false).then((ok) => {
        if (!ok && this.vrm && gen === this.loadGen) {
          this.performName = key;
          this.performTime = 0;
          this.performDuration = dur;
        }
      });
      return;
    }
    this.performName = key;
    this.performTime = 0;
    this.performDuration = dur;
    if (this.live2d && this.live2d.active) {
      this.live2d.triggerAction(key);
    }
  }

  async loadLive2D(model3Url, opts = {}) {
    this.clearModel();
    const gen = this.loadGen;
    try {
      const ok = await this.live2d.load(model3Url, {
        cubismCoreUrl: opts?.cubismCoreUrl || '',
      });
      if (gen !== this.loadGen) return false;
      if (ok) {
        this._onResize();
        this._applyCircadianLighting(true);
        this._beginFadeIn();
        return true;
      }
    } catch (err) {
      console.warn('Live2D Cubism load fell back to Anime25D:', err);
    }
    if (gen !== this.loadGen) return false;
    if (opts?.fallbackImageUrl) {
      await this.loadAnime25D(opts.fallbackImageUrl, null);
      if (this.live2d) this.live2d.mode = 'fallback';
      return true;
    }
    return false;
  }

  dispose() {
    this.setPaused(true);
    this.clearModel();
    if (this.live2d) this.live2d.dispose();
    if (this.accessories3d) this.accessories3d.dispose();
    if (this.outfitController) this.outfitController.dispose();
    if (this.headphoneProp) this.headphoneProp.dispose();
    if (this.coffeeProp) this.coffeeProp.dispose();
    if (this.bookProp && typeof this.bookProp.dispose === 'function') this.bookProp.dispose();
    if (this.foodProp && typeof this.foodProp.dispose === 'function') this.foodProp.dispose();
    if (this.stageProps && typeof this.stageProps.dispose === 'function') this.stageProps.dispose();
    if (this._studioEnvTarget) {
      this._studioEnvTarget.dispose();
      this._studioEnvTarget = null;
    }
    if (this.renderer) {
      this.renderer.dispose();
    }
  }

  async loadGLB(url) {
    this.clearModel();
    const gen = this.loadGen;
    return new Promise((resolve, reject) => {
      this.loader.load(
        url,
        (gltf) => {
          const root = gltf.scene;
          if (!root) {
            reject(new Error('Empty GLB scene'));
            return;
          }
          if (gen !== this.loadGen) {
            disposeObject3D(root);
            resolve(false);
            return;
          }
          root.updateMatrixWorld(true);
          _boxTmp.setFromObject(root);
          _boxTmp.getSize(_sizeTmp);
          const maxDim = Math.max(0.1, _sizeTmp.y, _sizeTmp.x * 0.9, _sizeTmp.z * 0.9);
          const scale = 1.48 / maxDim;
          root.scale.setScalar(scale);
          root.updateMatrixWorld(true);
          _boxTmp.setFromObject(root);
          _boxTmp.getCenter(_centerTmp);
          root.position.x -= _centerTmp.x;
          root.position.z -= _centerTmp.z;
          root.position.y -= _boxTmp.min.y;

          this.modelRoot.add(root);
          root.traverse((obj) => {
            if (obj.isMesh) obj.frustumCulled = false;
          });
          this._enhanceMaterials(root);
          this.glbRoot = root;
          this.glbHasClip = Boolean(gltf.animations && gltf.animations.length > 0);
          if (this.glbHasClip) {
            this.glbMixer = new AnimationMixer(root);
            this.glbClips = {};
            for (const clip of gltf.animations) {
              const rawName = String(clip.name || '');
              const shortName = rawName.includes('|') ? rawName.split('|').pop() : rawName;
              const key = shortName.trim().toLowerCase();
              if (key && !this.glbClips[key]) {
                this.glbClips[key] = this.glbMixer.clipAction(clip);
              }
            }
            this.glbIsAnimalTemplate = Boolean(
              this.glbClips.idle &&
                (this.glbClips.walk || this.glbClips.gallop || this.glbClips.eating)
            );
            this._selectGLBClip(['idle', 'idle_2', 'walk'], 0.0, 1.0, gltf.animations[0]);
          }
          this.glbBones = this._discoverGLBBones(root);
          this.glbEyeNodes = this._discoverGLBEyeNodes(root);
          this.glbIsVolumetric = Boolean(
            root.getObjectByName('DesklingVolumetricCharacter') ||
              root.getObjectByName('deskling_body_mesh')
          );
          this.quadParts = this._discoverQuadrupedParts(root);
          this.quadIsBipedBird = Boolean(root.getObjectByName('deskling_biped_bird'));
          this.autoRigBones = this._discoverAutoRigBones(root);
          this.autoRigIsBiped = Boolean(root.getObjectByName('deskling_autorig_biped'));
          if (this.quadParts) {
            // Scale cute chibi quadruped to match VRM visual weight with generous ear/tail headroom
            root.scale.multiplyScalar(0.82);
            root.updateMatrixWorld(true);
            _boxTmp.setFromObject(root);
            root.position.y -= _boxTmp.min.y;
            this.camera.position.set(0, 0.72, 3.70);
            this.camera.lookAt(0, 0.56, 0);
          } else if (this.autoRigBones) {
            // Frame high-detail 20k-tri auto-rigged CC0 PBR animal cleanly centered
            root.scale.multiplyScalar(0.88);
            root.updateMatrixWorld(true);
            _boxTmp.setFromObject(root);
            root.position.y -= _boxTmp.min.y;
            this.camera.position.set(0, 0.72, 3.55);
            this.camera.lookAt(0, 0.56, 0);
          } else if (this.glbIsAnimalTemplate) {
            // Frame artist-sculpted CC0 animal nicely centered with full silhouette breathing room
            root.scale.multiplyScalar(0.90);
            root.updateMatrixWorld(true);
            _boxTmp.setFromObject(root);
            root.position.y -= _boxTmp.min.y;
            this.camera.position.set(0, 0.72, 3.60);
            this.camera.lookAt(0, 0.54, 0);
          } else {
            this.camera.position.set(0, 0.80, 3.60);
            this.camera.lookAt(0, 0.74, 0);
          }
          if (this.accessories3d) {
            this.accessories3d.calibrateForGLB(root, {
              isAnimal: this.glbIsAnimalTemplate || Boolean(this.autoRigBones) || Boolean(this.quadParts),
              fallbackHeadBone: this.glbBones?.head?.node || this.autoRigBones?.head?.node || null,
            });
          }
          if (this.outfitController) {
            this.outfitController.attachModel(root, null);
          }
          this._onResize();
          this._beginFadeIn();
          resolve(true);
        },
        undefined,
        (err) => reject(err)
      );
    });
  }

  _discoverGLBBones(root) {
    const bones = {};
    const patterns = {
      hips: [/hips?$/i, /pelvis/i],
      spine: [/spine1?$/i, /torso/i],
      head: [/head$/i],
      leftUpperArm: [/left.*upper.*arm/i, /mixamorig.*leftarm$/i, /upper_arm\.l/i, /arm\.l$/i, /l_upperarm/i],
      rightUpperArm: [/right.*upper.*arm/i, /mixamorig.*rightarm$/i, /upper_arm\.r/i, /arm\.r$/i, /r_upperarm/i],
      leftLowerArm: [/left.*forearm/i, /left.*lower.*arm/i, /forearm\.l/i, /l_forearm/i],
      rightLowerArm: [/right.*forearm/i, /right.*lower.*arm/i, /forearm\.r/i, /r_forearm/i],
      leftUpperLeg: [/left.*up.*leg/i, /left.*thigh/i, /thigh\.l/i, /l_thigh/i],
      rightUpperLeg: [/right.*up.*leg/i, /right.*thigh/i, /thigh\.r/i, /r_thigh/i],
      leftLowerLeg: [/left.*leg$/i, /left.*shin/i, /shin\.l/i, /l_calf/i],
      rightLowerLeg: [/right.*leg$/i, /right.*shin/i, /shin\.r/i, /r_calf/i],
    };
    root.traverse((obj) => {
      if (!obj.isBone || !obj.name) return;
      for (const [key, regexes] of Object.entries(patterns)) {
        if (bones[key]) continue;
        if (regexes.some((re) => re.test(obj.name))) {
          bones[key] = {
            node: obj,
            baseRot: obj.rotation.clone(),
          };
        }
      }
    });
    return Object.keys(bones).length > 0 ? bones : null;
  }

  _discoverQuadrupedParts(root) {
    if (!root || !root.getObjectByName('deskling_quadruped_root')) {
      return null;
    }
    const names = [
      'hips',
      'spine',
      'head',
      'leftEar',
      'rightEar',
      'eyeL',
      'eyeR',
      'eyelidL',
      'eyelidR',
      'jaw',
      'frontLeftLeg',
      'frontRightLeg',
      'backLeftLeg',
      'backRightLeg',
      'tailBase',
      'tailMid',
      'tailTip',
      'blushGeo',
    ];
    const parts = {};
    for (const n of names) {
      const node = root.getObjectByName(n);
      if (node) {
        parts[n] = {
          node,
          basePos: node.position.clone(),
          baseRot: node.rotation.clone(),
          baseScale: node.scale.clone(),
        };
      }
    }
    return parts.hips && parts.head && parts.frontLeftLeg ? parts : null;
  }

  _updateQuadrupedGLB(dt, anim) {
    const p = this.quadParts;
    if (!p) return;
    this.lFootShadow.visible = false;
    this.rFootShadow.visible = false;

    const t = anim.time;
    const mode = anim.mode || 'idle';
    const act = anim.performName || '';
    const pt = anim.performTime || 0;
    const dur = Math.max(0.1, anim.performDuration || 2.4);
    const pr = clamp(pt / dur, 0, 1);
    const env =
      act && anim.performDuration > 0
        ? smoothstep(0.0, 0.14, pr) * (1.0 - smoothstep(0.84, 1.0, pr))
        : 0.0;

    // Target limb, spine, head, ear, tail & facial channels
    let hipsY = 0;
    let spineX = 0;
    let spineZ = 0;
    let headX = -anim.lookY * 0.24;
    let headY = anim.lookX * 0.42;
    let headZ = Math.sin(t * 1.4) * 0.04;
    let flX = 0;
    let flZ = 0;
    let frX = 0;
    let frZ = 0;
    let blX = 0;
    let brX = 0;
    let earPitch = 0;
    let earRollOut = 0;
    let tailSpeed = 2.6;
    let tailAmp = 0.28;
    let tailLift = 0.18;
    let jawOpen = clamp(anim.lipOpen || 0, 0, 1) * 0.42;
    let extraYaw = 0;
    let extraY = 0;

    if (mode === 'walk') {
      const ph = anim.walkPhase || t * 8.0;
      const amp = clamp(anim.walkAmp || 0.85, 0.3, 1.25);
      const s = Math.sin(ph);
      const bounce = Math.abs(Math.cos(ph));
      if (this.quadIsBipedBird) {
        // Adorable penguin / duck waddle + flapping flippers/wings!
        blX = s * 0.55 * amp;
        brX = -s * 0.55 * amp;
        flZ = 0.36 + bounce * 0.36 * amp;
        frZ = -(0.36 + bounce * 0.36 * amp);
        hipsY = bounce * 0.045 * amp;
        spineZ = s * 0.20 * amp;
        headZ -= s * 0.08 * amp;
        tailSpeed = 8.5;
        tailAmp = 0.25;
      } else {
        // Real 4-leg diagonal trot gait driven by velocity-integrated walkPhase
        flX = s * 0.62 * amp;
        brX = s * 0.62 * amp;
        frX = -s * 0.62 * amp;
        blX = -s * 0.62 * amp;
        hipsY = bounce * 0.055 * amp;
        spineX = 0.06;
        spineZ = s * 0.06 * amp;
        headX -= bounce * 0.06;
        tailSpeed = 7.2;
        tailAmp = 0.36;
        tailLift = 0.38;
      }
    } else if (mode === 'sit' || mode === 'study') {
      if (this.quadIsBipedBird) {
        hipsY = -0.04;
        flZ = 0.14;
        frZ = -0.14;
        headX += 0.12;
      } else {
        hipsY = -0.10;
        spineX = -0.34;
        blX = -0.92;
        brX = -0.92;
        flX = 0.22;
        frX = 0.22;
        headX += 0.26;
        tailSpeed = 1.8;
        tailAmp = 0.22;
        tailLift = -0.12;
      }
    } else if (mode === 'sleep') {
      hipsY = this.quadIsBipedBird ? -0.08 : -0.18;
      spineX = 0.12;
      if (this.quadIsBipedBird) {
        flZ = -0.12;
        frZ = 0.12;
      } else {
        flX = -1.12;
        frX = -1.12;
        blX = 1.05;
        brX = 1.05;
      }
      headX = 0.36;
      headZ = 0.24;
      earRollOut = 0.36;
      tailSpeed = 0.8;
      tailAmp = 0.08;
      tailLift = -0.35;
    } else if (mode === 'drag' || mode === 'fall') {
      const kick = Math.sin(t * 14.0);
      if (this.quadIsBipedBird) {
        flZ = 0.65 + kick * 0.45;
        frZ = -(0.65 - kick * 0.45);
        blX = kick * 0.35;
        brX = -kick * 0.35;
      } else {
        flX = -0.35 + kick * 0.42;
        frX = -0.35 - kick * 0.42;
        blX = 0.32 - kick * 0.38;
        brX = 0.32 + kick * 0.38;
      }
      earRollOut = 0.42;
      tailSpeed = 9.0;
      tailAmp = 0.45;
    } else if (mode === 'eat') {
      const chew = Math.max(0, Math.sin(t * 11.5));
      headX = 0.32 + chew * 0.14;
      jawOpen = Math.max(jawOpen, 0.12 + chew * 0.42);
      tailSpeed = 6.5;
      tailAmp = 0.38;
    } else if (mode === 'rage') {
      spineX = -0.18;
      earRollOut = 0.65;
      earPitch = -0.35;
      tailLift = 0.92;
      tailSpeed = 16.0;
      tailAmp = 0.18;
      jawOpen = Math.max(jawOpen, 0.35);
    }

    // Typing companion: 3D Bongo-pet alternating front paws tapping!
    if (anim.typingActive && (mode === 'idle' || mode === 'sit' || mode === 'study') && !act) {
      const k = Math.min(1.0, Math.max((anim.typingCadence || 0) * 1.15, (anim.typingPulse || 0) * 0.85));
      const tap = Math.sin(t * 15.0);
      hipsY = lerp(hipsY, -0.07, k);
      spineX = lerp(spineX, -0.24, k);
      flX = lerp(flX, -0.78 - Math.max(0, tap) * 0.46, k);
      frX = lerp(frX, -0.78 - Math.max(0, -tap) * 0.46, k);
      headX += (anim.typingPulse || 0) * 0.10 * k;
      tailSpeed = 6.0;
    }

    // Music groove: bouncy ears + swaying body + happy paws
    if (anim.musicActive && (anim.musicEnergy || 0) > 0.05 && (mode === 'idle' || mode === 'sit') && !act) {
      const g = Math.min(1.0, (anim.musicEnergy || 0) * 1.15);
      const beat = clamp(anim.musicBeat || 0, 0, 1);
      const sw = Math.sin(t * 5.6);
      spineZ += sw * 0.14 * g;
      headZ -= sw * 0.16 * g;
      hipsY -= beat * 0.045 * g;
      earPitch += beat * 0.25 * g;
      tailSpeed = 7.5;
      tailAmp = 0.48;
    }

    // Screen-edge peek
    if (anim.edgePeek && mode !== 'drag' && mode !== 'fall' && !act) {
      const s = anim.edgePeek > 0 ? 1 : -1;
      extraYaw = -s * 0.48;
      headZ += -s * 0.22;
      if (s < 0) flX = -0.82;
      else frX = -0.82;
    }

    // Performance actions (wave paw, dance, cat-stretch, jump, shy, bow)
    if (act === 'wave') {
      if (this.quadIsBipedBird) {
        flZ = lerp(flZ, 0.85 + Math.sin(pt * 12.0) * 0.35, env);
        frZ = lerp(frZ, -0.25, env);
      } else {
        hipsY = lerp(hipsY, -0.10, env);
        spineX = lerp(spineX, -0.36, env);
        blX = lerp(blX, -0.92, env);
        brX = lerp(brX, -0.92, env);
        frX = lerp(frX, -1.68, env);
        frZ = lerp(frZ, -0.22 + Math.sin(pt * 11.0) * 0.34, env);
      }
      headZ += Math.sin(pt * 5.5) * 0.18 * env;
      tailSpeed = 7.5;
      tailAmp = 0.46;
    } else if (act === 'dance') {
      const sw = Math.sin(pt * 8.4);
      extraYaw = Math.sin(pt * 2.8) * 0.52 * env;
      spineZ += sw * 0.18 * env;
      hipsY += Math.abs(Math.cos(pt * 8.4)) * 0.08 * env;
      if (this.quadIsBipedBird) {
        flZ = lerp(flZ, 0.72 + sw * 0.42, env);
        frZ = lerp(frZ, -(0.72 - sw * 0.42), env);
      } else {
        flX = lerp(flX, -0.65 + sw * 0.48, env);
        frX = lerp(frX, -0.65 - sw * 0.48, env);
        blX = lerp(blX, -sw * 0.35, env);
        brX = lerp(brX, sw * 0.35, env);
      }
      earPitch += Math.abs(sw) * 0.26 * env;
      tailSpeed = 10.0;
      tailAmp = 0.58;
    } else if (act === 'stretch') {
      // Classic feline bow stretch + big yawn!
      spineX = lerp(spineX, 0.42, env);
      hipsY = lerp(hipsY, -0.05, env);
      flX = lerp(flX, -1.08, env);
      frX = lerp(frX, -1.08, env);
      blX = lerp(blX, 0.36, env);
      brX = lerp(brX, 0.36, env);
      headX = lerp(headX, -0.32, env);
      tailLift = lerp(tailLift, 0.95, env);
      jawOpen = Math.max(jawOpen, 0.52 * env);
    } else if (act === 'jump') {
      if (pr < 0.22) {
        hipsY = -0.10 * (pr / 0.22);
      } else if (pr < 0.78) {
        const arc = Math.sin(((pr - 0.22) / 0.56) * Math.PI);
        extraY = arc * 0.34;
        flX = -0.65 * arc;
        frX = -0.65 * arc;
        blX = 0.58 * arc;
        brX = 0.58 * arc;
      }
    } else if (act === 'shy' || act === 'bow') {
      headX += 0.32 * env;
      headZ += Math.sin(pt * 4.0) * 0.16 * env;
      earRollOut += 0.42 * env;
    } else if (act === 'change_outfit' || act === 'spin_twirl') {
      extraYaw = EASE.inOutCubic(pr) * Math.PI * 2.0;
      extraY = Math.sin(pr * Math.PI) * 0.14;
      tailSpeed = 10.0;
      tailAmp = 0.55;
    }

    // Head-pat airplane ears & happy blush
    const pat = clamp(anim.patIntensity || 0, 0, 1);
    if (pat > 0.05) {
      earRollOut += 0.52 * pat;
      headZ += Math.sin(t * 5.2) * 0.14 * pat;
      tailSpeed = 6.8;
    }

    // Apply smooth damped rotations to every articulated node
    const k = 12.0;
    const breath = Math.sin(t * 2.5) * 0.02;
    p.hips.node.position.y = damp(p.hips.node.position.y, p.hips.basePos.y + hipsY + extraY, k, dt);
    p.spine.node.rotation.x = damp(p.spine.node.rotation.x, p.spine.baseRot.x + spineX + breath, k, dt);
    p.spine.node.rotation.z = damp(p.spine.node.rotation.z, p.spine.baseRot.z + spineZ, k, dt);

    p.head.node.rotation.x = damp(p.head.node.rotation.x, p.head.baseRot.x + headX, k, dt);
    p.head.node.rotation.y = damp(p.head.node.rotation.y, p.head.baseRot.y + headY, k, dt);
    p.head.node.rotation.z = damp(p.head.node.rotation.z, p.head.baseRot.z + headZ, k, dt);

    p.frontLeftLeg.node.rotation.x = damp(p.frontLeftLeg.node.rotation.x, p.frontLeftLeg.baseRot.x + flX, k, dt);
    p.frontLeftLeg.node.rotation.z = damp(p.frontLeftLeg.node.rotation.z, p.frontLeftLeg.baseRot.z + flZ, k, dt);
    p.frontRightLeg.node.rotation.x = damp(p.frontRightLeg.node.rotation.x, p.frontRightLeg.baseRot.x + frX, k, dt);
    p.frontRightLeg.node.rotation.z = damp(p.frontRightLeg.node.rotation.z, p.frontRightLeg.baseRot.z + frZ, k, dt);
    if (p.backLeftLeg) {
      p.backLeftLeg.node.rotation.x = damp(p.backLeftLeg.node.rotation.x, p.backLeftLeg.baseRot.x + blX, k, dt);
    }
    if (p.backRightLeg) {
      p.backRightLeg.node.rotation.x = damp(p.backRightLeg.node.rotation.x, p.backRightLeg.baseRot.x + brX, k, dt);
    }

    // Independent ears with occasional cute twitch
    const earTwitch = Math.pow(Math.max(0, Math.sin(t * 0.9) * Math.sin(t * 7.3)), 8) * 0.24;
    if (p.leftEar) {
      p.leftEar.node.rotation.x = damp(p.leftEar.node.rotation.x, p.leftEar.baseRot.x + earPitch, 14, dt);
      p.leftEar.node.rotation.z = damp(p.leftEar.node.rotation.z, p.leftEar.baseRot.z - earRollOut - earTwitch, 14, dt);
    }
    if (p.rightEar) {
      p.rightEar.node.rotation.x = damp(p.rightEar.node.rotation.x, p.rightEar.baseRot.x + earPitch, 14, dt);
      p.rightEar.node.rotation.z = damp(p.rightEar.node.rotation.z, p.rightEar.baseRot.z + earRollOut, 14, dt);
    }

    // 3-segment wave tail
    if (p.tailBase) {
      p.tailBase.node.rotation.x = damp(p.tailBase.node.rotation.x, p.tailBase.baseRot.x + tailLift, 8, dt);
      p.tailBase.node.rotation.y = Math.sin(t * tailSpeed) * tailAmp;
    }
    if (p.tailMid) {
      p.tailMid.node.rotation.y = Math.sin(t * tailSpeed - 0.8) * tailAmp * 1.15;
      p.tailMid.node.rotation.x = 0.16 + Math.cos(t * tailSpeed * 0.5) * 0.10;
    }
    if (p.tailTip) {
      p.tailTip.node.rotation.y = Math.sin(t * tailSpeed - 1.6) * tailAmp * 1.25;
    }

    // Live facial expressions: blinking eyelids, happy squint, eye look, speaking jaw, blush!
    const expr = anim.expression || 'normal';
    const happySquint = expr === 'happy' || expr === 'pat' || pat > 0.25 || act === 'wave' || act === 'dance';
    const blinkAmt = mode === 'sleep' ? 1.0 : happySquint ? Math.max(anim.blink || 0, 0.72) : clamp(anim.blink || 0, 0, 1);
    const showLid = blinkAmt > 0.06;
    const lidScaleY = 0.001 + blinkAmt * 1.06;
    if (p.eyelidL) {
      p.eyelidL.node.visible = showLid;
      p.eyelidL.node.scale.y = damp(p.eyelidL.node.scale.y, lidScaleY, 24, dt);
    }
    if (p.eyelidR) {
      p.eyelidR.node.visible = showLid;
      p.eyelidR.node.scale.y = damp(p.eyelidR.node.scale.y, lidScaleY, 24, dt);
    }

    if (p.eyeL && p.eyeR) {
      const lookYaw = clamp(anim.lookX || 0, -1, 1) * 0.24;
      const lookPitch = -clamp(anim.lookY || 0, -1, 1) * 0.16;
      p.eyeL.node.rotation.y = lookYaw;
      p.eyeR.node.rotation.y = lookYaw;
      p.eyeL.node.rotation.x = lookPitch;
      p.eyeR.node.rotation.x = lookPitch;
    }
    if (p.jaw) {
      p.jaw.node.rotation.x = damp(p.jaw.node.rotation.x, p.jaw.baseRot.x + jawOpen, 20, dt);
    }
    if (p.blushGeo) {
      const showBlush = pat > 0.15 || expr === 'happy' || expr === 'pat' || act === 'shy' || anim.interactionZone === 'cheek';
      p.blushGeo.node.visible = showBlush;
    }

    // Root facing & hang physics (charming 3/4 angle at rest so cheeks, paws & tail read cleanly)
    this.hangPivot.rotation.z = anim.hangAngle * 0.75;
    const walkYaw = mode === 'walk' ? (anim.vx >= 0 ? 1.15 : -1.15) : 0.0;
    const idleBaseYaw = anim.edgePeek ? 0.0 : 0.36;
    const targetYaw = mode === 'walk' ? walkYaw : idleBaseYaw + anim.facingYaw * 0.45 + extraYaw;
    this.modelRoot.rotation.y = damp(this.modelRoot.rotation.y, targetYaw, 10, dt);
    this.modelRoot.rotation.x = 0;
    this.modelRoot.rotation.z = 0;
    this.modelRoot.position.y = -1.38 + anim.rootY;
    this.modelRoot.scale.set(anim.scaleX, anim.scaleY * (1.0 + breath * 0.6), anim.scaleX);
    this.foodProp.update(this.state, null, null, anim);
    if (this.bookProp) this.bookProp.hide();
    if (this.headphoneProp && this.headphoneProp.group) this.headphoneProp.group.visible = false;
    if (this.coffeeProp && this.coffeeProp.group) this.coffeeProp.group.visible = false;
    this.accessories3d.update(dt, anim, {
      glbHeadBone: p.head?.node || null,
      modelRoot: this.modelRoot,
    });
  }

  _discoverAutoRigBones(root) {
    if (!root || !root.getObjectByName('deskling_autorig_root')) {
      return null;
    }
    root.updateMatrixWorld(true);
    const rootWorldQuat = root.getWorldQuaternion(new Quaternion());
    const invRootWorldQuat = rootWorldQuat.clone().invert();
    const keys = [
      'ar_hips',
      'ar_spine',
      'ar_head',
      'ar_leftFront',
      'ar_rightFront',
      'ar_leftBack',
      'ar_rightBack',
      'ar_tail',
    ];
    const bones = {};
    for (const k of keys) {
      const node = root.getObjectByName(k);
      if (node) {
        // Compute bone's rest orientation in model-root space so Blender EditBones
        // (whose local +Y points along head->tail) and NumPy bones (identity rest)
        // both animate around clean model-space +X/+Y/+Z axes without twisting!
        const modelRestQuat = invRootWorldQuat.clone().multiply(node.getWorldQuaternion(new Quaternion()));
        bones[k] = {
          node,
          basePos: node.position.clone(),
          baseRot: node.rotation.clone(),
          baseQuat: node.quaternion.clone(),
          modelRestQuat,
          invModelRestQuat: modelRestQuat.clone().invert(),
        };
      }
    }
    return bones.ar_hips && bones.ar_head ? bones : null;
  }

  _applyAutoRigDelta(entry, rx, ry, rz, k, dt) {
    if (!entry || !entry.node) return;
    if (!this._arTmpEuler) {
      this._arTmpEuler = new Euler(0, 0, 0, 'YXZ');
      this._arTmpDelta = new Quaternion();
      this._arTmpLocal = new Quaternion();
      this._arTmpTarget = new Quaternion();
    }
    this._arTmpEuler.set(rx, ry, rz, 'YXZ');
    this._arTmpDelta.setFromEuler(this._arTmpEuler);
    // Conjugate model-space delta into bone's local rest frame: q_local = R^-1 * q_model * R
    this._arTmpLocal
      .copy(entry.invModelRestQuat)
      .multiply(this._arTmpDelta)
      .multiply(entry.modelRestQuat);
    this._arTmpTarget.copy(entry.baseQuat).multiply(this._arTmpLocal);
    const alpha = 1.0 - Math.exp(-Math.max(0.1, k) * Math.min(0.08, Math.max(0.001, dt)));
    entry.node.quaternion.slerp(this._arTmpTarget, alpha);
  }

  _updateAutoRiggedGLB(dt, anim) {
    const b = this.autoRigBones;
    if (!b) return;
    this.lFootShadow.visible = false;
    this.rFootShadow.visible = false;
    if (this.bookProp) this.bookProp.hide();
    if (this.headphoneProp && this.headphoneProp.group) this.headphoneProp.group.visible = false;
    if (this.coffeeProp && this.coffeeProp.group) this.coffeeProp.group.visible = false;

    const t = anim.time;
    const mode = anim.mode || 'idle';
    const act = anim.performName || '';
    const pt = anim.performTime || 0;
    const dur = Math.max(0.1, anim.performDuration || 2.4);
    const pr = clamp(pt / dur, 0, 1);
    const env =
      act && anim.performDuration > 0
        ? smoothstep(0.0, 0.14, pr) * (1.0 - smoothstep(0.84, 1.0, pr))
        : 0.0;
    const biped = Boolean(this.autoRigIsBiped);

    // Subtle organic skin-safe bone targets (preserves 20k-tri mesh detail without creasing!)
    let hipsY = 0;
    let spineX = Math.sin(t * 2.1) * 0.025;
    let spineZ = Math.sin(t * 1.1) * 0.02;
    let headX = -anim.lookY * 0.18 + Math.sin(t * 1.7) * 0.02;
    let headY = anim.lookX * 0.30;
    let headZ = Math.sin(t * 1.3) * 0.035;
    let lfX = 0;
    let lfZ = 0;
    let rfX = 0;
    let rfZ = 0;
    let lbX = 0;
    let rbX = 0;
    let tailY = Math.sin(t * 2.8) * 0.22;
    let tailX = 0.04;
    let extraYaw = 0;
    let extraY = 0;

    if (mode === 'walk') {
      const ph = anim.walkPhase || t * 8.0;
      const amp = clamp(anim.walkAmp || 0.85, 0.3, 1.2);
      const s = Math.sin(ph);
      const bounce = Math.abs(Math.cos(ph));
      if (biped) {
        spineZ = s * 0.13 * amp;
        lfZ = 0.18 + bounce * 0.22 * amp;
        rfZ = -(0.18 + bounce * 0.22 * amp);
        lbX = s * 0.24 * amp;
        rbX = -s * 0.24 * amp;
        hipsY = bounce * 0.035 * amp;
      } else {
        lfX = s * 0.26 * amp;
        rbX = s * 0.26 * amp;
        rfX = -s * 0.26 * amp;
        lbX = -s * 0.26 * amp;
        spineZ = s * 0.05 * amp;
        hipsY = bounce * 0.04 * amp;
        tailY = Math.sin(ph) * 0.32;
      }
    } else if (mode === 'sit' || mode === 'study') {
      hipsY = -0.04;
      spineX = -0.08;
      headX += 0.10;
    } else if (mode === 'sleep') {
      hipsY = -0.07;
      spineX = 0.08;
      headX = 0.22;
      headZ = 0.18;
      tailY = Math.sin(t * 0.9) * 0.06;
    } else if (mode === 'drag' || mode === 'fall') {
      const kick = Math.sin(t * 13.0);
      if (biped) {
        lfZ = 0.35 + kick * 0.28;
        rfZ = -(0.35 - kick * 0.28);
      } else {
        lfX = kick * 0.28;
        rfX = -kick * 0.28;
        lbX = -kick * 0.24;
        rbX = kick * 0.24;
      }
    } else if (mode === 'eat') {
      const chew = Math.max(0, Math.sin(t * 11.0));
      headX = 0.22 + chew * 0.12;
      tailY = Math.sin(t * 6.5) * 0.32;
    }

    if (anim.speaking || (anim.lipOpen || 0) > 0.08) {
      headX += Math.sin(t * 12.0) * 0.05 * clamp(anim.lipOpen || 0.4, 0.15, 1);
    }
    if (anim.musicActive && (anim.musicEnergy || 0) > 0.05 && (mode === 'idle' || mode === 'sit') && !act) {
      const g = Math.min(1.0, (anim.musicEnergy || 0) * 1.15);
      const sw = Math.sin(t * 5.6);
      spineZ += sw * 0.10 * g;
      headZ -= sw * 0.12 * g;
      hipsY -= clamp(anim.musicBeat || 0, 0, 1) * 0.03 * g;
      if (biped) {
        lfZ += Math.abs(sw) * 0.26 * g;
        rfZ -= Math.abs(sw) * 0.26 * g;
      }
      tailY = Math.sin(t * 7.5) * 0.38;
    }
    if (act === 'wave') {
      if (biped) {
        lfZ = lerp(lfZ, 0.45 + Math.sin(pt * 12.0) * 0.22, env);
      } else {
        lfX = lerp(lfX, -0.45 + Math.sin(pt * 11.0) * 0.16, env);
      }
      headZ += Math.sin(pt * 5.5) * 0.14 * env;
    } else if (act === 'dance') {
      const sw = Math.sin(pt * 8.4);
      extraYaw = Math.sin(pt * 2.8) * 0.48 * env;
      spineZ += sw * 0.12 * env;
      hipsY += Math.abs(Math.cos(pt * 8.4)) * 0.05 * env;
      if (biped) {
        lfZ = lerp(lfZ, 0.38 + sw * 0.26, env);
        rfZ = lerp(rfZ, -(0.38 - sw * 0.26), env);
      } else {
        lfX = lerp(lfX, sw * 0.26, env);
        rfX = lerp(rfX, -sw * 0.26, env);
      }
      tailY = Math.sin(pt * 10.0) * 0.42;
    } else if (act === 'jump') {
      if (pr < 0.22) {
        hipsY = -0.06 * (pr / 0.22);
      } else if (pr < 0.78) {
        const arc = Math.sin(((pr - 0.22) / 0.56) * Math.PI);
        extraY = arc * 0.32;
        if (biped) {
          lfZ = 0.42 * arc;
          rfZ = -0.42 * arc;
        }
      }
    } else if (act === 'stretch' || act === 'bow' || act === 'shy') {
      spineX += (act === 'stretch' ? 0.16 : 0.12) * env;
      headX += (act === 'stretch' ? -0.14 : 0.18) * env;
      headZ += Math.sin(pt * 4.2) * 0.12 * env;
    } else if (act === 'change_outfit' || act === 'spin_twirl') {
      extraYaw = EASE.inOutCubic(pr) * Math.PI * 2.0;
      extraY = Math.sin(pr * Math.PI) * 0.14;
      tailY = Math.sin(pt * 10.0) * 0.42;
    }

    const pat = clamp(anim.patIntensity || 0, 0, 1);
    if (pat > 0.05) {
      headZ += Math.sin(t * 5.5) * 0.12 * pat;
      headX += 0.08 * pat;
      tailY = Math.sin(t * 7.2) * 0.38;
    }

    const k = 11.0;
    this._applyAutoRigDelta(b.ar_spine, spineX, 0, spineZ, k, dt);
    this._applyAutoRigDelta(b.ar_head, headX, headY, headZ, k, dt);
    this._applyAutoRigDelta(b.ar_leftFront, lfX, 0, lfZ, k, dt);
    this._applyAutoRigDelta(b.ar_rightFront, rfX, 0, rfZ, k, dt);
    this._applyAutoRigDelta(b.ar_leftBack, lbX, 0, 0, k, dt);
    this._applyAutoRigDelta(b.ar_rightBack, rbX, 0, 0, k, dt);
    this._applyAutoRigDelta(b.ar_tail, tailX, tailY, 0, 8, dt);

    this.hangPivot.rotation.z = anim.hangAngle * 0.7;
    const walkYaw = mode === 'walk' ? (anim.vx >= 0 ? 1.15 : -1.15) : 0.0;
    const idleBaseYaw = anim.edgePeek ? 0.0 : 0.34;
    const targetYaw = mode === 'walk' ? walkYaw : idleBaseYaw + anim.facingYaw * 0.45 + extraYaw;
    this.modelRoot.rotation.y = damp(this.modelRoot.rotation.y, targetYaw, 10, dt);
    this.modelRoot.rotation.x = 0;
    this.modelRoot.rotation.z = 0;
    this.modelRoot.position.y = -1.38 + anim.rootY + hipsY + extraY;
    const breath = 1.0 + Math.sin(t * 2.3) * 0.014;
    this.modelRoot.scale.set(anim.scaleX, anim.scaleY * breath, anim.scaleX);
    this.foodProp.update(this.state, null, null, anim);
    this.accessories3d.update(dt, anim, {
      glbHeadBone: b.ar_head?.node || null,
      modelRoot: this.modelRoot,
    });
  }

  _selectGLBClip(preferredKeys, fadeSeconds = 0.24, timeScale = 1.0, fallbackClip = null) {
    if (!this.glbMixer) return;
    let chosenKey = '';
    let chosenAction = null;
    if (this.glbClips) {
      for (const key of preferredKeys) {
        if (this.glbClips[key]) {
          chosenKey = key;
          chosenAction = this.glbClips[key];
          break;
        }
      }
      if (!chosenAction) {
        const keys = Object.keys(this.glbClips);
        if (keys.length > 0) {
          chosenKey = keys[0];
          chosenAction = this.glbClips[chosenKey];
        }
      }
    }
    if (!chosenAction && fallbackClip) {
      chosenKey = String(fallbackClip.name || 'default').toLowerCase();
      chosenAction = this.glbMixer.clipAction(fallbackClip);
    }
    if (!chosenAction) return;

    chosenAction.timeScale = timeScale;
    if (this.glbActiveAction === chosenAction && this.glbActiveClipName === chosenKey) {
      return;
    }
    const prev = this.glbActiveAction;
    chosenAction.enabled = true;
    chosenAction.reset();
    chosenAction.play();
    if (prev && prev !== chosenAction && fadeSeconds > 0.01) {
      prev.crossFadeTo(chosenAction, fadeSeconds, false);
    } else if (prev && prev !== chosenAction) {
      prev.stop();
    }
    this.glbActiveAction = chosenAction;
    this.glbActiveClipName = chosenKey;
  }

  _updateGLB(dt, anim) {
    if (this.quadParts) {
      this._updateQuadrupedGLB(dt, anim);
      return;
    }
    if (this.autoRigBones) {
      this._updateAutoRiggedGLB(dt, anim);
      return;
    }
    this.lFootShadow.visible = false;
    this.rFootShadow.visible = false;
    let hasNativeActClip = false;
    if (this.glbIsAnimalTemplate && this.glbClips) {
      const m = anim.mode || 'idle';
      const act = (anim.performName || '').toLowerCase();
      if (act && this.glbClips[act]) {
        hasNativeActClip = true;
        this._selectGLBClip([act], 0.18, 1.0);
      } else if (m === 'walk') {
        const ts = clamp(0.65 + (anim.walkAmp || 0.6) * 0.55, 0.5, 1.45);
        this._selectGLBClip(['walk', 'gallop', 'idle'], 0.20, ts);
      } else if (m === 'eat') {
        this._selectGLBClip(['eat', 'eating', 'idle_2_headlow', 'idle'], 0.22, 1.0);
      } else if (m === 'sleep') {
        this._selectGLBClip(['sleep', 'idle_2_headlow', 'idle'], 0.35, this.glbClips.sleep ? 1.0 : 0.38);
      } else if (m === 'sit') {
        this._selectGLBClip(['sit', 'idle_2', 'idle'], 0.28, 1.0);
      } else if (m === 'drag') {
        this._selectGLBClip(['drag', 'idle', 'idle_2'], 0.18, this.glbClips.drag ? 1.0 : 1.45);
      } else if (m === 'fall') {
        this._selectGLBClip(['fall', 'drag', 'idle'], 0.18, 1.0);
      } else if (m === 'rage') {
        this._selectGLBClip(['rage', 'attack', 'gallop', 'idle_2'], 0.16, 1.10);
      } else if (act === 'jump') {
        this._selectGLBClip(['jump', 'jump_toidle', 'gallop_jump', 'gallop'], 0.14, 1.0);
      } else if (act === 'dance' || (anim.musicActive && (anim.musicEnergy || 0) > 0.08 && m === 'idle')) {
        this._selectGLBClip(['yarn_play', 'gallop', 'idle_2', 'walk'], 0.22, 1.02);
      } else if (act === 'wave' || act === 'shy' || act === 'equip_headwear' || act === 'equip_eyewear' || act === 'equip_aura' || act === 'heart_pose' || act === 'cheer_victory' || act === 'starlight_encore' || (anim.patIntensity || 0) > 0.22) {
        this._selectGLBClip(['beckon', 'knead', 'idle_2', 'idle_hitreact_left', 'idle'], 0.22, 1.0);
      } else if (act === 'stretch' || act === 'bow') {
        this._selectGLBClip(['stretch', 'idle_2_headlow', 'idle_2', 'idle'], 0.25, 1.0);
      } else {
        this._selectGLBClip(['idle', 'idle_2'], 0.28, 1.0);
      }
    }
    if (this.glbMixer) this.glbMixer.update(dt);
    this._updateLivingGLBEyes(dt, anim);

    const t = anim.time;
    let extraYaw = 0;
    let extraPitch = 0;
    let extraRoll = 0;
    let extraY = 0;
    let extraScaleY = 1.0;

    if (!hasNativeActClip && anim.performName && anim.performDuration > 0) {
      const pt = anim.performTime || 0;
      const p = clamp(pt / anim.performDuration, 0, 1);
      const env =
        Math.sin(Math.min(1, p / 0.14) * Math.PI * 0.5) *
        Math.sin(Math.min(1, (1 - p) / 0.18) * Math.PI * 0.5);
      if (anim.performName === 'wave') {
        extraRoll = Math.sin(pt * 10.0) * 0.08 * env;
        extraYaw = Math.sin(pt * 5.0) * 0.14 * env;
      } else if (
        anim.performName === 'equip_headwear' ||
        anim.performName === 'equip_eyewear' ||
        anim.performName === 'equip_aura' ||
        anim.performName === 'heart_pose' ||
        anim.performName === 'cheer_victory' ||
        anim.performName === 'starlight_encore'
      ) {
        extraY = Math.abs(Math.sin(pt * 5.5)) * 0.07 * env;
        extraRoll = Math.sin(pt * 4.8) * 0.12 * env;
        extraYaw = Math.sin(pt * 3.2) * 0.24 * env;
        extraPitch = -0.09 * env;
      } else if (anim.performName === 'spin_twirl' || anim.performName === 'change_outfit') {
        extraYaw = EASE.inOutCubic(p) * Math.PI * 2.0;
        extraY = Math.sin(p * Math.PI) * 0.12;
      } else if (anim.performName === 'dance') {
        extraYaw = Math.sin(pt * 3.0) * 0.45 * env;
        extraRoll = Math.sin(pt * 8.5) * 0.10 * env;
        extraY = Math.abs(Math.cos(pt * 8.5)) * 0.06 * env;
      } else if (anim.performName === 'stretch') {
        extraScaleY = 1.0 + 0.06 * env;
        extraPitch = -0.14 * env;
      } else if (anim.performName === 'jump') {
        if (p < 0.22) {
          extraScaleY = 1.0 - 0.10 * (p / 0.22);
        } else if (p < 0.78) {
          const arc = Math.sin(((p - 0.22) / 0.56) * Math.PI);
          extraY = arc * 0.30;
        }
      } else if (anim.performName === 'shy') {
        extraYaw = Math.sin(pt * 3.6) * 0.20 * env;
        extraPitch = 0.12 * env;
      } else if (anim.performName === 'bow') {
        extraPitch = 0.42 * env;
      }
    }

    if (this.glbBones && !this.glbHasClip) {
      const b = this.glbBones;
      const isVol = Boolean(this.glbIsVolumetric);
      const armScale = isVol ? 0.34 : 0.85;
      const legScale = isVol ? 0.28 : 0.75;
      const headScale = isVol ? 0.45 : 0.7;
      const spineScale = isVol ? 0.36 : 0.65;
      if (b.head) {
        b.head.node.rotation.y =
          b.head.baseRot.y + clamp((anim.headYaw + anim.lookX * 0.26) * headScale, -0.34, 0.34);
        b.head.node.rotation.x =
          b.head.baseRot.x + clamp((anim.headPitch - anim.lookY * 0.14) * headScale, -0.24, 0.24);
        b.head.node.rotation.z =
          b.head.baseRot.z + clamp(anim.headRoll * headScale, -0.26, 0.26);
      }
      if (b.spine) {
        b.spine.node.rotation.x =
          b.spine.baseRot.x + clamp(anim.spineFwd * spineScale, -0.22, 0.26);
        b.spine.node.rotation.y =
          b.spine.baseRot.y + clamp(anim.spineYaw * spineScale, -0.26, 0.26);
        b.spine.node.rotation.z =
          b.spine.baseRot.z + clamp(anim.spineRoll * spineScale, -0.20, 0.20);
      }
      if (b.leftUpperArm) {
        b.leftUpperArm.node.rotation.z =
          b.leftUpperArm.baseRot.z + clamp(-(anim.lArmDown - 1.34) * armScale, -0.42, 0.42);
        b.leftUpperArm.node.rotation.x =
          b.leftUpperArm.baseRot.x + clamp(-anim.lArmFwd * armScale, -0.36, 0.36);
      }
      if (b.rightUpperArm) {
        b.rightUpperArm.node.rotation.z =
          b.rightUpperArm.baseRot.z + clamp((anim.rArmDown - 1.34) * armScale, -0.42, 0.42);
        b.rightUpperArm.node.rotation.x =
          b.rightUpperArm.baseRot.x + clamp(-anim.rArmFwd * armScale, -0.36, 0.36);
      }
      if (b.leftLowerArm) {
        b.leftLowerArm.node.rotation.y = b.leftLowerArm.baseRot.y - anim.lElbowIn * 0.6;
      }
      if (b.rightLowerArm) {
        b.rightLowerArm.node.rotation.y = b.rightLowerArm.baseRot.y + anim.rElbowIn * 0.6;
      }
      if (b.leftUpperLeg) {
        b.leftUpperLeg.node.rotation.x =
          b.leftUpperLeg.baseRot.x + clamp(-anim.lThighFwd * legScale, -0.32, 0.32);
      }
      if (b.rightUpperLeg) {
        b.rightUpperLeg.node.rotation.x =
          b.rightUpperLeg.baseRot.x + clamp(-anim.rThighFwd * legScale, -0.32, 0.32);
      }
    }

    this.hangPivot.rotation.z = anim.hangAngle;
    if (this.glbIsAnimalTemplate) {
      const walkYaw = anim.mode === 'walk' ? (anim.vx >= 0 ? 1.18 : -1.18) : 0.0;
      const frontPropAct = hasNativeActClip && ['beckon', 'groom', 'box_nap', 'knead'].includes((anim.performName || '').toLowerCase());
      const baseIdleYaw = frontPropAct ? 0.18 : 0.44;
      const targetYaw =
        anim.mode === 'walk'
          ? walkYaw
          : baseIdleYaw + anim.facingYaw * 0.35 + anim.lookX * 0.24 + extraYaw;
      this.modelRoot.rotation.y = damp(this.modelRoot.rotation.y, targetYaw, 10, dt);
    } else {
      this.modelRoot.rotation.y = anim.facingYaw + anim.lookX * 0.28 + extraYaw;
    }
    this.modelRoot.rotation.x = hasNativeActClip ? 0 : (-anim.lookY * 0.10 + (anim.mode === 'walk' ? 0.03 : 0) + extraPitch);
    this.modelRoot.rotation.z = extraRoll;
    this.modelRoot.position.y = -1.38 + anim.rootY + (this.glbIsAnimalTemplate ? 0 : anim.hipY) + extraY;
    const breath = this.glbIsAnimalTemplate ? 1.0 : 1.0 + Math.sin(t * 2.2) * 0.015;
    const scX = this.glbIsAnimalTemplate ? 1.0 : anim.scaleX;
    const scY = this.glbIsAnimalTemplate ? 1.0 : anim.scaleY * breath * extraScaleY;
    this.modelRoot.scale.set(scX, scY, scX);
    if (this.glbIsAnimalTemplate) {
      // Never float human desk mugs, books, or headphones next to 3D animals!
      if (this.bookProp) this.bookProp.hide();
      if (this.headphoneProp && this.headphoneProp.group) this.headphoneProp.group.visible = false;
      if (this.coffeeProp && this.coffeeProp.group) this.coffeeProp.group.visible = false;
      if (this.stageProps) {
        this.stageProps.update(dt, anim, null, anim.performName || '', this.modelRoot, this.glbRoot);
      }
    } else {
      this.bookProp.update(dt, anim, null, null, this.modelRoot);
      this.headphoneProp.update(dt, anim, null, null, this.modelRoot);
      this.coffeeProp.update(dt, anim, this._currentHourFloat(), this.modelRoot);
    }
    const glbHead = this.glbBones?.head?.node || this.autoRigBones?.head?.node || null;
    this.accessories3d.update(dt, anim, {
      glbHeadBone: glbHead,
      modelRoot: this.modelRoot,
    });
  }

  _calibrateBoneSigns(vrm) {
    const hum = vrm.humanoid;
    if (!hum) return;
    const get = (n) => hum.getNormalizedBoneNode(n);
    const wp = (node, out) => {
      out.set(0, 0, 0);
      if (node) node.getWorldPosition(out);
      return out;
    };

    const probe = (boneName, childName, axis, wantDelta, component) => {
      const bone = get(boneName);
      const child = get(childName);
      if (!bone || !child) return 1;
      const orig = bone.rotation[axis];
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      wp(child, _pL);

      bone.rotation[axis] = orig + 0.45;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      wp(child, _pR);

      bone.rotation[axis] = orig;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);

      const delta = _pR[component] - _pL[component];
      if (Math.abs(delta) < 1e-4) return 1;
      return Math.sign(delta) === Math.sign(wantDelta) ? 1 : -1;
    };

    this.signs.lShoulderUpZ = probe('leftShoulder', 'leftUpperArm', 'z', 1, 'y');
    this.signs.rShoulderUpZ = probe('rightShoulder', 'rightUpperArm', 'z', 1, 'y');
    this.signs.lArmDownZ = probe('leftUpperArm', 'leftHand', 'z', -1, 'y');
    this.signs.rArmDownZ = probe('rightUpperArm', 'rightHand', 'z', -1, 'y');
    this.signs.lArmHorizY = probe('leftUpperArm', 'leftHand', 'y', 1, 'z');
    this.signs.rArmHorizY = probe('rightUpperArm', 'rightHand', 'y', 1, 'z');

    const probeLoweredArmFwd = (boneName, childName, downSign) => {
      const bone = get(boneName);
      const child = get(childName);
      if (!bone || !child) return -1;
      const origX = bone.rotation.x;
      const origZ = bone.rotation.z;
      bone.rotation.order = 'XYZ';
      bone.rotation.z = downSign * 1.35;
      bone.rotation.x = 0;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      wp(child, _pL);

      bone.rotation.x = 0.45;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      wp(child, _pR);

      bone.rotation.x = origX;
      bone.rotation.z = origZ;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);

      const delta = _pR.z - _pL.z;
      if (Math.abs(delta) < 1e-4) return -1;
      return delta > 0 ? 1 : -1;
    };
    this.signs.lArmFwdX = probeLoweredArmFwd('leftUpperArm', 'leftHand', this.signs.lArmDownZ);
    this.signs.rArmFwdX = probeLoweredArmFwd('rightUpperArm', 'rightHand', this.signs.rArmDownZ);

    this.signs.lElbowInY = probe('leftLowerArm', 'leftHand', 'y', 1, 'z');
    this.signs.rElbowInY = probe('rightLowerArm', 'rightHand', 'y', 1, 'z');
    this.signs.lThighFwdX = probe('leftUpperLeg', 'leftLowerLeg', 'x', 1, 'z');
    this.signs.rThighFwdX = probe('rightUpperLeg', 'rightLowerLeg', 'x', 1, 'z');
    this.signs.lThighOutZ = probe('leftUpperLeg', 'leftLowerLeg', 'z', 1, 'x');
    this.signs.rThighOutZ = probe('rightUpperLeg', 'rightLowerLeg', 'z', -1, 'x');
    this.signs.lKneeBackX = probe('leftLowerLeg', 'leftFoot', 'x', -1, 'z');
    this.signs.rKneeBackX = probe('rightLowerLeg', 'rightFoot', 'x', -1, 'z');
    this.signs.lFootDownX = probe('leftFoot', 'leftToes', 'x', -1, 'y');
    this.signs.rFootDownX = probe('rightFoot', 'rightToes', 'x', -1, 'y');
    this.signs.spineFwdX = probe('spine', 'head', 'x', 1, 'z');
    this.signs.spineRollZ = probe('spine', 'head', 'z', -1, 'x');
  }

  async loadVRM(url) {
    this.clearModel();
    const gen = this.loadGen;
    return new Promise((resolve, reject) => {
      this.loader.load(
        url,
        (gltf) => {
          const vrm = gltf.userData.vrm;
          if (!vrm) {
            reject(new Error('GLTF does not contain VRM data'));
            return;
          }
          if (gen !== this.loadGen) {
            try {
              VRMUtils.deepDispose(vrm.scene);
            } catch (_) {
              disposeObject3D(vrm.scene);
            }
            resolve(false);
            return;
          }

          VRMUtils.removeUnnecessaryVertices(gltf.scene);
          if (typeof VRMUtils.combineSkeletons === 'function') {
            try {
              VRMUtils.combineSkeletons(gltf.scene);
            } catch (e) {
              console.warn('combineSkeletons skipped for VRM:', e);
            }
          }

          if (vrm.meta?.metaVersion === '0') {
            VRMUtils.rotateVRM0(vrm);
          }

          vrm.scene.updateMatrixWorld(true);
          _boxTmp.setFromObject(vrm.scene);
          _boxTmp.getSize(_sizeTmp);
          const height = Math.max(0.2, _sizeTmp.y);
          const scale = 1.52 / height;
          vrm.scene.scale.setScalar(scale);
          vrm.scene.updateMatrixWorld(true);
          _boxTmp.setFromObject(vrm.scene);
          vrm.scene.position.y -= _boxTmp.min.y;

          this.modelRoot.add(vrm.scene);
          vrm.scene.traverse((obj) => {
            if (obj.isMesh) obj.frustumCulled = false;
          });
          this._enhanceMaterials(vrm.scene);
          this.vrm = vrm;
          this._calibrateBoneSigns(vrm);
          this._snapshotSpringBones(vrm);
          if (this.accessories3d) {
            this.accessories3d.calibrateForVRM(vrm);
          }
          if (this.outfitController) {
            this.outfitController.attachModel(vrm.scene, vrm);
          }

          this.modelRoot.updateMatrixWorld(true);
          const lf = vrm.humanoid?.getNormalizedBoneNode('leftFoot');
          const rf = vrm.humanoid?.getNormalizedBoneNode('rightFoot');
          if (lf && rf) {
            lf.getWorldPosition(_pL);
            rf.getWorldPosition(_pR);
            this.soleOffset = clamp(Math.min(_pL.y, _pR.y), 0.02, 0.16);
          } else {
            this.soleOffset = 0.07;
          }
          this.groundOffset = 0;
          if (vrm.lookAt) {
            vrm.lookAt.target = this.lookTarget;
          }
          this._curlFingersNaturally(vrm);
          this.vrma.attachVRM(vrm);
          this.vrma.snapshotFingerRestPose(vrm);

          this.camera.position.set(0, 0.80, 3.55);
          this.camera.lookAt(0, 0.72, 0);
          this._onResize();
          this._beginFadeIn();
          resolve(true);
        },
        undefined,
        (err) => reject(err)
      );
    });
  }

  async loadAnime25D(imageUrl, faceRig = null) {
    this.clearModel();
    const gen = this.loadGen;
    return new Promise((resolve, reject) => {
      this.texLoader.load(
        imageUrl,
        (tex) => {
          if (gen !== this.loadGen) {
            tex.dispose();
            resolve(false);
            return;
          }
          this.anime25d = new Anime25DMesh(tex, faceRig);
          if (typeof this.anime25d.setAmbientTint === 'function') {
            this.anime25d.setAmbientTint(this._circadian.tint25d);
          }
          this.modelRoot.add(this.anime25d.root);
          // Match VRM camera framing 1:1 so 2.5D & 3D pets share the exact same scale
          this.camera.position.set(0, 0.80, 3.55);
          this.camera.lookAt(0, 0.72, 0);
          this._onResize();
          this._beginFadeIn();
          resolve(true);
        },
        undefined,
        (err) => reject(err)
      );
    });
  }

  _enhanceMaterials(root) {
    if (!root) return;
    const maxAniso = Math.min(16, this.renderer?.capabilities?.getMaxAnisotropy?.() || 8);
    root.traverse((obj) => {
      if (!obj.isMesh || !obj.material) return;
      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const mat of mats) {
        if (!mat) continue;
        const mLow = String(mat.name || '').toLowerCase();
        const isFineFaceLine =
          mLow.includes('eyeiris') ||
          mLow.includes('eyehighlight') ||
          mLow.includes('eyeline') ||
          mLow.includes('eyelash') ||
          mLow.includes('facebrow') ||
          mLow.includes('facemouth') ||
          mLow.includes('face_00_skin');
        // Enable 16x anisotropic filtering + razor-sharp mip selection on facial lineart & eyes
        // so desktop-scale anime faces never blur into soft trilinear mip levels!
        for (const prop of TEXTURE_PROPS) {
          const tex = mat[prop];
          if (tex && tex.isTexture) {
            let changed = false;
            if (tex.anisotropy < maxAniso) {
              tex.anisotropy = maxAniso;
              changed = true;
            }
            if (isFineFaceLine && tex.minFilter !== LinearMipmapNearestFilter) {
              tex.minFilter = LinearMipmapNearestFilter;
              changed = true;
            }
            if (changed) tex.needsUpdate = true;
          }
        }
        // MToon (VRM 0.x / 1.0): Collector PVC figurine matte-satin shading, warm champagne rim,
        // delicate ink outlines, and strictly tamed emissives (zero cheap neon blowout!)
        if (mat.isMToonMaterial || 'parametricRimColorFactor' in mat) {
          if (typeof mat.giEqualizationFactor === 'number' && mat.giEqualizationFactor < 0.48) {
            mat.giEqualizationFactor = 0.48;
          }
          if (typeof mat.outlineWidthFactor === 'number' && mat.outlineWidthFactor > 0.0028) {
            mat.outlineWidthFactor = 0.0028;
          }
          // Soften harsh binary cel-cutoffs into smooth painted-figurine shading roll-off
          if (typeof mat.shadingToonyFactor === 'number') {
            if (mLow.includes('skin') || mLow.includes('face')) {
              mat.shadingToonyFactor = Math.min(mat.shadingToonyFactor, 0.58);
            } else if (!mLow.includes('eye')) {
              mat.shadingToonyFactor = clamp(mat.shadingToonyFactor, 0.56, 0.72);
            }
          }
          // Tame harsh cheap neon emissive glow on crystals/wings while preserving warm inner luster
          if (mat.emissive && typeof mat.emissive.r === 'number') {
            const emLum = mat.emissive.r * 0.299 + mat.emissive.g * 0.587 + mat.emissive.b * 0.114;
            if (emLum > 0.34) {
              mat.emissive.multiplyScalar(0.34 / emLum);
            }
          }
          if (mat.parametricRimColorFactor && typeof mat.parametricRimColorFactor.getHSL === 'function') {
            const lum =
              mat.parametricRimColorFactor.r * 0.299 +
              mat.parametricRimColorFactor.g * 0.587 +
              mat.parametricRimColorFactor.b * 0.114;
            if (lum < 0.08 || lum > 0.36) {
              mat.parametricRimColorFactor.copy(_rimTint).multiplyScalar(0.18);
              if (typeof mat.parametricRimFresnelPowerFactor === 'number') {
                mat.parametricRimFresnelPowerFactor = 4.2;
              }
              if (typeof mat.parametricRimLiftFactor === 'number') {
                mat.parametricRimLiftFactor = 0.08;
              }
              if (typeof mat.rimLightingMixFactor === 'number') {
                mat.rimLightingMixFactor = 0.72;
              }
            }
          }
          mat.needsUpdate = true;
        } else if (mat.isMeshStandardMaterial) {
          const matName = String(mat.name || '').toLowerCase();
          if (matName.includes('furshell')) {
            // Preserve all 8 volumetric fur shell layers cleanly at desktop-pet resolutions (prevent mipmap alpha erosion)
            mat.side = DoubleSide;
            if (typeof mat.alphaTest === 'number' && mat.alphaTest > 0.36) {
              mat.alphaTest = 0.36;
            }
            if (mat.map && mat.map.isTexture) {
              mat.map.generateMipmaps = false;
              mat.map.minFilter = LinearFilter;
              mat.map.needsUpdate = true;
            }
            mat.roughness = 0.82;
            if (typeof mat.envMapIntensity === 'number') {
              mat.envMapIntensity = 0.68;
            }
            mat.needsUpdate = true;
          } else if (matName.includes('eye') && !matName.includes('lid') && !matName.includes('rim')) {
            // Crisp glossy figurine eyes with warm controlled studio catchlight (never plastic glare!)
            mat.roughness = 0.06;
            mat.metalness = 0.0;
            if (typeof mat.envMapIntensity === 'number') {
              mat.envMapIntensity = 1.45;
            }
            mat.needsUpdate = true;
          } else if (matName.includes('brass') || matName.includes('gold') || matName.includes('bell')) {
            // Warm brushed antique gold/brass figurine accent
            mat.roughness = Math.max(0.26, mat.roughness || 0.26);
            mat.metalness = clamp(mat.metalness ?? 0.82, 0.55, 0.88);
            if (typeof mat.envMapIntensity === 'number') {
              mat.envMapIntensity = 0.92;
            }
            mat.needsUpdate = true;
          } else {
            // Cohesive matte-satin collector-figurine finish across all PBR GLB meshes
            if (typeof mat.roughness === 'number' && mat.roughness < 0.64) {
              mat.roughness = 0.66;
            }
            if (typeof mat.metalness === 'number' && mat.metalness > 0.20) {
              mat.metalness = 0.14;
            }
            if (typeof mat.envMapIntensity === 'number') {
              mat.envMapIntensity = 0.62;
            }
            mat.needsUpdate = true;
          }
        }
      }
    });
  }

  _snapshotSpringBones(vrm) {
    this._springBoneRest = [];
    this._vrmTailBones = [];
    this._vrmTailState = { amp: 0.16, speed: 2.6, lift: 0.02, phase: 0.0 };
    this._lastNeckAdd = new Quaternion();
    this._lastHeadAdd = new Quaternion();
    // Collect articulated multi-bone tail chain (J_Tail_0..N / Tail_0..N) for live S-wave animation
    const tailList = [];
    vrm?.scene?.traverse((obj) => {
      if (!obj || !obj.name) return;
      const m = /^(?:J_)?Tail_(\d+)$/i.exec(obj.name);
      if (m) {
        tailList.push({
          idx: parseInt(m[1], 10),
          node: obj,
          restQuat: obj.quaternion.clone(),
        });
      }
    });
    tailList.sort((a, b) => a.idx - b.idx);
    this._vrmTailBones = tailList;

    const mgr = vrm?.springBoneManager;
    if (!mgr || !mgr.joints) return;
    for (const joint of mgr.joints) {
      if (!joint?.settings?.gravityDir) continue;
      this._springBoneRest.push({
        joint,
        dir: joint.settings.gravityDir.clone(),
        power: Number.isFinite(joint.settings.gravityPower) ? joint.settings.gravityPower : 0.5,
      });
    }
  }

  _updateVrmTailWave(dt, anim) {
    const bones = this._vrmTailBones;
    if (!bones || !bones.length) return;
    const mode = anim.mode || 'idle';
    const act = String(this.vrma?.oneshotName || anim.performName || '').toLowerCase();
    const pat = anim.patIntensity || 0;
    const music = anim.musicActive ? clamp(anim.musicEnergy || 0, 0, 1) : 0;

    let tgtSpeed = 2.6;
    let tgtAmp = 0.15;
    let tgtLift = 0.02;

    if (mode === 'sleep') {
      tgtSpeed = 0.95;
      tgtAmp = 0.06;
      tgtLift = -0.10;
    } else if (mode === 'angry' || mode === 'rage' || act === 'pout_cute' || act === 'whale_tsundere') {
      tgtSpeed = 9.8;
      tgtAmp = 0.14;
      tgtLift = 0.14;
    } else if (
      act === 'tail_fluff' ||
      act === 'star_cheer' ||
      act === 'ocean_waltz' ||
      act === 'star_magic' ||
      act === 'dance' ||
      act === 'cheer_victory'
    ) {
      tgtSpeed = 5.4;
      tgtAmp = 0.27;
      tgtLift = 0.10;
    } else if (act === 'eat_rice' || mode === 'eat' || pat > 0.18) {
      tgtSpeed = 6.2;
      tgtAmp = 0.25;
      tgtLift = 0.08;
    } else if (act === 'fish_slacking' || act === 'cloud_daydream' || act === 'deep_think') {
      tgtSpeed = 2.2;
      tgtAmp = 0.20;
      tgtLift = 0.04;
    } else if (mode === 'walk') {
      tgtSpeed = 4.6;
      tgtAmp = 0.20;
      tgtLift = 0.04;
    } else if (mode === 'drag' || mode === 'fall') {
      tgtSpeed = 6.8;
      tgtAmp = 0.22;
      tgtLift = -0.06;
    } else if (music > 0.08) {
      tgtSpeed = 4.4 + music * 2.8;
      tgtAmp = 0.19 + music * 0.12;
      tgtLift = 0.06;
    }

    const st = this._vrmTailState;
    st.speed = damp(st.speed, tgtSpeed, 5.0, dt);
    st.amp = damp(st.amp, tgtAmp, 5.5, dt);
    st.lift = damp(st.lift, tgtLift, 4.5, dt);
    st.phase += dt * st.speed;

    const count = bones.length;
    for (let i = 0; i < count; i++) {
      const rec = bones[i];
      const frac = count > 1 ? i / (count - 1) : 1.0;
      // Progressive traveling S-wave from root -> tip for fluid whip-like sway!
      const gain = 0.48 + 0.96 * frac;
      const ph = st.phase - i * 0.62;
      const yaw = Math.sin(ph) * st.amp * gain;
      const pitch = st.lift * (0.40 + 0.60 * frac) + Math.cos(ph * 0.85 + 0.4) * st.amp * 0.34 * gain;
      const roll = Math.sin(ph - 0.5) * st.amp * 0.24 * gain;
      _addEuler.set(pitch, yaw, roll, 'YXZ');
      _addQuat.setFromEuler(_addEuler);
      rec.node.quaternion.copy(rec.restQuat).multiply(_addQuat);
    }
  }

  _updateSpringBoneForces(anim) {
    if (!this._springBoneRest.length) return;
    const t = anim.time;
    const mode = anim.mode;
    const windGain = clamp(anim.windStrength ?? 1.0, 0.0, 2.5);
    const isAir = mode === 'drag' || mode === 'fall';
    const windX = clamp(-(anim.vx || 0) * 0.0014, -1.6, 1.6) * windGain;
    const breezeX = (Math.sin(t * 0.95) * 0.12 + Math.sin(t * 2.15) * 0.05) * windGain;
    const breezeZ = Math.cos(t * 0.72) * 0.08 * windGain;
    const updraftY = isAir ? clamp((anim.vy || 0) * 0.0011, -0.35, 1.1) * Math.max(0.35, windGain) : 0;
    const patRustle = (anim.patIntensity || 0) * Math.sin(t * 14.0) * 0.28 * Math.max(0.4, windGain);
    const squashLift = (anim.landSquash || 0) * 2.2;

    _springForce.set(
      windX + breezeX + patRustle,
      updraftY + squashLift,
      breezeZ + (mode === 'walk' ? -0.22 * windGain : 0)
    );

    for (let i = 0; i < this._springBoneRest.length; i++) {
      const rec = this._springBoneRest[i];
      const settings = rec.joint.settings;
      if (!settings?.gravityDir) continue;
      _springTarget.copy(rec.dir).multiplyScalar(rec.power).add(_springForce);
      const len = _springTarget.length();
      if (len > 1e-4) {
        settings.gravityDir.copy(_springTarget).multiplyScalar(1 / len);
        settings.gravityPower = clamp(len, 0.05, 3.2);
      } else {
        settings.gravityDir.copy(rec.dir);
        settings.gravityPower = rec.power;
      }
    }
  }

  _curlFingersNaturally(vrm, curlAmount = 0.24, blend = 1.0) {
    const hum = vrm.humanoid;
    if (!hum) return;
    for (const side of ['left', 'right']) {
      const sign = side === 'left' ? this.signs.lArmDownZ : this.signs.rArmDownZ;
      for (let fi = 0; fi < FINGER_NAMES.length; fi++) {
        const f = FINGER_NAMES[fi];
        const c = curlAmount * FINGER_CASCADE[fi];
        const p = hum.getNormalizedBoneNode(`${side}${f}Proximal`);
        const m = hum.getNormalizedBoneNode(`${side}${f}Intermediate`);
        const d = hum.getNormalizedBoneNode(`${side}${f}Distal`);
        if (p) p.rotation.z = MathUtils.lerp(p.rotation.z, sign * c * 0.72, blend);
        if (m) m.rotation.z = MathUtils.lerp(m.rotation.z, sign * c * 1.05, blend);
        if (d) d.rotation.z = MathUtils.lerp(d.rotation.z, sign * c * 0.65, blend);
      }
      const thumbP = hum.getNormalizedBoneNode(`${side}ThumbProximal`);
      const thumbD = hum.getNormalizedBoneNode(`${side}ThumbDistal`);
      if (thumbP) thumbP.rotation.y = MathUtils.lerp(thumbP.rotation.y, -sign * curlAmount * 0.35, blend);
      if (thumbD) thumbD.rotation.y = MathUtils.lerp(thumbD.rotation.y, -sign * curlAmount * 0.45, blend);
    }
  }

  _targetFingerCurl(anim) {
    if (anim.mode === 'rage') return 0.96;
    if (anim.performName === 'wave' || anim.performName === 'stretch' || anim.performName === 'jump') return 0.08;
    if (anim.mode === 'drag' || anim.performName === 'shy') return 0.52;
    if (anim.mode === 'sleep') return 0.42;
    if (anim.mode === 'study') return 0.38;
    if (anim.mode === 'walk') return 0.30;
    return 0.24 + Math.sin(anim.time * 1.95) * 0.03;
  }

  _computeLipSync(anim) {
    const out = this._lipVowels;
    if (anim.mode === 'sleep' || anim.mode === 'eat' || anim.mode === 'rage') {
      out.aa = 0;
      out.ih = 0;
      out.ou = 0;
      out.ee = 0;
      return out;
    }
    const vEnergy = clamp(anim.voiceEnergy || 0, 0, 1);
    if (vEnergy > 0.02) {
      // Real-time audio-energy & formant-band visemes from TTS or character voice WAV
      const boost = 0.88;
      out.aa = clamp((anim.voiceAa || vEnergy * 0.7) * boost, 0, 0.92);
      out.ih = clamp((anim.voiceIh || 0) * boost, 0, 0.72);
      out.ou = clamp((anim.voiceOu || 0) * boost, 0, 0.78);
      out.ee = clamp((anim.voiceEe || 0) * boost, 0, 0.74);
      return out;
    }
    if (!anim.speaking) {
      out.aa = 0;
      out.ih = 0;
      out.ou = 0;
      out.ee = 0;
      return out;
    }
    const seed = (anim.speakSeed || 17) * 0.071;
    const t = anim.time;
    // Syllable rhythm with natural brief pauses between words/phrases
    const phraseGate = smoothstep(-0.35, 0.25, Math.sin(t * 2.1 + seed));
    const syll = Math.max(0, Math.sin(t * 11.5 + seed * 3.1));
    const amp = syll * phraseGate * 0.58;
    const idx = Math.floor(Math.abs(t * 5.2 + seed * 11.0)) % VOWEL_KEYS.length;
    for (let i = 0; i < VOWEL_KEYS.length; i++) {
      const k = VOWEL_KEYS[i];
      out[k] = i === idx ? amp : (i === (idx + 1) % VOWEL_KEYS.length ? amp * 0.25 : 0);
    }
    return out;
  }

  updateState(patch) {
    if (!patch || typeof patch !== 'object') return;
    Object.assign(this.state, patch);
  }

  _computeBlink(dt) {
    const expr = this.state.expression;
    if (expr === 'sleep') return 1.0;
    if (expr === 'happy' || expr === 'pat') return 0.0;

    this.nextBlink -= dt;
    if (this.nextBlink <= 0 && !this.blinking) {
      this.blinking = true;
      this.blinkTimer = 0;
    }
    if (!this.blinking) return 0.0;

    this.blinkTimer += dt;
    const closeT = 0.055;
    const holdT = 0.025;
    const openT = 0.085;
    if (this.blinkTimer < closeT) return this.blinkTimer / closeT;
    if (this.blinkTimer < closeT + holdT) return 1.0;
    if (this.blinkTimer < closeT + holdT + openT) {
      return 1.0 - (this.blinkTimer - closeT - holdT) / openT;
    }
    const baseBlink = clamp(Number(this.state.blinkInterval) || 3.2, 1.8, 6.0);
    this.blinking = false;
    if (this._pendingDoubleBlink) {
      this._pendingDoubleBlink = false;
      this.nextBlink = baseBlink * (0.80 + Math.random() * 0.70);
    } else if (Math.random() < (baseBlink < 3.1 ? 0.28 : 0.16)) {
      // Natural playful double-blink (more frequent for upbeat characters)
      this._pendingDoubleBlink = true;
      this.nextBlink = 0.13;
    } else {
      this.nextBlink = baseBlink * (0.75 + Math.random() * 0.65);
    }
    return 0.0;
  }

  _updateVRM(dt, anim) {
    const vrm = this.vrm;
    if (!vrm) return;
    const hum = vrm.humanoid;
    const getBone = (name) => hum?.getNormalizedBoneNode(name);
    const s = this.signs;
    const slerpBone = VRMAController.slerpBoneEuler;

    const gazeX = anim.lookX + clamp(Number(this.state.gazeBiasX) || 0, -0.35, 0.35) * (1.0 - Math.min(1.0, Math.abs(anim.lookX)));
    const gazeY = anim.lookY + clamp(Number(this.state.gazeBiasY) || 0, -0.25, 0.25) * (1.0 - Math.min(1.0, Math.abs(anim.lookY)));
    this.lookTarget.position.set(
      gazeX * 0.85,
      (anim.mode === 'study' ? 1.08 : 1.36) + gazeY * (anim.mode === 'study' ? 0.30 : 0.55),
      2.8
    );

    this.hangPivot.rotation.z = anim.hangAngle;
    const ikWalkYawScale =
      anim.mode === 'walk' && this.vrma.oneshotName === 'walk' ? 0.72 : 1.0;
    this.modelRoot.rotation.y = anim.facingYaw * ikWalkYawScale + (this.inspectYaw || 0);
    this.modelRoot.rotation.z = 0;
    const vrmaDriven = (this.vrma.vrmaWeight + this.vrma.oneshotWeight) > 0.35;
    const sx = vrmaDriven ? 1.0 : 1 + (anim.scaleX - 1) * 0.25;
    const sy = vrmaDriven ? 1.0 : 1 + (anim.scaleY - 1) * 0.25;
    this.modelRoot.scale.set(sx, sy, sx);
    this.modelRoot.position.y = -1.38 + anim.rootY + this.groundOffset;

    const hips = getBone('hips');
    const spine = getBone('spine');
    const chest = getBone('chest') || getBone('upperChest');
    const neck = getBone('neck');
    const head = getBone('head');
    const lShoulder = getBone('leftShoulder');
    const rShoulder = getBone('rightShoulder');
    const lUpperArm = getBone('leftUpperArm');
    const rUpperArm = getBone('rightUpperArm');
    const lLowerArm = getBone('leftLowerArm');
    const rLowerArm = getBone('rightLowerArm');
    const lHand = getBone('leftHand');
    const rHand = getBone('rightHand');
    const lUpperLeg = getBone('leftUpperLeg');
    const rUpperLeg = getBone('rightUpperLeg');
    const lLowerLeg = getBone('leftLowerLeg');
    const rLowerLeg = getBone('rightLowerLeg');
    const lFoot = getBone('leftFoot');
    const rFoot = getBone('rightFoot');

    const breath = Math.sin(this.elapsed * 2.0);
    // Prefer dedicated procedural perched sit on window ledges and study reading/page-turn pose
    const preferProceduralSit = anim.mode === 'sit' && anim.perched;
    const modeHasMocap =
      !preferProceduralSit &&
      STATE_MOCAP_MODES.has(anim.mode) &&
      this.vrma.hasAvailableClip(anim.mode);

    if (modeHasMocap) {
      if (this.vrma.oneshotName !== anim.mode && !this.vrma.isPending(anim.mode)) {
        this.vrma.startClip(anim.mode, 4.0, true);
      }
      if (anim.mode === 'walk' && this.vrma.oneshotAction && this.vrma.oneshotName === 'walk') {
        this.vrma.oneshotAction.timeScale = clamp(0.58 + (anim.walkAmp || 0) * 0.62, 0.48, 1.35);
      }
    } else if (this.vrma.oneshotAction) {
      this.vrma.oneshotAction.timeScale = 1.0;
      if (STATE_MOCAP_MODES.has(anim.mode)) {
        this.vrma.stopOneshot();
      } else if (anim.mode === 'idle') {
        if (STATE_MOCAP_MODES.has(this.vrma.oneshotName)) {
          this.vrma.stopOneshot();
        } else {
          this.vrma.oneshotRemaining -= dt;
          if (this.vrma.oneshotRemaining <= 0.24) {
            this.vrma.stopOneshot();
          }
        }
      }
    }

    // CRITICAL: Undo previous frame's additive mouse-tracking quaternion BEFORE
    // AnimationMixer updates, and reset head/neck to identity when the active VRMA
    // clip does not animate them (e.g. idle_loop.vrma has no `head` track!).
    // Prevents frame-over-frame rotation accumulation (360-deg head spin bug!).
    if (neck) {
      if (this.vrma.hasActiveTrack('neck')) {
        _invQuat.copy(this._lastNeckAdd).invert();
        neck.quaternion.premultiply(_invQuat);
      } else {
        neck.quaternion.identity();
      }
    }
    if (head) {
      if (this.vrma.hasActiveTrack('head')) {
        _invQuat.copy(this._lastHeadAdd).invert();
        head.quaternion.premultiply(_invQuat);
      } else {
        head.quaternion.identity();
      }
    }
    this._lastNeckAdd.identity();
    this._lastHeadAdd.identity();

    if (
      anim.mode === 'idle' &&
      !anim.performing &&
      !this.idleMicroName &&
      !this.vrma.oneshotAction &&
      (this.state.landSquash || 0) < 0.01
    ) {
      this.nextIdleVariation -= dt;
      if (this.nextIdleVariation <= 0) {
        // Gentle periodic bow/relax only (avoid extreme 118-deg lookaround.vrma neck twist)
        this.nextIdleVariation = 22.0 + Math.random() * 12.0;
        if (this.vrma.hasAvailableClip('bow') && !this.vrma.isPending('bow')) {
          this.vrma.startClip('bow', 3.2, false);
        }
      }
    }

    const hasOneshotVrma = Boolean(this.vrma.oneshotAction);
    this.vrma.oneshotWeight = damp(this.vrma.oneshotWeight, hasOneshotVrma ? 1.0 : 0.0, 9.0, dt);

    // Smoothly blend procedural idle micro-actions & interaction reactions into idle_loop.vrma
    let microEnv = 0;
    if (this.idleMicroName && this.idleMicroDuration > 0) {
      const mp = clamp(this.idleMicroTime / this.idleMicroDuration, 0, 1);
      microEnv = smoothstep(0.0, 0.22, mp) * (1.0 - smoothstep(0.78, 1.0, mp));
    }
    const musicDuck =
      anim.musicActive && (anim.musicEnergy || 0) > 0.04
        ? clamp((anim.musicEnergy || 0) * 0.92, 0, 0.90)
        : 0;
    const reactDuck = clamp(
      (anim.patIntensity || 0) * 0.30 +
        (anim.interactionPulse || 0) * 0.56 +
        (anim.speaking ? 0.14 : 0),
      0,
      0.72
    );

    const useVrmaIdle =
      Boolean(this.vrma.mixer) &&
      Boolean(this.vrma.idleAction) &&
      anim.mode === 'idle' &&
      !anim.performing &&
      !hasOneshotVrma &&
      (this.state.landSquash || 0) < 0.01;
    const targetIdleWeight = useVrmaIdle
      ? clamp(1.0 - Math.max(microEnv * 0.88, reactDuck, musicDuck), 0.06, 1.0)
      : 0.0;
    this.vrma.vrmaWeight = damp(this.vrma.vrmaWeight, targetIdleWeight, 7.5, dt);

    if (this.vrma.mixer) {
      if (this.vrma.idleAction) {
        this.vrma.idleAction.timeScale = clamp(Number(this.state.idleTempo) || 1.0, 0.65, 1.45);
        this.vrma.idleAction.setEffectiveWeight(this.vrma.vrmaWeight);
      }
      this.vrma.mixer.update(dt);
    }

    const totalVrma = clamp(this.vrma.vrmaWeight + this.vrma.oneshotWeight, 0.0, 1.0);
    const proc = 1.0 - totalVrma;

    if (proc > 0.02) {
      // Restore non-driven humanoid bones (upperChest, fingers, toes, hips.z) to rest pose
      this.vrma.restoreNonProceduralBones(vrm, proc);

      const spineGain = clamp(anim.spineSwayGain ?? 1.0, 0.0, 2.0);
      if (hips) {
        hips.position.x = MathUtils.lerp(hips.position.x, this.vrma._hipsRestPos.x + anim.hipX * spineGain, proc);
        hips.position.y = MathUtils.lerp(hips.position.y, this.vrma._hipsRestPos.y + anim.hipY, proc);
        slerpBone(hips, 0, anim.spineYaw * 0.42 * spineGain, s.spineRollZ * anim.spineRoll * 0.42 * spineGain, proc);
      }
      if (spine) {
        slerpBone(
          spine,
          s.spineFwdX * (anim.spineFwd * spineGain + breath * 0.015 * spineGain),
          anim.spineYaw * 0.58 * spineGain,
          s.spineRollZ * anim.spineRoll * 0.58 * spineGain,
          proc
        );
      }
      if (chest) {
        slerpBone(chest, s.spineFwdX * (breath * 0.022 * spineGain), 0, s.spineRollZ * anim.spineRoll * 0.25 * spineGain, proc);
      }
      if (neck) {
        slerpBone(
          neck,
          s.spineFwdX * (anim.headPitch * 0.42),
          anim.headYaw * 0.42,
          s.spineRollZ * anim.headRoll * 0.35,
          proc
        );
      }
      if (head) {
        slerpBone(
          head,
          s.spineFwdX * (anim.headPitch * 0.52),
          anim.headYaw * 0.52,
          s.spineRollZ * anim.headRoll * 0.35,
          proc
        );
      }
      if (lShoulder) {
        slerpBone(lShoulder, 0, 0, s.lShoulderUpZ * anim.lShoulderUp, proc);
      }
      if (rShoulder) {
        slerpBone(rShoulder, 0, 0, s.rShoulderUpZ * anim.rShoulderUp, proc);
      }
      if (lUpperArm) {
        // Project forward arm swing cleanly onto sin/cos(armDown) so raising arms overhead
        // (wave / stretch / jump / dance) NEVER flips backward behind the head!
        const sinL = Math.sin(anim.lArmDown);
        const cosL = Math.cos(anim.lArmDown);
        const rxL = s.lArmFwdX * anim.lArmFwd * sinL;
        const ryL = s.lArmHorizY * (anim.lArmHoriz + anim.lArmFwd * Math.max(0, cosL) * 0.55);
        slerpBone(lUpperArm, rxL, ryL, s.lArmDownZ * anim.lArmDown, proc, 'XYZ');
      }
      if (rUpperArm) {
        const sinR = Math.sin(anim.rArmDown);
        const cosR = Math.cos(anim.rArmDown);
        const rxR = s.rArmFwdX * anim.rArmFwd * sinR;
        const ryR = s.rArmHorizY * (anim.rArmHoriz + anim.rArmFwd * Math.max(0, cosR) * 0.55);
        slerpBone(rUpperArm, rxR, ryR, s.rArmDownZ * anim.rArmDown, proc, 'XYZ');
      }
      if (lLowerArm) {
        // Pure anatomical 1-DOF elbow hinge (prevents unnatural lateral Z-axis forearm bending)
        slerpBone(lLowerArm, 0, s.lElbowInY * clamp(anim.lElbowIn, 0.04, 1.88), 0, proc);
      }
      if (rLowerArm) {
        slerpBone(rLowerArm, 0, s.rElbowInY * clamp(anim.rElbowIn, 0.04, 1.88), 0, proc);
      }
      if (lHand) {
        slerpBone(lHand, 0, s.lElbowInY * anim.lWristY, s.lArmDownZ * anim.lWristZ, proc);
      }
      if (rHand) {
        slerpBone(rHand, 0, s.rElbowInY * anim.rWristY, s.rArmDownZ * anim.rWristZ, proc);
      }
      if (lUpperLeg) {
        slerpBone(lUpperLeg, s.lThighFwdX * anim.lThighFwd, 0, s.lThighOutZ * anim.lThighOut, proc);
      }
      if (rUpperLeg) {
        slerpBone(rUpperLeg, s.rThighFwdX * anim.rThighFwd, 0, s.rThighOutZ * anim.rThighOut, proc);
      }
      if (lLowerLeg) {
        slerpBone(lLowerLeg, s.lKneeBackX * Math.max(0, anim.lKneeBack), 0, 0, proc);
      }
      if (rLowerLeg) {
        slerpBone(rLowerLeg, s.rKneeBackX * Math.max(0, anim.rKneeBack), 0, 0, proc);
      }
      if (lFoot) {
        slerpBone(lFoot, s.lFootDownX * anim.lFootDown, 0, 0, proc);
      }
      if (rFoot) {
        slerpBone(rFoot, s.rFootDownX * anim.rFootDown, 0, 0, proc);
      }
    }

    // Dynamic anatomical finger curl — yields whenever the active VRMA clip animates fingers directly
    const vrmaDrivesFingers =
      this.vrma.hasActiveTrack('leftIndexProximal') || this.vrma.hasActiveTrack('rightIndexProximal');
    const fingerBlend = vrmaDrivesFingers
      ? proc
      : hasOneshotVrma
        ? proc
        : Math.max(proc, 0.48 * this.vrma.vrmaWeight);
    if (fingerBlend > 0.02) {
      this.fingerCurl = damp(this.fingerCurl, this._targetFingerCurl(anim), 11.0, dt);
      this._curlFingersNaturally(vrm, this.fingerCurl, fingerBlend);
    }

    // Gentle additive quaternion mouse head-tracking + strict anatomical neck/head limiter
    const headGain = clamp(anim.headTrackGain ?? 1.0, 0.0, 2.0);
    const lookWeight =
      anim.mode === 'sleep'
        ? 0.0
        : anim.mode === 'study'
          ? 0.24
          : (hasOneshotVrma || anim.performing)
            ? 0.30
            : 1.0;
    const addYaw = anim.lookX * 0.20 * lookWeight * headGain;
    const addPitch = -anim.lookY * 0.12 * lookWeight * headGain;
    if (Math.abs(addYaw) > 1e-4 || Math.abs(addPitch) > 1e-4) {
      if (neck) {
        _addEuler.set(s.spineFwdX * (addPitch * 0.40), addYaw * 0.40, 0, 'YXZ');
        _addQuat.setFromEuler(_addEuler);
        neck.quaternion.premultiply(_addQuat);
        this._lastNeckAdd.copy(_addQuat);
      }
      if (head) {
        _addEuler.set(s.spineFwdX * (addPitch * 0.55), addYaw * 0.55, 0, 'YXZ');
        _addQuat.setFromEuler(_addEuler);
        head.quaternion.premultiply(_addQuat);
        this._lastHeadAdd.copy(_addQuat);
      }
    }

    // Clamp final composed neck & head rotations to natural anime comfort angles
    // (neck: yaw +-15 deg, pitch +-14 deg, roll +-10 deg; head: yaw +-18 deg, pitch +-17 deg, roll +-12 deg)
    if (neck) {
      clampBoneRotationYXZ(neck.quaternion, 0.26, 0.24, 0.24, 0.18);
    }
    if (head) {
      clampBoneRotationYXZ(head.quaternion, 0.32, 0.28, 0.30, 0.22);
    }

    // Exact 3D 2-Bone Analytical IK for feeding (passes modelRoot for VRM 0.x/1.0 correctness)
    let feedingIK = null;
    if (anim.mode === 'eat' && !this.vrma.oneshotAction) {
      feedingIK = applyFeedingIK(vrm, {
        foodId: anim.foodId,
        eatProgress: anim.eatProgress,
        foodSpicy: anim.foodSpicy,
        time: anim.time,
        modelRoot: this.modelRoot,
      });
    }

    // Smooth facial expressions + real-time speaking lip-sync + pat warmth
    const em = vrm.expressionManager;
    if (em) {
      const oneshotName = this.vrma.oneshotName;
      const isSingingClip = oneshotName === 'sing' && this.vrma.oneshotWeight > 0.2;
      const oneshotHappy =
        ONESHOT_HAPPY_SET.has(oneshotName) ||
        oneshotName === 'sing' ||
        oneshotName === 'idol_dance' ||
        oneshotName === 'greet' ||
        oneshotName === 'baozi';
      const lip = this._computeLipSync(anim);
      // Melodic anime singing lip-sync when performing a dedicated singing VRMA clip
      if (isSingingClip) {
        const st = anim.time * 5.2;
        const phrase = Math.max(0, Math.sin(st * 0.45) * 0.55 + 0.55);
        lip.aa = Math.max(lip.aa, Math.max(0, Math.sin(st)) * 0.72 * phrase);
        lip.ih = Math.max(lip.ih, Math.max(0, Math.sin(st + 1.8)) * 0.42 * phrase);
        lip.ou = Math.max(lip.ou, Math.max(0, Math.cos(st * 0.85)) * 0.46 * phrase);
        lip.ee = Math.max(lip.ee, Math.max(0, Math.sin(st * 1.3 + 0.9)) * 0.34 * phrase);
      }
      const pat = anim.patIntensity || 0;
      const zPulse = anim.interactionPulse || 0;
      const zName = anim.interactionZone || '';
      const zoneHappy =
        zName === 'head_top' ? zPulse * 0.90
        : zName === 'belly' ? zPulse * 0.80
        : zName === 'cheek' ? zPulse * 0.32
        : 0;
      const zoneSurprised =
        zName === 'cheek' ? zPulse * 0.58
        : zName === 'belly' ? zPulse * 0.42
        : zName === 'dizzy' ? zPulse * 0.85
        : 0;
      const zoneRelaxed = zName === 'head_top' ? zPulse * 0.52 : 0;
      // Synchronized anime bite mouth-opening during `eat_rice` (opens right as chopsticks bring rice to mouth!)
      let eatRiceAa = 0;
      const isEatRiceClip = oneshotName === 'eat_rice' && this.vrma.oneshotWeight > 0.2;
      if (isEatRiceClip) {
        const oa = this.vrma.oneshotAction;
        const dur = oa?.getClip?.()?.duration || 4.2;
        const p = dur > 0 ? clamp((oa?.time || 0) / dur, 0, 1) : 0;
        const b1 = Math.sin(clamp((p - 0.30) / 0.24, 0, 1) * Math.PI);
        const b2 = Math.sin(clamp((p - 0.65) / 0.22, 0, 1) * Math.PI);
        eatRiceAa = Math.max(b1, b2) * 0.88;
      }
      const aaTarget = feedingIK
        ? feedingIK.mouthOpen
        : Math.max(anim.mouthOpen, lip.aa, eatRiceAa);
      const exprTargets = [
        ['happy', feedingIK
          ? feedingIK.happy
          : isEatRiceClip
            ? Math.max(0.18, (1.0 - eatRiceAa) * 0.42)
            : Math.min(1.0, Math.max(
                zoneHappy,
                (oneshotHappy || anim.expression === 'happy' || anim.expression === 'pat')
                  ? Math.max(0.75, 0.85 * Math.max(1.0, pat))
                  : pat * 0.72
              ))],
        ['angry', feedingIK
          ? feedingIK.angry
          : (oneshotName === 'rage' || anim.expression === 'angry' || anim.expression === 'rage') ? 0.90 : 0.0],
        ['sad', anim.expression === 'sad' ? 0.85 : 0.0],
        ['surprised', feedingIK
          ? feedingIK.surprised
          : Math.min(1.0, Math.max(
              zoneSurprised,
              (oneshotName === 'surprised' || anim.expression === 'hit' || anim.mode === 'drag') ? 0.72 : 0.0
            ))],
        ['relaxed', (anim.mode === 'sleep' || oneshotName === 'stretch')
          ? 0.85
          : Math.min(1.0, (anim.mode === 'study' ? 0.20 : 0.0) + pat * 0.45 + zoneRelaxed)],
        ['blink', anim.mode === 'sleep' ? 1.0 : anim.blink],
        ['aa', aaTarget],
        ['ih', feedingIK ? 0 : lip.ih],
        ['ou', feedingIK ? 0 : lip.ou],
        ['ee', feedingIK ? 0 : lip.ee],
      ];
      for (let i = 0; i < exprTargets.length; i++) {
        const k = exprTargets[i][0];
        const targetVal = exprTargets[i][1];
        const cur = this._vrmExpressions[k] ?? 0;
        const speed = k === 'blink' ? 28 : (k === 'aa' || k === 'ih' || k === 'ou' || k === 'ee') ? 22 : 10;
        const next = damp(cur, targetVal, speed, dt);
        this._vrmExpressions[k] = next;
        try {
          em.setValue(k, next);
        } catch (_) {}
      }
    }

    // Inject live drag/walk wind, fall updraft, and gentle ambient breeze into hair & skirt SpringBones
    this._updateSpringBoneForces(anim);

    vrm.update(dt);
    this._updateVrmTailWave(dt, anim);
    this._updateLivingVRMEyes(dt, vrm, anim);
    this._updateGroundingAndShadows(dt, vrm, anim);
    this.foodProp.update(
      this.state,
      vrm,
      null,
      anim,
      feedingIK ? feedingIK.foodWorldPos : null,
      feedingIK ? feedingIK.biteStep : null
    );
    this.bookProp.update(dt, anim, vrm, null, this.modelRoot);
    this.headphoneProp.update(dt, anim, vrm, null, this.modelRoot);
    this.coffeeProp.update(dt, anim, this._currentHourFloat(), this.modelRoot);
    this.accessories3d.update(dt, anim, { vrm, modelRoot: this.modelRoot });
    if (this.stageProps) {
      const activeAct = this.vrma.oneshotName || anim.performName || '';
      this.stageProps.update(dt, anim, vrm, activeAct, this.modelRoot);
    }
  }

  _stepEyeSaccade(dt, anim) {
    if (!this._eyeSaccade) {
      this._eyeSaccade = { x: 0, y: 0, tx: 0, ty: 0, timer: 1.4, gx: 0, gy: 0 };
    }
    const sc = this._eyeSaccade;
    sc.timer -= dt;
    if (sc.timer <= 0) {
      // Natural organic micro-saccade glances so eyes never stare frozen like a statue
      const idleCalm = (anim.mode === 'idle' || anim.mode === 'sit' || anim.mode === 'study');
      sc.timer = idleCalm ? (1.3 + Math.random() * 2.2) : (0.9 + Math.random() * 1.4);
      if (Math.random() < 0.35) {
        sc.tx = 0;
        sc.ty = 0;
      } else {
        sc.tx = (Math.random() * 2 - 1) * 0.22;
        sc.ty = (Math.random() * 2 - 1) * 0.12;
      }
    }
    sc.x = damp(sc.x, sc.tx, 9.5, dt);
    sc.y = damp(sc.y, sc.ty, 9.5, dt);
    const targetX = clamp((anim.lookX || 0) + sc.x, -1, 1);
    const targetY = clamp((anim.lookY || 0) + sc.y + (anim.mode === 'study' ? -0.35 : 0), -1, 1);
    sc.gx = damp(sc.gx, targetX, 9.5, dt);
    sc.gy = damp(sc.gy, targetY, 9.5, dt);
    return sc;
  }

  _updateLivingVRMEyes(dt, vrm, anim) {
    const hum = vrm?.humanoid;
    if (!hum) return;
    const lEye = hum.getNormalizedBoneNode('leftEye');
    const rEye = hum.getNormalizedBoneNode('rightEye');
    if (!lEye && !rEye) return;
    const sc = this._stepEyeSaccade(dt, anim);
    const closed = anim.mode === 'sleep' || (anim.blink || 0) > 0.85;
    const yaw = closed ? 0 : sc.gx * 0.26;
    const pitch = closed ? 0 : -sc.gy * 0.16;
    const qEye = new Quaternion().setFromEuler(new Euler(pitch, yaw, 0, 'YXZ'));
    if (lEye) lEye.quaternion.slerp(qEye, Math.min(1, dt * 18));
    if (rEye) rEye.quaternion.slerp(qEye, Math.min(1, dt * 18));
  }

  _discoverGLBEyeNodes(root) {
    if (!root) return null;
    const eyes = [];
    root.traverse((obj) => {
      const n = String(obj.name || '');
      if (/^(moli_)?eye_[lr]$/i.test(n) || /^eye[lr]$/i.test(n)) {
        eyes.push({ node: obj, restQuat: obj.quaternion.clone() });
      }
    });
    return eyes.length > 0 ? eyes : null;
  }

  _updateLivingGLBEyes(dt, anim) {
    const eyes = this.glbEyeNodes;
    if (!eyes || eyes.length === 0) return;
    const sc = this._stepEyeSaccade(dt, anim);
    const closed = anim.mode === 'sleep' || (anim.blink || 0) > 0.85;
    const yaw = closed ? 0 : sc.gx * 0.22;
    const pitch = closed ? 0 : -sc.gy * 0.14;
    const qAdd = new Quaternion().setFromEuler(new Euler(pitch, yaw, 0, 'YXZ'));
    for (let i = 0; i < eyes.length; i++) {
      const item = eyes[i];
      item.node.quaternion.copy(item.restQuat).multiply(qAdd);
    }
  }

  _updateGroundingAndShadows(dt, vrm, anim) {
    const hum = vrm.humanoid;
    const lf = hum?.getNormalizedBoneNode('leftFoot');
    const rf = hum?.getNormalizedBoneNode('rightFoot');
    const airborne =
      anim.mode === 'drag' ||
      anim.mode === 'fall' ||
      anim.mode === 'sit' ||
      anim.mode === 'sleep' ||
      (anim.mode === 'study' && anim.perched) ||
      this.vrma.oneshotName === 'jump' ||
      this.vrma.oneshotName === 'idol_dance' ||
      this.vrma.oneshotName === 'baozi' ||
      this.performName === 'jump';

    this.modelRoot.updateMatrixWorld(true);

    const hasFeet = Boolean(lf && rf);
    if (hasFeet) {
      lf.getWorldPosition(_pL);
      rf.getWorldPosition(_pR);
      const currentLowestSole = Math.min(_pL.y, _pR.y) - this.soleOffset;
      const unpinnedLowestSole = currentLowestSole - this.groundOffset;
      const dynamicStep = anim.mode === 'walk' || anim.mode === 'rage' || anim.performName === 'dance';
      const maxPull = dynamicStep ? 0.10 : 0.16;
      const dampRate = dynamicStep ? 4.5 : 8.0;
      const rawTarget = airborne ? 0 : clamp(-unpinnedLowestSole, -maxPull, maxPull);
      if (Math.abs(rawTarget - this.groundOffset) > 0.004 || airborne) {
        this.groundOffset = damp(this.groundOffset, rawTarget, dampRate, dt);
      }
    } else {
      this.groundOffset = damp(this.groundOffset, 0, 8, dt);
    }

    this.modelRoot.position.y = -1.38 + anim.rootY + this.groundOffset;
    this.modelRoot.updateMatrixWorld(true);

    if (hasFeet && anim.mode !== 'drag' && anim.mode !== 'fall') {
      lf.getWorldPosition(_pL);
      rf.getWorldPosition(_pR);
      const lH = Math.max(0, _pL.y - this.soleOffset);
      const rH = Math.max(0, _pR.y - this.soleOffset);
      const lAlpha = clamp(1.0 - lH / 0.22, 0, 1) * 0.72;
      const rAlpha = clamp(1.0 - rH / 0.22, 0, 1) * 0.72;
      this.lFootShadow.visible = lAlpha > 0.02;
      this.rFootShadow.visible = rAlpha > 0.02;
      this.lFootShadow.position.set(_pL.x, 0.006, _pL.z + 0.02);
      this.rFootShadow.position.set(_pR.x, 0.006, _pR.z + 0.02);
      this.lFootShadow.material.opacity = lAlpha;
      this.rFootShadow.material.opacity = rAlpha;
      const lS = 0.85 + (1 - clamp(lH / 0.22, 0, 1)) * 0.20;
      const rS = 0.85 + (1 - clamp(rH / 0.22, 0, 1)) * 0.20;
      this.lFootShadow.scale.set(lS, lS, 1);
      this.rFootShadow.scale.set(rS, rS, 1);
      this.shadowMesh.position.set((_pL.x + _pR.x) * 0.5, 0.003, (_pL.z + _pR.z) * 0.5);
    } else {
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
    }
  }

  _animate() {
    this.rafId = 0;
    if (this.paused) {
      return;
    }
    const now = performance.now();
    const dt = Math.min(0.05, Math.max(0.001, (now - this.lastNow) / 1000));
    this.lastNow = now;
    this.elapsed += dt;

    const st = this.state;
    const mode = st.mode || 'idle';
    const t = this.elapsed;

    if (mode !== this.lastMode) {
      this.lastMode = mode;
      this.modeElapsed = 0;
    } else {
      this.modeElapsed += dt;
    }

    this._applyCircadianLighting(false);

    this.lookX = damp(this.lookX, clamp(st.lookX || 0, -1, 1), 8.5, dt);
    this.lookY = damp(this.lookY, clamp(st.lookY || 0, -1, 1), 8.5, dt);
    this.patIntensity = damp(this.patIntensity, st.patIntensity || 0, 9.0, dt);
    this.interactionPulse = damp(this.interactionPulse, clamp(st.interactionPulse || 0, 0, 1), 11.0, dt);

    // Velocity-integrated walk phase eliminates foot sliding on start/turn/stop
    if (mode === 'walk') {
      const petH = Math.max(80, Number(st.petHeight) || 216);
      const pxPerWorldUnit = petH / 1.64;
      const worldSpeed = Math.abs(st.vx || 0) / pxPerWorldUnit;
      // 1 full gait cycle (2*PI) = 2 steps (~0.94 world units)
      this.walkPhase += worldSpeed * 6.68 * dt;
      this.walkAmp = damp(this.walkAmp, clamp(worldSpeed / 0.56, 0, 1.25), 11.0, dt);
    } else {
      this.walkAmp = damp(this.walkAmp, 0, 10.0, dt);
    }

    if (this.performName && mode !== 'idle') {
      this.performName = '';
      this.performTime = 0;
      this.performDuration = 0;
    }

    let performing = false;
    if (this.performName) {
      this.performTime += dt;
      if (this.performTime >= this.performDuration) {
        this.performName = '';
        this.performTime = 0;
        this.performDuration = 0;
      } else {
        performing = true;
      }
    }

    const targetHang =
      mode === 'drag'
        ? clamp(-(st.vx || 0) * 0.00042, -0.36, 0.36)
        : mode === 'fall'
          ? clamp((st.vx || 0) * 0.00018, -0.16, 0.16)
          : 0.0;
    const hangStiff = mode === 'drag' ? 30.0 : 58.0;
    const hangDamp = mode === 'drag' ? 6.2 : 12.0;
    const hangAccel = (targetHang - this.hangAngle) * hangStiff - this.hangVel * hangDamp;
    this.hangVel += hangAccel * dt;
    this.hangAngle = clamp(this.hangAngle + this.hangVel * dt, -0.42, 0.42);

    // Procedural idle micro-action scheduler (runs alongside & smoothly blends with idle_loop.vrma)
    if (mode !== 'idle' || performing || this.vrma.oneshotAction) {
      this.idleMicroName = '';
      this.idleMicroTime = 0;
      this.idleMicroDuration = 0;
    } else if (this.idleMicroName) {
      this.idleMicroTime += dt;
      if (this.idleMicroTime >= this.idleMicroDuration) {
        this.idleMicroName = '';
        this.idleMicroTime = 0;
        this.idleMicroDuration = 0;
        this.nextIdleMicro = 7.5 + Math.random() * 6.0;
      }
    } else {
      this.nextIdleMicro -= dt;
      if (this.nextIdleMicro <= 0 && IDLE_MICRO_NAMES.length > 0) {
        this.idleMicroName = IDLE_MICRO_NAMES[Math.floor(Math.random() * IDLE_MICRO_NAMES.length)];
        this.idleMicroTime = 0;
        this.idleMicroDuration = 2.4 + Math.random() * 1.1;
      }
    }

    const landSquash = clamp(st.landSquash || 0, 0, 0.2);
    const { pose: targetPose, performExpr } = evaluateFramePose({
      mode,
      t,
      modeElapsed: this.modeElapsed,
      lookX: this.lookX,
      lookY: this.lookY,
      vx: st.vx || 0,
      direction: st.direction ?? 1,
      walkPhase: this.walkPhase,
      walkAmp: this.walkAmp,
      perched: Boolean(st.perched),
      hangAngle: this.hangAngle,
      landSquash,
      patIntensity: this.patIntensity,
      interactionZone: st.interactionZone || '',
      interactionPulse: this.interactionPulse,
      interactionSide: st.interactionSide ?? 1,
      eatProgress: st.eatProgress || 0,
      foodId: st.foodId || '',
      foodSpicy: Boolean(st.foodSpicy),
      speaking: Boolean(st.speaking),
      speakSeed: st.speakSeed || 0,
      musicActive: Boolean(st.musicActive),
      musicEnergy: clamp(st.musicEnergy || 0, 0, 1),
      musicBeat: clamp(st.musicBeat || 0, 0, 1),
      typingActive: Boolean(st.typingActive),
      typingCadence: clamp(st.typingCadence || 0, 0, 1),
      typingPulse: clamp(st.typingPulse || 0, 0, 1),
      edgePeek: Number(st.edgePeek) || 0,
      performName: this.performName,
      performTime: this.performTime,
      performDuration: this.performDuration,
      performVariant: this.performVariant || 0,
      idleMicroName: this.idleMicroName,
      idleMicroTime: this.idleMicroTime,
      idleMicroDuration: this.idleMicroDuration,
    });
    const sm = this.poseSmoother.step(targetPose, dt);

    const anim = this._animFrame;
    anim.time = t;
    anim.mode = mode;
    anim.perched = Boolean(st.perched);
    anim.walkPhase = this.walkPhase;
    anim.walkAmp = this.walkAmp;
    anim.interactionZone = st.interactionZone || '';
    anim.interactionPulse = this.interactionPulse;
    anim.interactionSide = st.interactionSide ?? 1;
    anim.performing = performing;
    anim.performName = this.performName;
    anim.performTime = this.performTime;
    anim.performDuration = this.performDuration;
    anim.speaking = Boolean(st.speaking);
    anim.speakSeed = st.speakSeed || 0;
    anim.voiceEnergy = clamp(st.voiceEnergy || 0, 0, 1);
    anim.voiceAa = clamp(st.voiceAa || 0, 0, 1);
    anim.voiceIh = clamp(st.voiceIh || 0, 0, 1);
    anim.voiceOu = clamp(st.voiceOu || 0, 0, 1);
    anim.voiceEe = clamp(st.voiceEe || 0, 0, 1);
    anim.musicActive = Boolean(st.musicActive);
    anim.musicEnergy = clamp(st.musicEnergy || 0, 0, 1);
    anim.musicBeat = clamp(st.musicBeat || 0, 0, 1);
    anim.typingActive = Boolean(st.typingActive);
    anim.typingCadence = clamp(st.typingCadence || 0, 0, 1);
    anim.typingPulse = clamp(st.typingPulse || 0, 0, 1);
    anim.edgePeek = Number(st.edgePeek) || 0;
    anim.headTrackGain = clamp(st.headTrackGain ?? 1.0, 0.0, 2.0);
    anim.spineSwayGain = clamp(st.spineSwayGain ?? 1.0, 0.0, 2.0);
    anim.windStrength = clamp(st.windStrength ?? 1.0, 0.0, 2.5);
    anim.affectionAccessories = Array.isArray(st.affectionAccessories) ? st.affectionAccessories : [];
    if (this.outfitController) {
      const hasBackWing = anim.affectionAccessories.some((id) => id === 'idol_wings' || id === 'angel_wings');
      this.outfitController.setBackWingActive(hasBackWing);
      if (st.meshOverrides && typeof st.meshOverrides === 'object') {
        this.outfitController.setMeshOverrides(st.meshOverrides);
      }
    }
    const lipPreview = this._computeLipSync(anim);
    anim.lipOpen = clamp(
      Math.max(anim.voiceEnergy * 0.92, lipPreview.aa, lipPreview.ou * 0.85, lipPreview.ee * 0.65, lipPreview.ih * 0.55),
      0,
      1
    );
    anim.lipWidth = clamp(1.0 + (lipPreview.ee + lipPreview.ih) * 0.32 - lipPreview.ou * 0.26, 0.74, 1.26);
    anim.patIntensity = this.patIntensity;
    anim.landSquash = landSquash;
    anim.foodId = st.foodId || '';
    anim.eatProgress = st.eatProgress || 0;
    anim.foodSpicy = Boolean(st.foodSpicy);
    anim.expression = performExpr || (this.patIntensity > 0.25 ? 'pat' : (st.expression || 'normal'));
    anim.blink = this._computeBlink(dt);
    anim.mouthOpen = sm.mouthOpen;
    anim.lookX = this.lookX;
    anim.lookY = this.lookY;
    anim.vx = st.vx || 0;
    anim.vy = st.vy || 0;
    anim.facingYaw = sm.facingYaw;
    anim.bodyTiltZ = sm.bodyTiltZ;
    anim.hangAngle = this.hangAngle;
    anim.hipX = sm.hipX;
    anim.hipY = sm.hipY;
    anim.rootY = sm.rootY;
    anim.spineFwd = sm.spineFwd;
    anim.spineYaw = sm.spineYaw;
    anim.spineRoll = sm.spineRoll;
    anim.headYaw = sm.headYaw;
    anim.headPitch = sm.headPitch;
    anim.headRoll = sm.headRoll;
    anim.lShoulderUp = sm.lShoulderUp;
    anim.rShoulderUp = sm.rShoulderUp;
    anim.lArmDown = sm.lArmDown;
    anim.rArmDown = sm.rArmDown;
    anim.lArmFwd = sm.lArmFwd;
    anim.rArmFwd = sm.rArmFwd;
    anim.lArmHoriz = sm.lArmHoriz;
    anim.rArmHoriz = sm.rArmHoriz;
    anim.lElbowIn = sm.lElbowIn;
    anim.rElbowIn = sm.rElbowIn;
    anim.lElbowUp = sm.lElbowUp;
    anim.rElbowUp = sm.rElbowUp;
    anim.lWristZ = sm.lWristZ;
    anim.rWristZ = sm.rWristZ;
    anim.lWristY = sm.lWristY;
    anim.rWristY = sm.rWristY;
    anim.lThighFwd = sm.lThighFwd;
    anim.rThighFwd = sm.rThighFwd;
    anim.lThighOut = sm.lThighOut;
    anim.rThighOut = sm.rThighOut;
    anim.lKneeBack = sm.lKneeBack;
    anim.rKneeBack = sm.rKneeBack;
    anim.lFootDown = sm.lFootDown;
    anim.rFootDown = sm.rFootDown;
    anim.scaleX = clamp(st.tapScaleX || 1, 0.85, 1.15);
    anim.scaleY = clamp(st.tapScaleY || 1, 0.85, 1.15);

    const targetShadow =
      (mode === 'drag' || mode === 'fall')
        ? 0.0
        : (st.perched ? 0.14 : (mode === 'sit' || mode === 'sleep' ? 0.24 : 0.34));
    this.shadowOpacity = damp(this.shadowOpacity, targetShadow, 10, dt);
    this.shadowMesh.material.opacity = this.shadowOpacity;
    const shadowPulse = 1.0 + Math.sin(t * 2.0) * 0.03;
    this.shadowMesh.scale.set(shadowPulse, shadowPulse, 1);

    if (this.vrm) {
      this._updateVRM(dt, anim);
    } else if (this.glbRoot) {
      this._updateGLB(dt, anim);
    } else if (this.live2d && this.live2d.active) {
      this.shadowMesh.visible = false;
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
      this.live2d.update(dt, anim, this.viewPad);
      this.bookProp.hide();
      this.foodProp.hide();
      this.headphoneProp.update(dt, anim, null, null, null);
      this.coffeeProp.update(dt, anim, this._currentHourFloat(), null);
      this.accessories3d.update(dt, anim, { live2dActive: true });
    } else if (this.anime25d) {
      this.shadowMesh.visible = true;
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
      this.hangPivot.rotation.z = anim.hangAngle * 0.45;
      this.modelRoot.position.y = -1.38;
      this.anime25d.update(dt, anim);
      this.foodProp.update(this.state, null, this.anime25d, anim);
      this.bookProp.update(dt, anim, null, this.anime25d, this.modelRoot);
      this.headphoneProp.update(dt, anim, null, this.anime25d, this.modelRoot);
      this.coffeeProp.update(dt, anim, this._currentHourFloat(), this.modelRoot);
      this.accessories3d.update(dt, anim, { anime25d: this.anime25d, modelRoot: this.modelRoot });
    }

    if (this.outfitController) {
      this.outfitController.update(dt, this.modelRoot);
    }

    if (this._contextLost) {
      return;
    }

    this.renderer.render(this.scene, this.camera);
    this._stepFadeIn(dt);

    // Adaptive power-saving frame scheduling: every rAF renders cleanly (zero blanking)
    const isActive =
      this._fadeActive ||
      Boolean(this.outfitController && this.outfitController._vfxTimer >= 0) ||
      Boolean(this.performName) ||
      Boolean(this.idleMicroName) ||
      Boolean(this.vrma.oneshotAction) ||
      Boolean(st.speaking) ||
      Boolean(st.musicActive) ||
      Boolean(st.typingActive) ||
      Boolean(st.edgePeek) ||
      (st.voiceEnergy || 0) > 0.01 ||
      mode === 'study' ||
      this.interactionPulse > 0.02 ||
      (this.state.patIntensity || 0) > 0.05 ||
      (this.state.landSquash || 0) > 0.01 ||
      ACTIVE_MODES.has(mode);
    const qp = this._qualityProfile;
    const nextDelayMs =
      mode === 'sleep' && !this._fadeActive
        ? qp.sleepDelayMs
        : isActive
          ? qp.activeDelayMs
          : qp.idleDelayMs;
    this._scheduleNextFrame(nextDelayMs);
  }
}

let stage = null;
try {
  stage = new DesklingStage3D();
} catch (err) {
  console.error('DesklingStage3D init failed:', err);
}

window.deskling3d = stage
  ? {
      loadVRM: (url) => stage.loadVRM(url),
      loadGLB: (url) => stage.loadGLB(url),
      loadLive2D: (url, opts = {}) => stage.loadLive2D(url, opts),
      loadAnime25D: (url, faceRig = null) => stage.loadAnime25D(url, faceRig),
      setAnime25DFaceRig: (faceRig) => {
        if (stage.anime25d) stage.anime25d.setFaceRig(faceRig);
      },
      setViewportPadding: (pad) => stage.setViewportPadding(pad),
      setCircadianHour: (hour) => stage.setCircadianHour(hour),
      setInspectYaw: (rad) => {
        stage.inspectYaw = Number(rad) || 0;
      },
      setRenderQuality: (mode, petCount = null) => stage.setRenderQuality(mode, petCount),
      setIdleVRMA: (url) => stage.setIdleVRMA(url),
      setVRMALibrary: (map) => stage.setVRMALibrary(map),
      setCharacterProps: (map) => stage.setCharacterProps(map),
      setAccessoryAssets: (map) => stage.setAccessoryAssets(map),
      setAccessoryCatalog: (items) => stage.setAccessoryCatalog(items),
      setOutfit: (spec, animate = false) => stage.setOutfit(spec, animate),
      reloadVRMALibrary: (idleUrl, map) => stage.reloadVRMALibrary(idleUrl, map),
      playVRMA: (url, loop = false) => stage.playVRMA(url, loop),
      triggerAction: (name, duration = 2.6) => stage.triggerAction(name, duration),
      setPaused: (paused) => stage.setPaused(paused),
      dispose: () => stage.dispose(),
      update: (patch) => stage.updateState(patch),
      debug: () => ({
        signs: stage.signs,
        vrmaWeight: stage.vrma.vrmaWeight,
        oneshotName: stage.vrma.oneshotName,
        oneshotWeight: stage.vrma.oneshotWeight,
        foodVisible: stage.foodProp.visible,
        bookVisible: stage.bookProp.visible,
        headphoneVisible: stage.headphoneProp.visible,
        coffeeVisible: stage.coffeeProp.visible,
        activeAccessories: stage.accessories3d ? stage.accessories3d.activeIds : [],
        loadedAccessoryGlbs: stage.accessories3d ? stage.accessories3d.loadedGlbIds : [],
        activeOutfit: stage.outfitController ? stage.outfitController.activeOutfitId : 'default',
        live2dMode: stage.live2d ? stage.live2d.mode : 'none',
        headTrackGain: stage.state.headTrackGain,
        spineSwayGain: stage.state.spineSwayGain,
        windStrength: stage.state.windStrength,
        qualityTier: stage._qualityProfile.tier,
        pixelRatio: stage._qualityProfile.pixelRatio,
        contextLost: stage._contextLost,
        fadeAlpha: stage.fadeAlpha,
        viewPad: stage.viewPad,
        mode: stage.state.mode,
        performName: stage.performName,
        tailBones: stage._vrmTailBones ? stage._vrmTailBones.length : 0,
        tailPhase: stage._vrmTailState ? stage._vrmTailState.phase : 0,
        quadruped: Boolean(stage.quadParts),
      }),
      ready: true,
    }
  : { ready: false };
