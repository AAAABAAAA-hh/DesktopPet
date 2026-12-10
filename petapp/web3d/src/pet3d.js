import {
  AmbientLight,
  AnimationMixer,
  BackSide,
  Box3,
  CanvasTexture,
  Color,
  DirectionalLight,
  Euler,
  Group,
  HemisphereLight,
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
  smoothstep,
} from './pose_engine.js';
import { applyFeedingIK } from './arm_ik.js';
import { Anime25DMesh } from './anime25d.js';
import { BookPropController } from './book_prop.js';
import { FoodPropController } from './food_prop.js';
import {
  applyViewportPadding,
  clampBoneRotationYXZ,
  computeCircadianLighting,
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

const ONESHOT_HAPPY_SET = new Set(['wave', 'dance', 'jump', 'shy', 'bow']);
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
const _rimTint = new Color(0xdce6ff);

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
    this.renderer.setClearColor(0x000000, 0);
    // 2x supersampling keeps small desktop pets (hair strands, eyes, outlines) razor-sharp
    this.renderer.setPixelRatio(Math.min(Math.max(window.devicePixelRatio || 1, 2.0), 2.5));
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

    // Japanese anime 3-point studio lighting with automatic circadian time-of-day color temperature
    this.keyLight = new DirectionalLight(0xfff6ec, 1.08);
    this.keyLight.position.set(1.45, 2.35, 2.65);
    this.scene.add(this.keyLight);

    this.hemiLight = new HemisphereLight(0xf3f7ff, 0xeadcd4, 0.50);
    this.scene.add(this.hemiLight);

    this.rimLight = new DirectionalLight(0xdce8ff, 0.56);
    this.rimLight.position.set(-1.6, 1.9, -2.2);
    this.scene.add(this.rimLight);

    this.ambientLight = new AmbientLight(0xfffaf6, 0.16);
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
    this.glbHasClip = false;
    this.glbMixer = null;
    this.anime25d = null;

    this.vrma = new VRMAController(this.loader);
    this.foodProp = new FoodPropController(this.scene);
    this.bookProp = new BookPropController(this.scene);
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
    // Lightweight procedural soft pastel studio dome for PBR/GLB reflections (zero external HDRI)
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
        grad.addColorStop(0.0, '#eef5ff');
        grad.addColorStop(0.48, '#fff7f0');
        grad.addColorStop(0.75, '#f2e8e4');
        grad.addColorStop(1.0, '#d8d0dc');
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

  _onResize() {
    const w = Math.max(16, window.innerWidth);
    const h = Math.max(16, window.innerHeight);
    this.renderer.setPixelRatio(Math.min(Math.max(window.devicePixelRatio || 1, 2.0), 2.5));
    applyViewportPadding(this.camera, w, h, this.viewPad);
    this.renderer.setSize(w, h, false);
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
  }

  _resetFadeIn() {
    this.fadeAlpha = 0;
    this._fadeActive = false;
    this._fadeDelayFrames = 0;
    if (this.canvas) {
      this.canvas.style.opacity = '0';
    }
  }

  _beginFadeIn() {
    this.fadeAlpha = 0;
    this._fadeDelayFrames = 2;
    this._fadeActive = true;
    if (this.canvas) {
      this.canvas.style.opacity = '0';
    }
    this._scheduleNextFrame(0);
  }

  _stepFadeIn(dt) {
    if (!this._fadeActive || !this.canvas) return;
    if (this._fadeDelayFrames > 0) {
      this._fadeDelayFrames--;
      this.canvas.style.opacity = '0';
      return;
    }
    this.fadeAlpha = clamp(this.fadeAlpha + dt / 0.36, 0, 1);
    const eased = EASE.outCubic(this.fadeAlpha);
    this.canvas.style.opacity = eased >= 0.999 ? '1' : eased.toFixed(3);
    if (this.fadeAlpha >= 1) {
      this._fadeActive = false;
    }
  }

  _createContactShadow(w = 0.90, h = 0.46, coreAlpha = 0.56) {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 256;
    const ctx = c.getContext('2d');
    const g = ctx.createRadialGradient(128, 128, 10, 128, 128, 118);
    g.addColorStop(0.0, `rgba(18, 16, 30, ${coreAlpha})`);
    g.addColorStop(0.42, `rgba(22, 20, 38, ${coreAlpha * 0.55})`);
    g.addColorStop(1.0, 'rgba(22, 20, 38, 0.0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 256, 256);
    const tex = new CanvasTexture(c);
    const mat = new MeshBasicMaterial({
      map: tex,
      transparent: true,
      depthWrite: false,
      opacity: 0.52,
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

    while (this.modelRoot.children.length > 0) {
      this.modelRoot.remove(this.modelRoot.children[0]);
    }

    this.foodProp.hide();
    this.bookProp.hide();
    this._resetFadeIn();
    this.walkPhase = 0;
    this.walkAmp = 0;
    this._lastNeckAdd.identity();
    this._lastHeadAdd.identity();
    this.glbBones = null;
    this.glbHasClip = false;
    this.performName = '';
    this.performTime = 0;
    this.performDuration = 0;
    this.idleMicroName = '';
    this.idleMicroTime = 0;
    this.idleMicroDuration = 0;
    this._vrmExpressions = {};
    this._springBoneRest = [];
    this._lastNeckAdd = new Quaternion();
    this._lastHeadAdd = new Quaternion();
    this.fingerCurl = 0.24;

    // Reset all scene/root transforms cleanly between models
    this.hangPivot.rotation.set(0, 0, 0);
    this.modelRoot.position.set(0, -1.38, 0);
    this.modelRoot.rotation.set(0, 0, 0);
    this.modelRoot.scale.set(1, 1, 1);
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
            const act = this.glbMixer.clipAction(gltf.animations[0]);
            act.play();
          }
          this.glbBones = this._discoverGLBBones(root);
          this.camera.position.set(0, 0.80, 3.60);
          this.camera.lookAt(0, 0.74, 0);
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

  _updateGLB(dt, anim) {
    this.lFootShadow.visible = false;
    this.rFootShadow.visible = false;
    if (this.glbMixer) this.glbMixer.update(dt);

    const t = anim.time;
    let extraYaw = 0;
    let extraPitch = 0;
    let extraRoll = 0;
    let extraY = 0;
    let extraScaleY = 1.0;

    if (anim.performName && anim.performDuration > 0) {
      const pt = anim.performTime || 0;
      const p = clamp(pt / anim.performDuration, 0, 1);
      const env =
        Math.sin(Math.min(1, p / 0.14) * Math.PI * 0.5) *
        Math.sin(Math.min(1, (1 - p) / 0.18) * Math.PI * 0.5);
      if (anim.performName === 'wave') {
        extraRoll = Math.sin(pt * 10.0) * 0.08 * env;
        extraYaw = Math.sin(pt * 5.0) * 0.14 * env;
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
      if (b.head) {
        b.head.node.rotation.y = b.head.baseRot.y + (anim.headYaw + anim.lookX * 0.26) * 0.7;
        b.head.node.rotation.x = b.head.baseRot.x + (anim.headPitch - anim.lookY * 0.14) * 0.6;
        b.head.node.rotation.z = b.head.baseRot.z + anim.headRoll * 0.6;
      }
      if (b.spine) {
        b.spine.node.rotation.x = b.spine.baseRot.x + anim.spineFwd * 0.7;
        b.spine.node.rotation.y = b.spine.baseRot.y + anim.spineYaw * 0.6;
        b.spine.node.rotation.z = b.spine.baseRot.z + anim.spineRoll * 0.6;
      }
      if (b.leftUpperArm) {
        b.leftUpperArm.node.rotation.z = b.leftUpperArm.baseRot.z - (anim.lArmDown - 1.34) * 0.85;
        b.leftUpperArm.node.rotation.x = b.leftUpperArm.baseRot.x - anim.lArmFwd * 0.85;
      }
      if (b.rightUpperArm) {
        b.rightUpperArm.node.rotation.z = b.rightUpperArm.baseRot.z + (anim.rArmDown - 1.34) * 0.85;
        b.rightUpperArm.node.rotation.x = b.rightUpperArm.baseRot.x - anim.rArmFwd * 0.85;
      }
      if (b.leftLowerArm) {
        b.leftLowerArm.node.rotation.y = b.leftLowerArm.baseRot.y - anim.lElbowIn * 0.6;
      }
      if (b.rightLowerArm) {
        b.rightLowerArm.node.rotation.y = b.rightLowerArm.baseRot.y + anim.rElbowIn * 0.6;
      }
      if (b.leftUpperLeg) {
        b.leftUpperLeg.node.rotation.x = b.leftUpperLeg.baseRot.x - anim.lThighFwd * 0.75;
      }
      if (b.rightUpperLeg) {
        b.rightUpperLeg.node.rotation.x = b.rightUpperLeg.baseRot.x - anim.rThighFwd * 0.75;
      }
    }

    this.hangPivot.rotation.z = anim.hangAngle;
    this.modelRoot.rotation.y = anim.facingYaw + anim.lookX * 0.28 + extraYaw;
    this.modelRoot.rotation.x = -anim.lookY * 0.12 + (anim.mode === 'walk' ? 0.06 : 0) + extraPitch;
    this.modelRoot.rotation.z = extraRoll;
    this.modelRoot.position.y = -1.38 + anim.rootY + anim.hipY + extraY;
    const breath = 1.0 + Math.sin(t * 2.2) * 0.015;
    this.modelRoot.scale.set(anim.scaleX, anim.scaleY * breath * extraScaleY, anim.scaleX);
    this.bookProp.update(dt, anim, null, null, this.modelRoot);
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
    const maxAniso = Math.min(8, this.renderer?.capabilities?.getMaxAnisotropy?.() || 4);
    root.traverse((obj) => {
      if (!obj.isMesh || !obj.material) return;
      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const mat of mats) {
        if (!mat) continue;
        // Enable crisp anisotropic filtering on every texture slot to eliminate small-scale blur/shimmer
        for (const prop of TEXTURE_PROPS) {
          const tex = mat[prop];
          if (tex && tex.isTexture && tex.anisotropy < maxAniso) {
            tex.anisotropy = maxAniso;
            tex.needsUpdate = true;
          }
        }
        // MToon (VRM 0.x / 1.0): luminous cel-shading, subtle sky rim, refined linework
        if (mat.isMToonMaterial || 'parametricRimColorFactor' in mat) {
          if (typeof mat.giEqualizationFactor === 'number' && mat.giEqualizationFactor < 0.36) {
            mat.giEqualizationFactor = 0.36;
          }
          if (typeof mat.outlineWidthFactor === 'number' && mat.outlineWidthFactor > 0.0028) {
            mat.outlineWidthFactor = 0.0028;
          }
          if (mat.parametricRimColorFactor && typeof mat.parametricRimColorFactor.getHSL === 'function') {
            const lum =
              mat.parametricRimColorFactor.r * 0.299 +
              mat.parametricRimColorFactor.g * 0.587 +
              mat.parametricRimColorFactor.b * 0.114;
            if (lum < 0.08) {
              mat.parametricRimColorFactor.copy(_rimTint).multiplyScalar(0.26);
              if (typeof mat.parametricRimFresnelPowerFactor === 'number') {
                mat.parametricRimFresnelPowerFactor = 3.8;
              }
              if (typeof mat.parametricRimLiftFactor === 'number') {
                mat.parametricRimLiftFactor = 0.12;
              }
              if (typeof mat.rimLightingMixFactor === 'number') {
                mat.rimLightingMixFactor = 0.65;
              }
            }
          }
          mat.needsUpdate = true;
        } else if (mat.isMeshStandardMaterial) {
          // Soft studio anime finish for non-MToon PBR VRM/GLB meshes
          if (typeof mat.roughness === 'number' && mat.roughness < 0.52) {
            mat.roughness = 0.56;
          }
          if (typeof mat.metalness === 'number' && mat.metalness > 0.25) {
            mat.metalness = 0.16;
          }
          if (typeof mat.envMapIntensity === 'number') {
            mat.envMapIntensity = 0.72;
          }
          mat.needsUpdate = true;
        }
      }
    });
  }

  _snapshotSpringBones(vrm) {
    this._springBoneRest = [];
    this._lastNeckAdd = new Quaternion();
    this._lastHeadAdd = new Quaternion();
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

  _updateSpringBoneForces(anim) {
    if (!this._springBoneRest.length) return;
    const t = anim.time;
    const mode = anim.mode;
    const isAir = mode === 'drag' || mode === 'fall';
    const windX = clamp(-(anim.vx || 0) * 0.0014, -1.6, 1.6);
    const breezeX = Math.sin(t * 0.95) * 0.12 + Math.sin(t * 2.15) * 0.05;
    const breezeZ = Math.cos(t * 0.72) * 0.08;
    const updraftY = isAir ? clamp((anim.vy || 0) * 0.0011, -0.35, 1.1) : 0;
    const patRustle = (anim.patIntensity || 0) * Math.sin(t * 14.0) * 0.28;
    const squashLift = (anim.landSquash || 0) * 2.2;

    _springForce.set(
      windX + breezeX + patRustle,
      updraftY + squashLift,
      breezeZ + (mode === 'walk' ? -0.22 : 0)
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
    this.blinking = false;
    if (this._pendingDoubleBlink) {
      this._pendingDoubleBlink = false;
      this.nextBlink = 2.6 + Math.random() * 3.4;
    } else if (Math.random() < 0.22) {
      // Natural playful double-blink
      this._pendingDoubleBlink = true;
      this.nextBlink = 0.13;
    } else {
      this.nextBlink = 2.5 + Math.random() * 3.2;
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

    this.lookTarget.position.set(
      anim.lookX * 0.85,
      (anim.mode === 'study' ? 1.08 : 1.36) + anim.lookY * (anim.mode === 'study' ? 0.30 : 0.55),
      2.8
    );

    this.hangPivot.rotation.z = anim.hangAngle;
    this.modelRoot.rotation.y = anim.facingYaw;
    this.modelRoot.rotation.z = 0;
    const sx = 1 + (anim.scaleX - 1) * 0.35;
    const sy = 1 + (anim.scaleY - 1) * 0.35;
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
        this.vrma.oneshotAction.timeScale = clamp(0.30 + (anim.walkAmp || 0) * 0.78, 0.25, 1.35);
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
        this.vrma.idleAction.setEffectiveWeight(this.vrma.vrmaWeight);
      }
      this.vrma.mixer.update(dt);
    }

    const totalVrma = clamp(this.vrma.vrmaWeight + this.vrma.oneshotWeight, 0.0, 1.0);
    const proc = 1.0 - totalVrma;

    if (proc > 0.02) {
      // Restore non-driven humanoid bones (upperChest, fingers, toes, hips.z) to rest pose
      this.vrma.restoreNonProceduralBones(vrm, proc);

      if (hips) {
        hips.position.x = MathUtils.lerp(hips.position.x, this.vrma._hipsRestPos.x + anim.hipX, proc);
        hips.position.y = MathUtils.lerp(hips.position.y, this.vrma._hipsRestPos.y + anim.hipY, proc);
        slerpBone(hips, 0, anim.spineYaw * 0.42, s.spineRollZ * anim.spineRoll * 0.42, proc);
      }
      if (spine) {
        slerpBone(
          spine,
          s.spineFwdX * (anim.spineFwd + breath * 0.015),
          anim.spineYaw * 0.58,
          s.spineRollZ * anim.spineRoll * 0.58,
          proc
        );
      }
      if (chest) {
        slerpBone(chest, s.spineFwdX * (breath * 0.022), 0, s.spineRollZ * anim.spineRoll * 0.25, proc);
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

    // Dynamic anatomical finger curl — stays alive during idle_loop.vrma too (yields only to oneshot clips)
    const fingerBlend = hasOneshotVrma ? proc : Math.max(proc, 0.48 * this.vrma.vrmaWeight);
    if (fingerBlend > 0.02) {
      this.fingerCurl = damp(this.fingerCurl, this._targetFingerCurl(anim), 11.0, dt);
      this._curlFingersNaturally(vrm, this.fingerCurl, fingerBlend);
    }

    // Gentle additive quaternion mouse head-tracking + strict anatomical neck/head limiter
    const lookWeight =
      anim.mode === 'sleep'
        ? 0.0
        : anim.mode === 'study'
          ? 0.24
          : (hasOneshotVrma || anim.performing)
            ? 0.30
            : 1.0;
    const addYaw = anim.lookX * 0.20 * lookWeight;
    const addPitch = -anim.lookY * 0.12 * lookWeight;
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
      const oneshotHappy = ONESHOT_HAPPY_SET.has(oneshotName);
      const lip = this._computeLipSync(anim);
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
      const aaTarget = feedingIK
        ? feedingIK.mouthOpen
        : Math.max(anim.mouthOpen, lip.aa);
      const exprTargets = [
        ['happy', feedingIK
          ? feedingIK.happy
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
          : Math.min(1.0, (anim.mode === 'study' ? 0.36 : 0.14) + pat * 0.45 + zoneRelaxed)],
        ['blink', anim.blink],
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
      performName: this.performName,
      performTime: this.performTime,
      performDuration: this.performDuration,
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
    } else if (this.anime25d) {
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
      this.hangPivot.rotation.z = anim.hangAngle * 0.45;
      this.modelRoot.position.y = -1.38;
      this.anime25d.update(dt, anim);
      this.foodProp.update(this.state, null, this.anime25d, anim);
      this.bookProp.update(dt, anim, null, this.anime25d, this.modelRoot);
    }

    this.renderer.render(this.scene, this.camera);
    this._stepFadeIn(dt);

    // Adaptive power-saving frame scheduling: every rAF renders cleanly (zero blanking)
    const isActive =
      this._fadeActive ||
      Boolean(this.performName) ||
      Boolean(this.idleMicroName) ||
      Boolean(this.vrma.oneshotAction) ||
      Boolean(st.speaking) ||
      Boolean(st.musicActive) ||
      (st.voiceEnergy || 0) > 0.01 ||
      mode === 'study' ||
      this.interactionPulse > 0.02 ||
      (this.state.patIntensity || 0) > 0.05 ||
      (this.state.landSquash || 0) > 0.01 ||
      ACTIVE_MODES.has(mode);
    const nextDelayMs = mode === 'sleep' && !this._fadeActive ? 66 : isActive ? 0 : 28;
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
      loadAnime25D: (url, faceRig = null) => stage.loadAnime25D(url, faceRig),
      setAnime25DFaceRig: (faceRig) => {
        if (stage.anime25d) stage.anime25d.setFaceRig(faceRig);
      },
      setViewportPadding: (pad) => stage.setViewportPadding(pad),
      setCircadianHour: (hour) => stage.setCircadianHour(hour),
      setIdleVRMA: (url) => stage.setIdleVRMA(url),
      setVRMALibrary: (map) => stage.setVRMALibrary(map),
      reloadVRMALibrary: (idleUrl, map) => stage.reloadVRMALibrary(idleUrl, map),
      playVRMA: (url, loop = false) => stage.playVRMA(url, loop),
      triggerAction: (name, duration = 2.6) => stage.triggerAction(name, duration),
      setPaused: (paused) => stage.setPaused(paused),
      update: (patch) => stage.updateState(patch),
      debug: () => ({
        signs: stage.signs,
        vrmaWeight: stage.vrma.vrmaWeight,
        oneshotName: stage.vrma.oneshotName,
        oneshotWeight: stage.vrma.oneshotWeight,
        foodVisible: stage.foodProp.visible,
        bookVisible: stage.bookProp.visible,
        fadeAlpha: stage.fadeAlpha,
        viewPad: stage.viewPad,
        mode: stage.state.mode,
        performName: stage.performName,
      }),
      ready: true,
    }
  : { ready: false };
