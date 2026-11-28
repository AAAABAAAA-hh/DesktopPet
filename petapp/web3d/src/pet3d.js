import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import { VRMAnimationLoaderPlugin, createVRMAnimationClip } from '@pixiv/three-vrm-animation';

/**
 * Deskling 3D Anime Desktop Pet Renderer (v3)
 *
 * Key upgrades:
 *   - Mathematical per-model bone axis auto-calibration on load so BOTH
 *     VRM 0.x and VRM 1.0 models ALWAYS lower arms down, lift thighs forward,
 *     bend knees backward, and bend elbows toward the mouth (zero inverted joints!).
 *   - Natural, weighted anime poses for idle, walk, drag (dangling feet +
 *     relaxed knees), fall, landing squat, sit, sleep, eat, pat, and rage.
 *   - 2.5D deformable mesh mode for high-res 2D anime art & local AI recreations.
 */

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function damp(current, target, lambda, dt) {
  return THREE.MathUtils.lerp(current, target, 1 - Math.exp(-lambda * dt));
}

class Anime25DMesh {
  constructor(texture) {
    this.root = new THREE.Group();
    const img = texture.image;
    const aspect = img && img.height ? img.width / img.height : 0.67;
    const height = 1.50;
    const width = height * aspect;

    this.geo = new THREE.PlaneGeometry(width, height, 24, 36);
    this.basePos = new Float32Array(this.geo.attributes.position.array);
    this.halfH = height / 2;
    this.halfW = width / 2;

    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 4;

    const mat = new THREE.MeshBasicMaterial({
      map: texture,
      transparent: true,
      alphaTest: 0.02,
      side: THREE.DoubleSide,
    });
    this.mesh = new THREE.Mesh(this.geo, mat);
    this.mesh.position.y = height / 2;
    this.root.add(this.mesh);

    // Secondary spring-lag channels for soft Live2D-like hanging & walking physics
    this.dragWeight = 0;
    this.torsoLag = 0;
    this.torsoVel = 0;
    this.legLag = 0;
    this.legVel = 0;
    this.vyStretch = 0;
  }

  update(dt, anim) {
    const pos = this.geo.attributes.position;
    const base = this.basePos;
    const t = anim.time;
    const breath = Math.sin(t * 2.2);
    const sway = Math.sin(t * 1.85);
    const vx = anim.vx || 0;
    const vy = anim.vy || 0;
    const isDrag = anim.mode === 'drag' || anim.mode === 'fall';

    this.dragWeight = damp(this.dragWeight, isDrag ? 1.0 : 0.0, 10.0, dt);

    // Coupled 2-stage spring pendulum (torso trails cursor, legs trail torso!)
    const targetTorso = clamp(-vx * 0.00038, -0.26, 0.26);
    const tAcc = (targetTorso - this.torsoLag) * 34.0 - this.torsoVel * 6.0;
    this.torsoVel += tAcc * dt;
    this.torsoLag = clamp(this.torsoLag + this.torsoVel * dt, -0.32, 0.32);

    const targetLeg = this.torsoLag * 1.45 + (isDrag ? Math.sin(t * 4.4) * 0.045 : 0);
    const lAcc = (targetLeg - this.legLag) * 20.0 - this.legVel * 4.2;
    this.legVel += lAcc * dt;
    this.legLag = clamp(this.legLag + this.legVel * dt, -0.42, 0.42);

    const targetStretch = isDrag ? clamp(-vy * 0.00008, -0.04, 0.06) + 0.025 : 0;
    this.vyStretch = damp(this.vyStretch, targetStretch, 10.0, dt);

    const wind = clamp(-vx * 0.00022, -0.09, 0.09);
    const dw = this.dragWeight;

    for (let i = 0; i < pos.count; i++) {
      const bx = base[i * 3];
      const by = base[i * 3 + 1];
      const ny = (by + this.halfH) / (this.halfH * 2); // 0 = feet, 1 = top of head
      const nx = bx / Math.max(0.01, this.halfW);      // -1 = left, +1 = right

      let dx = 0;
      let dy = 0;
      let dz = 0;

      // Subtle 2.5D volume dome
      const radial = Math.max(0, 1 - (nx * nx * 0.65 + (ny - 0.58) * (ny - 0.58) * 1.4));
      dz += radial * 0.085;

      // Ultra-subtle torso breathing (feet & head stay calm and steady — no vertical jitter!)
      const chestWeight = Math.sin(clamp((ny - 0.28) / 0.44, 0, 1) * Math.PI);
      dy += breath * 0.0045 * chestWeight;
      dx += nx * breath * 0.005 * chestWeight;

      // Gentle idle sway (fades out during drag so hanging physics owns the motion)
      const upperWeight = clamp((ny - 0.30) / 0.70, 0, 1);
      dx += (sway * 0.006 + wind * (1 - dw)) * upperWeight * upperWeight;

      // Live mouse gaze 3D parallax on head/hair
      const headWeight = clamp((ny - 0.58) / 0.42, 0, 1);
      dx += anim.lookX * 0.018 * headWeight;
      dy += anim.lookY * 0.010 * headWeight;

      if (anim.mode === 'walk') {
        const gait = t * 6.4;
        const step = Math.sin(gait);
        const legZone = clamp((0.46 - ny) / 0.46, 0, 1);
        const side = nx >= 0 ? 1 : -1;
        // Smooth alternating left/right leg stride + very gentle walk rhythm
        dy += Math.abs(step) * 0.010 * clamp((ny - 0.10) / 0.90, 0, 1);
        dx += step * side * 0.026 * legZone * legZone;
        dz += step * side * 0.045 * legZone;
      }

      if (dw > 0.005) {
        // Anchor near collar/head (ny ~ 0.80); lower body curves smoothly like a soft doll!
        const belowCollar = clamp((0.82 - ny) / 0.82, 0, 1);
        const midCurve = belowCollar * belowCollar;
        const lowCurve = belowCollar * belowCollar * belowCollar;

        // S-curve soft-body bend (torso trails cursor, legs trail torso!)
        dx += (this.torsoLag * midCurve * 0.34 + this.legLag * lowCurve * 0.42) * dw;
        // Slight vertical stretch & gravity droop when suspended
        dy -= this.vyStretch * belowCollar * 0.35 * dw;

        // Independent dangling & gentle kicking of left vs right leg (ny < 0.44)
        const legZone = clamp((0.44 - ny) / 0.44, 0, 1);
        if (legZone > 0) {
          const side = nx >= 0 ? 1 : -1;
          const kick = Math.sin(t * 4.8 + (side > 0 ? 0 : Math.PI));
          const spread = legZone * legZone;
          dx += kick * 0.028 * spread * dw;
          dy += Math.max(0, kick) * 0.022 * spread * dw;
          dz += kick * 0.065 * spread * dw;
        }

        // Hair & outer sleeve flutter trailing behind drag velocity
        const hairZone = clamp((ny - 0.42) / 0.48, 0, 1) * clamp((Math.abs(nx) - 0.22) / 0.78, 0, 1);
        if (hairZone > 0) {
          dx += (this.torsoLag * 0.16 + Math.sin(t * 6.5 + ny * 5.0) * 0.010) * hairZone * dw;
          dz -= Math.abs(this.torsoLag) * 0.08 * hairZone * dw;
        }
      }

      pos.setXYZ(i, bx + dx, by + dy, dz);
    }
    pos.needsUpdate = true;

    const targetRotY = anim.lookX * 0.16 + (anim.mode === 'walk' ? anim.facingYaw * 0.35 : 0) + this.torsoLag * 0.45 * dw;
    const targetRotX = -anim.lookY * 0.10 + (isDrag ? 0.08 : 0);
    this.root.rotation.y = damp(this.root.rotation.y, targetRotY, 8, dt);
    this.root.rotation.x = damp(this.root.rotation.x, targetRotX, 8, dt);
    this.root.rotation.z = anim.bodyTiltZ;
    this.root.scale.set(anim.scaleX, anim.scaleY * (1 + this.vyStretch), 1);
    this.root.position.y = anim.rootY;
  }
}

class DesklingStage3D {
  constructor() {
    this.canvas = document.getElementById('stage');
    this.renderer = new THREE.WebGLRenderer({
      canvas: this.canvas,
      alpha: true,
      antialias: true,
      powerPreference: 'high-performance',
    });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.NoToneMapping;

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(26, 1, 0.1, 40);
    this.camera.position.set(0, 0.80, 3.55);
    this.camera.lookAt(0, 0.72, 0);

    const dirLight = new THREE.DirectionalLight(0xffffff, 1.15);
    dirLight.position.set(1.2, 2.2, 2.5);
    this.scene.add(dirLight);

    const ambient = new THREE.AmbientLight(0xfff6f2, 0.42);
    this.scene.add(ambient);

    this.loader = new GLTFLoader();
    this.loader.register((parser) => new VRMLoaderPlugin(parser));
    this.loader.register((parser) => new VRMAnimationLoaderPlugin(parser));
    this.texLoader = new THREE.TextureLoader();

    // Soft radial cast shadow + crisp dual foot contact AO shadows (grounded feel!)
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

    this.vrm = null;
    this.glbRoot = null;
    this.anime25d = null;
    this.mixer = null;
    this.idleAction = null;
    this.oneshotAction = null;
    this.oneshotName = '';
    this.oneshotRemaining = 0;
    this.oneshotWeight = 0;
    this.idleVrmaUrl = null;
    this.vrmaLibrary = {};
    this.vrmaClips = {};
    this.vrmaWeight = 0;
    this.nextIdleVariation = 16.0;

    // 3D held food prop (shown in character's right hand when feeding!)
    this.foodTexCache = {};
    this.currentFoodUrl = '';
    const foodMat = new THREE.SpriteMaterial({
      transparent: true,
      depthTest: false,
      depthWrite: false,
      opacity: 0,
    });
    this.foodSprite = new THREE.Sprite(foodMat);
    this.foodSprite.visible = false;
    this.foodSprite.renderOrder = 999;
    this.scene.add(this.foodSprite);

    // Active timed 3D performance action ('wave' | 'dance' | 'stretch' | 'jump' | 'shy' | 'bow')
    this.performName = '';
    this.performTime = 0;
    this.performDuration = 0;
    // Hang pivot at collar/head (y=1.38) so dragging swings the body & legs
    // underneath like a hanging doll instead of rocking from the feet like a tumbler!
    this.hangPivot = new THREE.Group();
    this.hangPivot.position.set(0, 1.38, 0);
    this.scene.add(this.hangPivot);

    this.modelRoot = new THREE.Group();
    this.modelRoot.position.set(0, -1.38, 0);
    this.hangPivot.add(this.modelRoot);

    this.hangAngle = 0;
    this.hangVel = 0;

    this.lookTarget = new THREE.Object3D();
    this.lookTarget.position.set(0, 1.38, 2.6);
    this.scene.add(this.lookTarget);

    // Calibrated per-VRM anatomical sign multipliers (computed on load!)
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
      eatProgress: 0,
      foodSpicy: false,
    };

    // Anatomical positive-meaning channels:
    //   shoulderUp > 0 => lift clavicle/shoulder upward (+Y)
    //   armDown > 0 => lower arm from T-pose toward body (-Y)
    //   armFwd  > 0 => pitch lowered arm forward toward camera (+Z) via X
    //   armHoriz > 0 => swing horizontal/raised arm forward (+Z) via Y
    //   elbowIn > 0 => bend forearm forward/inward toward chest/mouth
    //   elbowUp > 0 => tilt forearm upward/inward in Z (for wave/shy)
    //   wristFlex > 0 => relax/wave wrist naturally
    //   thighFwd > 0 => lift thigh forward (+Z)
    //   thighOut > 0 => abduct thigh slightly outward
    //   kneeBack > 0 => bend knee naturally backward (-Z)
    //   footDown > 0 => point toes gently downward (plantarflexion)
    this.smooth = {
      lookX: 0,
      lookY: 0,
      facingYaw: 0,
      bodyTiltZ: 0,
      hipX: 0,
      hipY: 0,
      rootY: 0,
      spineFwd: 0,
      spineYaw: 0,
      spineRoll: 0,
      headYaw: 0,
      headPitch: 0,
      headRoll: 0,
      lShoulderUp: -0.05,
      rShoulderUp: -0.05,
      lArmDown: 1.34,
      rArmDown: 1.34,
      lArmFwd: 0.06,
      rArmFwd: 0.06,
      lArmHoriz: 0.08,
      rArmHoriz: 0.08,
      lElbowIn: 0.24,
      rElbowIn: 0.24,
      lElbowUp: 0,
      rElbowUp: 0,
      lWristZ: 0.08,
      rWristZ: 0.08,
      lWristY: 0,
      rWristY: 0,
      lThighFwd: 0,
      rThighFwd: 0,
      lThighOut: 0.03,
      rThighOut: 0.03,
      lKneeBack: 0.04,
      rKneeBack: 0.04,
      lFootDown: 0,
      rFootDown: 0,
      patIntensity: 0,
    };

    this.lastNow = performance.now();
    this.elapsed = 0;
    this.nextBlink = 2.6;
    this.blinkTimer = 0;
    this.blinking = false;
    this._vrmExpressions = {};

    this._onResize();
    window.addEventListener('resize', () => this._onResize());
    this._animate();
  }

  _onResize() {
    const w = Math.max(16, window.innerWidth);
    const h = Math.max(16, window.innerHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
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
    const tex = new THREE.CanvasTexture(c);
    const mat = new THREE.MeshBasicMaterial({
      map: tex,
      transparent: true,
      depthWrite: false,
      opacity: 0.52,
    });
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat);
    mesh.rotation.x = -Math.PI / 2;
    mesh.position.set(0, 0.004, 0);
    return mesh;
  }

  clearModel() {
    if (this.mixer) {
      this.mixer.stopAllAction();
      this.mixer = null;
    }
    this.idleAction = null;
    this.oneshotAction = null;
    this.oneshotName = '';
    this.oneshotRemaining = 0;
    this.oneshotWeight = 0;
    this.vrmaClips = {};
    this.vrmaWeight = 0;
    if (this.foodSprite) {
      this.foodSprite.visible = false;
    }
    while (this.modelRoot.children.length > 0) {
      this.modelRoot.remove(this.modelRoot.children[0]);
    }
    this.vrm = null;
    this.glbRoot = null;
    this.anime25d = null;
    this.performName = '';
    this.performTime = 0;
    this.performDuration = 0;
    this._vrmExpressions = {};
  }

  setVRMALibrary(map) {
    if (map && typeof map === 'object') {
      this.vrmaLibrary = { ...this.vrmaLibrary, ...map };
    }
  }

  async _getVRMAClipByName(name) {
    if (!this.vrm || !name) return null;
    if (this.vrmaClips[name]) return this.vrmaClips[name];
    const url = this.vrmaLibrary[name];
    if (!url) return null;
    const clip = await this._loadVRMAClip(url);
    if (clip) {
      this.vrmaClips[name] = clip;
    }
    return clip;
  }

  async _startVRMAClip(name, duration = 2.8, loop = false) {
    if (!this.vrm || !this.mixer) return false;
    const clip = await this._getVRMAClipByName(name);
    if (!clip || !this.mixer) return false;
    if (this.oneshotAction) {
      this.oneshotAction.fadeOut(0.22);
    }
    const action = this.mixer.clipAction(clip);
    action.reset();
    action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, loop ? Infinity : 1);
    action.clampWhenFinished = true;
    action.setEffectiveWeight(1.0);
    action.fadeIn(0.22).play();
    this.oneshotAction = action;
    this.oneshotName = name;
    this.oneshotRemaining = loop ? 9999 : Math.max(clip.duration || 2.2, Number(duration) || 2.6);
    return true;
  }

  _stopOneshotVRMA() {
    if (this.oneshotAction) {
      this.oneshotAction.fadeOut(0.24);
      this.oneshotAction = null;
    }
    this.oneshotName = '';
    this.oneshotRemaining = 0;
  }

  triggerAction(name, duration = 2.6) {
    if (!name) {
      this.performName = '';
      this.performTime = 0;
      this.performDuration = 0;
      this._stopOneshotVRMA();
      return;
    }
    const key = String(name);
    const dur = Math.max(1.2, Number(duration) || 2.8);
    // Prefer real studio VRMA mocap animation whenever available!
    if (this.vrm && this.vrmaLibrary[key]) {
      this.performName = '';
      this.performTime = 0;
      this.performDuration = 0;
      this._startVRMAClip(key, dur, false);
      return;
    }
    this.performName = key;
    this.performTime = 0;
    this.performDuration = dur;
  }

  async loadGLB(url) {
    this.clearModel();
    return new Promise((resolve, reject) => {
      this.loader.load(
        url,
        (gltf) => {
          const root = gltf.scene;
          if (!root) {
            reject(new Error('Empty GLB scene'));
            return;
          }
          // Auto-normalize height to ~1.48 units and center feet at y = 0
          root.updateMatrixWorld(true);
          const box = new THREE.Box3().setFromObject(root);
          const size = new THREE.Vector3();
          const center = new THREE.Vector3();
          box.getSize(size);
          box.getCenter(center);
          const maxDim = Math.max(0.1, size.y, size.x * 0.9, size.z * 0.9);
          const scale = 1.48 / maxDim;
          root.scale.setScalar(scale);
          root.updateMatrixWorld(true);
          const normBox = new THREE.Box3().setFromObject(root);
          const normCenter = new THREE.Vector3();
          normBox.getCenter(normCenter);
          root.position.x -= normCenter.x;
          root.position.z -= normCenter.z;
          root.position.y -= normBox.min.y;

          this.modelRoot.add(root);
          this.glbRoot = root;
          if (gltf.animations && gltf.animations.length > 0) {
            this.mixer = new THREE.AnimationMixer(root);
            const act = this.mixer.clipAction(gltf.animations[0]);
            act.play();
          }
          this.camera.position.set(0, 0.80, 3.60);
          this.camera.lookAt(0, 0.74, 0);
          resolve(true);
        },
        undefined,
        (err) => reject(err)
      );
    });
  }

  async _loadVRMAClip(url) {
    if (!this.vrm || !url) return null;
    return new Promise((resolve) => {
      this.loader.load(
        url,
        (gltf) => {
          const vrmAnims = gltf.userData.vrmAnimations;
          if (!vrmAnims || !vrmAnims.length) {
            resolve(null);
            return;
          }
          try {
            const clip = createVRMAnimationClip(vrmAnims[0], this.vrm);
            resolve(clip);
          } catch (e) {
            console.warn('VRMA clip build error:', e);
            resolve(null);
          }
        },
        undefined,
        () => resolve(null)
      );
    });
  }

  async setIdleVRMA(url) {
    this.idleVrmaUrl = url;
    if (!this.vrm || !this.mixer || !url) return;
    const clip = await this._loadVRMAClip(url);
    if (!clip || !this.mixer) return;
    if (this.idleAction) {
      this.idleAction.stop();
    }
    this.idleAction = this.mixer.clipAction(clip);
    this.idleAction.setLoop(THREE.LoopRepeat, Infinity);
    this.idleAction.setEffectiveWeight(1.0);
    this.idleAction.play();
  }

  async playVRMA(url, loop = false) {
    if (!this.vrm || !this.mixer || !url) return false;
    const clip = await this._loadVRMAClip(url);
    if (!clip || !this.mixer) return false;
    if (this.oneshotAction) {
      this.oneshotAction.fadeOut(0.25);
    }
    const action = this.mixer.clipAction(clip);
    action.reset();
    action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, loop ? Infinity : 1);
    action.clampWhenFinished = false;
    action.fadeIn(0.25).play();
    this.oneshotAction = action;
    return true;
  }

  /**
   * Mathematically probes each key humanoid bone in world space (+Z = forward,
   * +Y = up) so both VRM 0.x and VRM 1.0 bend every joint in the anatomically
   * correct direction.
   */
  _calibrateBoneSigns(vrm) {
    const hum = vrm.humanoid;
    if (!hum) return;
    const get = (n) => hum.getNormalizedBoneNode(n);
    const wp = (node) => {
      const v = new THREE.Vector3();
      if (node) node.getWorldPosition(v);
      return v;
    };

    const probe = (boneName, childName, axis, wantDelta, component) => {
      const bone = get(boneName);
      const child = get(childName);
      if (!bone || !child) return 1;
      const orig = bone.rotation[axis];
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      const p0 = wp(child);

      bone.rotation[axis] = orig + 0.45;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      const p1 = wp(child);

      bone.rotation[axis] = orig;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);

      const delta = p1[component] - p0[component];
      if (Math.abs(delta) < 1e-4) return 1;
      return Math.sign(delta) === Math.sign(wantDelta) ? 1 : -1;
    };

    // Shoulders up: upperArm moves UP (+Y)
    this.signs.lShoulderUpZ = probe('leftShoulder', 'leftUpperArm', 'z', 1, 'y');
    this.signs.rShoulderUpZ = probe('rightShoulder', 'rightUpperArm', 'z', 1, 'y');

    // Arms down: hand moves DOWN (-Y)
    this.signs.lArmDownZ = probe('leftUpperArm', 'leftHand', 'z', -1, 'y');
    this.signs.rArmDownZ = probe('rightUpperArm', 'rightHand', 'z', -1, 'y');

    // Horizontal forward swing in T-pose (Y axis): hand moves FORWARD (+Z)
    this.signs.lArmHorizY = probe('leftUpperArm', 'leftHand', 'y', 1, 'z');
    this.signs.rArmHorizY = probe('rightUpperArm', 'rightHand', 'y', 1, 'z');

    // Lowered-arm forward pitch (X axis in 'XYZ' order):
    // Must lower the arm first so X rotates the hanging arm forward (+Z) instead of twisting in place!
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
      const p0 = wp(child);

      bone.rotation.x = 0.45;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);
      const p1 = wp(child);

      bone.rotation.x = origX;
      bone.rotation.z = origZ;
      vrm.update(0);
      vrm.scene.updateMatrixWorld(true);

      const delta = p1.z - p0.z;
      if (Math.abs(delta) < 1e-4) return -1;
      return delta > 0 ? 1 : -1;
    };
    this.signs.lArmFwdX = probeLoweredArmFwd('leftUpperArm', 'leftHand', this.signs.lArmDownZ);
    this.signs.rArmFwdX = probeLoweredArmFwd('rightUpperArm', 'rightHand', this.signs.rArmDownZ);

    // Elbow bend inward/forward: hand moves FORWARD (+Z)
    this.signs.lElbowInY = probe('leftLowerArm', 'leftHand', 'y', 1, 'z');
    this.signs.rElbowInY = probe('rightLowerArm', 'rightHand', 'y', 1, 'z');

    // Thigh forward: knee (lowerLeg) moves FORWARD (+Z)
    this.signs.lThighFwdX = probe('leftUpperLeg', 'leftLowerLeg', 'x', 1, 'z');
    this.signs.rThighFwdX = probe('rightUpperLeg', 'rightLowerLeg', 'x', 1, 'z');

    // Thigh outward abduction: left knee moves +X, right knee moves -X
    this.signs.lThighOutZ = probe('leftUpperLeg', 'leftLowerLeg', 'z', 1, 'x');
    this.signs.rThighOutZ = probe('rightUpperLeg', 'rightLowerLeg', 'z', -1, 'x');

    // Knee bend backward: foot moves BACKWARD (-Z)
    this.signs.lKneeBackX = probe('leftLowerLeg', 'leftFoot', 'x', -1, 'z');
    this.signs.rKneeBackX = probe('rightLowerLeg', 'rightFoot', 'x', -1, 'z');

    // Foot toes down: toes move DOWN (-Y)
    this.signs.lFootDownX = probe('leftFoot', 'leftToes', 'x', -1, 'y');
    this.signs.rFootDownX = probe('rightFoot', 'rightToes', 'x', -1, 'y');

    // Spine lean forward: head moves FORWARD (+Z)
    this.signs.spineFwdX = probe('spine', 'head', 'x', 1, 'z');
  }

  async loadVRM(url) {
    this.clearModel();
    return new Promise((resolve, reject) => {
      this.loader.load(
        url,
        (gltf) => {
          const vrm = gltf.userData.vrm;
          if (!vrm) {
            reject(new Error('GLTF does not contain VRM data'));
            return;
          }
          VRMUtils.removeUnnecessaryVertices(gltf.scene);
          if (typeof VRMUtils.combineSkeletons === 'function') {
            VRMUtils.combineSkeletons(gltf.scene);
          }

          if (vrm.meta?.metaVersion === '0') {
            VRMUtils.rotateVRM0(vrm);
          }

          vrm.scene.updateMatrixWorld(true);
          const box = new THREE.Box3().setFromObject(vrm.scene);
          const size = new THREE.Vector3();
          box.getSize(size);
          const height = Math.max(0.2, size.y);
          const scale = 1.52 / height;
          vrm.scene.scale.setScalar(scale);
          vrm.scene.updateMatrixWorld(true);
          const normBox = new THREE.Box3().setFromObject(vrm.scene);
          vrm.scene.position.y -= normBox.min.y;

          this.modelRoot.add(vrm.scene);
          this.vrm = vrm;
          this.mixer = new THREE.AnimationMixer(vrm.scene);
          this._calibrateBoneSigns(vrm);
          // Calibrate ankle-to-sole height for exact foot-to-floor ground pinning!
          this.modelRoot.updateMatrixWorld(true);
          const lf = vrm.humanoid?.getNormalizedBoneNode('leftFoot');
          const rf = vrm.humanoid?.getNormalizedBoneNode('rightFoot');
          const vL = new THREE.Vector3();
          const vR = new THREE.Vector3();
          if (lf && rf) {
            lf.getWorldPosition(vL);
            rf.getWorldPosition(vR);
            this.soleOffset = clamp(Math.min(vL.y, vR.y), 0.02, 0.16);
          } else {
            this.soleOffset = 0.07;
          }
          this.groundOffset = 0;
          if (vrm.lookAt) {
            vrm.lookAt.target = this.lookTarget;
          }
          this._curlFingersNaturally(vrm);
          if (this.idleVrmaUrl) {
            this.setIdleVRMA(this.idleVrmaUrl);
          }

          this.camera.position.set(0, 0.80, 3.55);
          this.camera.lookAt(0, 0.72, 0);
          resolve(true);
        },
        undefined,
        (err) => reject(err)
      );
    });
  }

  async loadAnime25D(imageUrl) {
    this.clearModel();
    return new Promise((resolve, reject) => {
      this.texLoader.load(
        imageUrl,
        (tex) => {
          this.anime25d = new Anime25DMesh(tex);
          this.modelRoot.add(this.anime25d.root);
          this.camera.position.set(0, 0.76, 3.45);
          this.camera.lookAt(0, 0.75, 0);
          resolve(true);
        },
        undefined,
        (err) => reject(err)
      );
    });
  }

  _curlFingersNaturally(vrm) {
    const hum = vrm.humanoid;
    if (!hum) return;
    const fingers = ['Index', 'Middle', 'Ring', 'Little'];
    for (const side of ['left', 'right']) {
      const sign = side === 'left' ? this.signs.lArmDownZ : this.signs.rArmDownZ;
      for (const f of fingers) {
        const p = hum.getNormalizedBoneNode(`${side}${f}Proximal`);
        const m = hum.getNormalizedBoneNode(`${side}${f}Intermediate`);
        if (p) p.rotation.z = sign * 0.18;
        if (m) m.rotation.z = sign * 0.24;
      }
    }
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
    const closeT = 0.06;
    const holdT = 0.03;
    const openT = 0.09;
    if (this.blinkTimer < closeT) return this.blinkTimer / closeT;
    if (this.blinkTimer < closeT + holdT) return 1.0;
    if (this.blinkTimer < closeT + holdT + openT) {
      return 1.0 - (this.blinkTimer - closeT - holdT) / openT;
    }
    this.blinking = false;
    this.nextBlink = 2.5 + Math.random() * 3.2;
    return 0.0;
  }

  _updateVRM(dt, anim) {
    const vrm = this.vrm;
    if (!vrm) return;
    const hum = vrm.humanoid;
    const getBone = (name) => hum?.getNormalizedBoneNode(name);
    const s = this.signs;

    this.lookTarget.position.set(
      anim.lookX * 1.5,
      1.36 + anim.lookY * 0.85,
      2.6
    );

    this.hangPivot.rotation.z = anim.hangAngle;
    this.modelRoot.rotation.y = anim.facingYaw;
    this.modelRoot.rotation.z = 0;
    // Keep 3D VRM scale clean (landing uses real knee squat, not pancake squash!)
    const sx = 1 + (anim.scaleX - 1) * 0.35;
    const sy = 1 + (anim.scaleY - 1) * 0.35;
    this.modelRoot.scale.set(sx, sy, sx);
    // Keep groundOffset applied continuously BEFORE vrm.update(dt) so SpringBones never jitter!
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

    // Manage mode-driven VRMA clips (rage -> angry.vrma, study -> thinking.vrma)
    // and cancel one-shot VRMA clips when entering physical movement/eat states.
    if (this.oneshotAction) {
      if (['walk', 'drag', 'fall', 'sit', 'sleep', 'eat'].includes(anim.mode)) {
        this._stopOneshotVRMA();
      } else if (anim.mode === 'idle') {
        this.oneshotRemaining -= dt;
        if (this.oneshotRemaining <= 0) {
          this._stopOneshotVRMA();
        }
      }
    }
    if (anim.mode === 'rage' && this.vrmaLibrary.rage && this.oneshotName !== 'rage') {
      this._startVRMAClip('rage', 4.0, true);
    } else if (anim.mode === 'study' && this.vrmaLibrary.study && this.oneshotName !== 'study') {
      this._startVRMAClip('study', 4.0, true);
    } else if (anim.mode === 'idle' && (this.oneshotName === 'rage' || this.oneshotName === 'study')) {
      this._stopOneshotVRMA();
    }

    // Periodic natural idle micro-animations (lookaround / relax) like Desktop Mate!
    if (anim.mode === 'idle' && !anim.performing && !this.oneshotAction && (this.state.landSquash || 0) < 0.01) {
      this.nextIdleVariation -= dt;
      if (this.nextIdleVariation <= 0) {
        this.nextIdleVariation = 15.0 + Math.random() * 10.0;
        const pick = Math.random() < 0.55 ? 'lookaround' : 'bow';
        if (this.vrmaLibrary[pick]) {
          this._startVRMAClip(pick, 3.4, false);
        }
      }
    }

    const hasOneshotVrma = Boolean(this.oneshotAction);
    this.oneshotWeight = damp(this.oneshotWeight, hasOneshotVrma ? 1.0 : 0.0, 9.0, dt);

    // Drive studio VRMA mocap idle seamlessly when standing idle (with smooth crossfade)
    const useVrmaIdle =
      this.mixer &&
      this.idleAction &&
      anim.mode === 'idle' &&
      !anim.performing &&
      !hasOneshotVrma &&
      (this.state.landSquash || 0) < 0.01;
    this.vrmaWeight = damp(this.vrmaWeight, useVrmaIdle ? 1.0 : 0.0, 9.0, dt);
    if (this.mixer) {
      if (this.idleAction) {
        this.idleAction.setEffectiveWeight(this.vrmaWeight);
      }
      this.mixer.update(dt);
    }

    const totalVrma = clamp(this.vrmaWeight + this.oneshotWeight, 0.0, 1.0);
    const proc = 1.0 - totalVrma;

    if (hips && proc > 0.02) {
      if (hips.userData.baseX === undefined) hips.userData.baseX = hips.position.x;
      if (hips.userData.baseY === undefined) hips.userData.baseY = hips.position.y;
      hips.position.x = THREE.MathUtils.lerp(hips.position.x, hips.userData.baseX + anim.hipX, proc);
      hips.position.y = THREE.MathUtils.lerp(hips.position.y, hips.userData.baseY + anim.hipY, proc);
      hips.rotation.y = THREE.MathUtils.lerp(hips.rotation.y, anim.spineYaw * 0.42, proc);
      hips.rotation.z = THREE.MathUtils.lerp(hips.rotation.z, anim.spineRoll * 0.42, proc);
    }
    if (spine && proc > 0.02) {
      spine.rotation.x = THREE.MathUtils.lerp(spine.rotation.x, s.spineFwdX * (anim.spineFwd + breath * 0.015), proc);
      spine.rotation.y = THREE.MathUtils.lerp(spine.rotation.y, anim.spineYaw * 0.58, proc);
      spine.rotation.z = THREE.MathUtils.lerp(spine.rotation.z, anim.spineRoll * 0.58, proc);
    }
    if (chest && proc > 0.02) {
      chest.rotation.x = THREE.MathUtils.lerp(chest.rotation.x, s.spineFwdX * (breath * 0.022), proc);
      chest.rotation.z = THREE.MathUtils.lerp(chest.rotation.z, anim.spineRoll * 0.25, proc);
    }
    // Always layer live mouse head-tracking cleanly on top of both VRMA and procedural poses!
    if (neck) {
      neck.rotation.y = anim.headYaw * 0.42;
      neck.rotation.x = s.spineFwdX * (anim.headPitch * 0.42);
      neck.rotation.z = anim.headRoll * 0.35;
    }
    if (head) {
      head.rotation.y = anim.headYaw * 0.52;
      head.rotation.x = s.spineFwdX * (anim.headPitch * 0.52);
      head.rotation.z = anim.headRoll * 0.35;
    }

    // Calibrated shoulders, 3-axis arms, wrists & legs blend smoothly out when studio VRMA idle is active
    if (proc > 0.02) {
      if (lShoulder) {
        lShoulder.rotation.z = THREE.MathUtils.lerp(lShoulder.rotation.z, s.lShoulderUpZ * anim.lShoulderUp, proc);
      }
      if (rShoulder) {
        rShoulder.rotation.z = THREE.MathUtils.lerp(rShoulder.rotation.z, s.rShoulderUpZ * anim.rShoulderUp, proc);
      }
      if (lUpperArm) {
        lUpperArm.rotation.order = 'XYZ';
        lUpperArm.rotation.z = THREE.MathUtils.lerp(lUpperArm.rotation.z, s.lArmDownZ * anim.lArmDown, proc);
        lUpperArm.rotation.y = THREE.MathUtils.lerp(lUpperArm.rotation.y, s.lArmHorizY * anim.lArmHoriz, proc);
        lUpperArm.rotation.x = THREE.MathUtils.lerp(lUpperArm.rotation.x, s.lArmFwdX * anim.lArmFwd, proc);
      }
      if (rUpperArm) {
        rUpperArm.rotation.order = 'XYZ';
        rUpperArm.rotation.z = THREE.MathUtils.lerp(rUpperArm.rotation.z, s.rArmDownZ * anim.rArmDown, proc);
        rUpperArm.rotation.y = THREE.MathUtils.lerp(rUpperArm.rotation.y, s.rArmHorizY * anim.rArmHoriz, proc);
        rUpperArm.rotation.x = THREE.MathUtils.lerp(rUpperArm.rotation.x, s.rArmFwdX * anim.rArmFwd, proc);
      }
      if (lLowerArm) {
        lLowerArm.rotation.y = THREE.MathUtils.lerp(lLowerArm.rotation.y, s.lElbowInY * anim.lElbowIn, proc);
        lLowerArm.rotation.z = THREE.MathUtils.lerp(lLowerArm.rotation.z, -s.lArmDownZ * anim.lElbowUp, proc);
      }
      if (rLowerArm) {
        rLowerArm.rotation.y = THREE.MathUtils.lerp(rLowerArm.rotation.y, s.rElbowInY * anim.rElbowIn, proc);
        rLowerArm.rotation.z = THREE.MathUtils.lerp(rLowerArm.rotation.z, -s.rArmDownZ * anim.rElbowUp, proc);
      }
      if (lHand) {
        lHand.rotation.z = THREE.MathUtils.lerp(lHand.rotation.z, s.lArmDownZ * anim.lWristZ, proc);
        lHand.rotation.y = THREE.MathUtils.lerp(lHand.rotation.y, s.lElbowInY * anim.lWristY, proc);
      }
      if (rHand) {
        rHand.rotation.z = THREE.MathUtils.lerp(rHand.rotation.z, s.rArmDownZ * anim.rWristZ, proc);
        rHand.rotation.y = THREE.MathUtils.lerp(rHand.rotation.y, s.rElbowInY * anim.rWristY, proc);
      }
      if (lUpperLeg) {
        lUpperLeg.rotation.x = THREE.MathUtils.lerp(lUpperLeg.rotation.x, s.lThighFwdX * anim.lThighFwd, proc);
        lUpperLeg.rotation.z = THREE.MathUtils.lerp(lUpperLeg.rotation.z, s.lThighOutZ * anim.lThighOut, proc);
      }
      if (rUpperLeg) {
        rUpperLeg.rotation.x = THREE.MathUtils.lerp(rUpperLeg.rotation.x, s.rThighFwdX * anim.rThighFwd, proc);
        rUpperLeg.rotation.z = THREE.MathUtils.lerp(rUpperLeg.rotation.z, s.rThighOutZ * anim.rThighOut, proc);
      }
      if (lLowerLeg) {
        lLowerLeg.rotation.x = THREE.MathUtils.lerp(lLowerLeg.rotation.x, s.lKneeBackX * Math.max(0, anim.lKneeBack), proc);
      }
      if (rLowerLeg) {
        rLowerLeg.rotation.x = THREE.MathUtils.lerp(rLowerLeg.rotation.x, s.rKneeBackX * Math.max(0, anim.rKneeBack), proc);
      }
      if (lFoot) {
        lFoot.rotation.x = THREE.MathUtils.lerp(lFoot.rotation.x, s.lFootDownX * anim.lFootDown, proc);
      }
      if (rFoot) {
        rFoot.rotation.x = THREE.MathUtils.lerp(rFoot.rotation.x, s.rFootDownX * anim.rFootDown, proc);
      }
    }

    // Smooth facial expressions
    const em = vrm.expressionManager;
    if (em) {
      const oneshotHappy = ['wave', 'dance', 'jump', 'shy', 'bow'].includes(this.oneshotName);
      const targets = {
        happy: (oneshotHappy || anim.expression === 'happy' || anim.expression === 'pat' || (anim.mode === 'eat' && !this.state.foodSpicy)) ? 0.85 : 0.0,
        angry: (this.oneshotName === 'rage' || anim.expression === 'angry' || anim.expression === 'rage' || (anim.mode === 'eat' && this.state.foodSpicy)) ? 0.90 : 0.0,
        sad: anim.expression === 'sad' ? 0.85 : 0.0,
        surprised: (this.oneshotName === 'surprised' || anim.expression === 'hit' || anim.mode === 'drag') ? 0.72 : 0.0,
        relaxed: (anim.mode === 'sleep' || this.oneshotName === 'stretch') ? 0.85 : 0.12,
        blink: anim.blink,
        aa: anim.mouthOpen,
      };
      for (const [k, targetVal] of Object.entries(targets)) {
        const cur = this._vrmExpressions[k] ?? 0;
        const next = damp(cur, targetVal, k === 'blink' ? 28 : 10, dt);
        this._vrmExpressions[k] = next;
        try {
          em.setValue(k, next);
        } catch (_) {}
      }
    }

    vrm.update(dt);
    this._updateGroundingAndShadows(dt, vrm, anim);
    this._updateHeldFood3D(vrm, anim);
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
      this.oneshotName === 'jump' ||
      this.performName === 'jump';

    // Measure current foot height WITHOUT snapping modelRoot.position.y back and forth!
    this.modelRoot.updateMatrixWorld(true);

    const pL = new THREE.Vector3();
    const pR = new THREE.Vector3();
    const hasFeet = Boolean(lf && rf);
    if (hasFeet) {
      lf.getWorldPosition(pL);
      rf.getWorldPosition(pR);
      const currentLowestSole = Math.min(pL.y, pR.y) - this.soleOffset;
      const unpinnedLowestSole = currentLowestSole - this.groundOffset;
      const rawTarget = airborne ? 0 : clamp(-unpinnedLowestSole, -0.18, 0.18);
      // Deadzone prevents micro-oscillation when VRMA shifts weight between feet
      if (Math.abs(rawTarget - this.groundOffset) > 0.004 || airborne) {
        this.groundOffset = damp(this.groundOffset, rawTarget, 8, dt);
      }
    } else {
      this.groundOffset = damp(this.groundOffset, 0, 8, dt);
    }

    this.modelRoot.position.y = -1.38 + anim.rootY + this.groundOffset;
    this.modelRoot.updateMatrixWorld(true);

    if (hasFeet && anim.mode !== 'drag' && anim.mode !== 'fall') {
      lf.getWorldPosition(pL);
      rf.getWorldPosition(pR);
      const lH = Math.max(0, pL.y - this.soleOffset);
      const rH = Math.max(0, pR.y - this.soleOffset);
      const lAlpha = clamp(1.0 - lH / 0.22, 0, 1) * 0.72;
      const rAlpha = clamp(1.0 - rH / 0.22, 0, 1) * 0.72;
      this.lFootShadow.visible = lAlpha > 0.02;
      this.rFootShadow.visible = rAlpha > 0.02;
      this.lFootShadow.position.set(pL.x, 0.006, pL.z + 0.02);
      this.rFootShadow.position.set(pR.x, 0.006, pR.z + 0.02);
      this.lFootShadow.material.opacity = lAlpha;
      this.rFootShadow.material.opacity = rAlpha;
      const lS = 0.85 + (1 - clamp(lH / 0.22, 0, 1)) * 0.20;
      const rS = 0.85 + (1 - clamp(rH / 0.22, 0, 1)) * 0.20;
      this.lFootShadow.scale.set(lS, lS, 1);
      this.rFootShadow.scale.set(rS, rS, 1);
      // Center main cast shadow between both feet
      this.shadowMesh.position.set((pL.x + pR.x) * 0.5, 0.003, (pL.z + pR.z) * 0.5);
    } else {
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
    }
  }

  _updateHeldFood3D(vrm, anim) {
    const foodUrl = this.state.foodUrl || '';
    if (anim.mode !== 'eat' || !foodUrl) {
      this.foodSprite.visible = false;
      return;
    }
    if (this.currentFoodUrl !== foodUrl) {
      this.currentFoodUrl = foodUrl;
      if (this.foodTexCache[foodUrl]) {
        this.foodSprite.material.map = this.foodTexCache[foodUrl];
        this.foodSprite.material.needsUpdate = true;
      } else {
        this.texLoader.load(foodUrl, (tex) => {
          tex.colorSpace = THREE.SRGBColorSpace;
          this.foodTexCache[foodUrl] = tex;
          if (this.currentFoodUrl === foodUrl) {
            this.foodSprite.material.map = tex;
            this.foodSprite.material.needsUpdate = true;
          }
        });
      }
    }
    if (!this.foodSprite.material.map) {
      this.foodSprite.visible = false;
      return;
    }
    const hum = vrm.humanoid;
    const rHand = hum?.getNormalizedBoneNode('rightHand') || hum?.getRawBoneNode('rightHand');
    const head = hum?.getNormalizedBoneNode('head') || hum?.getRawBoneNode('head');
    const pos = new THREE.Vector3(0.06, 1.24, 0.24);
    if (rHand) {
      rHand.getWorldPosition(pos);
      if (head) {
        const hp = new THREE.Vector3();
        head.getWorldPosition(hp);
        // Place food neatly at mouth/chin height without covering the eyes
        pos.lerp(hp.add(new THREE.Vector3(-0.07, -0.10, 0.14)), 0.45);
      }
      pos.z += 0.06;
    }
    const prog = clamp(this.state.eatProgress || 0, 0, 1);
    const biteBob = Math.sin(this.elapsed * 7.5) * 0.015;
    pos.y += biteBob;
    const remain = clamp(1.0 - Math.max(0, prog - 0.12) * 0.88, 0.16, 1.0);
    const sz = 0.17 * remain;
    this.foodSprite.position.copy(pos);
    this.foodSprite.scale.set(sz, sz, 1);
    this.foodSprite.material.opacity = clamp((1.0 - prog) * 4.5, 0.0, 1.0);
    this.foodSprite.visible = this.foodSprite.material.opacity > 0.02;
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const now = performance.now();
    const dt = Math.min(0.05, Math.max(0.001, (now - this.lastNow) / 1000));
    this.lastNow = now;
    this.elapsed += dt;

    const st = this.state;
    const mode = st.mode || 'idle';
    const t = this.elapsed;

    this.smooth.lookX = damp(this.smooth.lookX, clamp(st.lookX || 0, -1, 1), 8.5, dt);
    this.smooth.lookY = damp(this.smooth.lookY, clamp(st.lookY || 0, -1, 1), 8.5, dt);
    this.smooth.patIntensity = damp(this.smooth.patIntensity, st.patIntensity || 0, 9.0, dt);

    // Cancel one-shot performance when switching into active physical states
    if (this.performName && mode !== 'idle') {
      this.performName = '';
      this.performTime = 0;
      this.performDuration = 0;
    }

    // 1. IDLE: relaxed natural anime contrapposto standing pose
    let facingYaw = 0;
    let bodyTiltZ = 0;
    let hipX = 0.012 + Math.sin(t * 0.85) * 0.008;
    let hipY = Math.sin(t * 2.0) * 0.008;
    let rootY = 0;
    let spineFwd = 0.025;
    let spineYaw = Math.sin(t * 0.9) * 0.035;
    let spineRoll = -0.02 + Math.sin(t * 1.1) * 0.018;
    let headYaw = this.smooth.lookX * 0.28;
    let headPitch = -this.smooth.lookY * 0.16 + Math.sin(t * 1.4) * 0.018;
    let headRoll = 0.03 + Math.sin(t * 1.05 + 0.6) * 0.04;
    let lShoulderUp = -0.06;
    let rShoulderUp = -0.06;
    let lArmDown = 1.34 + Math.sin(t * 2.0) * 0.018;
    let rArmDown = 1.34 + Math.sin(t * 2.0) * 0.018;
    let lArmFwd = 0.06 + Math.sin(t * 1.4) * 0.02;
    let rArmFwd = 0.06 - Math.sin(t * 1.4) * 0.02;
    let lArmHoriz = 0.08;
    let rArmHoriz = 0.08;
    let lElbowIn = 0.24;
    let rElbowIn = 0.24;
    let lElbowUp = 0;
    let rElbowUp = 0;
    let lWristZ = 0.08;
    let rWristZ = 0.08;
    let lWristY = 0;
    let rWristY = 0;
    let lThighFwd = 0.03;
    let rThighFwd = -0.02;
    let lThighOut = 0.035;
    let rThighOut = 0.025;
    let lKneeBack = 0.05;
    let rKneeBack = 0.03;
    let lFootDown = 0;
    let rFootDown = 0;
    let mouthOpen = 0;

    if (mode === 'walk') {
      // 2. WALK: smooth, natural anime stroll with real forward arm swing & hip transfer
      const gait = t * 6.4;
      const dir = st.direction >= 0 ? 1 : -1;
      const ls = Math.sin(gait);
      const lc = Math.cos(gait);
      facingYaw = dir * 0.50;
      hipX = lc * 0.018;
      hipY = Math.abs(ls) * 0.026 - 0.014;
      spineFwd = 0.06;
      spineYaw = ls * 0.085;
      spineRoll = lc * 0.032;

      lThighFwd = ls * 0.38;
      rThighFwd = -ls * 0.38;
      lThighOut = 0.025;
      rThighOut = 0.025;
      lKneeBack = 0.08 + Math.max(0, lc) * 0.50;
      rKneeBack = 0.08 + Math.max(0, -lc) * 0.50;
      lFootDown = Math.max(0, -ls) * 0.18;
      rFootDown = Math.max(0, ls) * 0.18;

      lShoulderUp = -0.05;
      rShoulderUp = -0.05;
      lArmDown = 1.32;
      rArmDown = 1.32;
      lArmFwd = -ls * 0.42;
      rArmFwd = ls * 0.42;
      lArmHoriz = 0.06;
      rArmHoriz = 0.06;
      lElbowIn = 0.28 + Math.max(0, -ls) * 0.28;
      rElbowIn = 0.28 + Math.max(0, ls) * 0.28;
      lWristZ = 0.10;
      rWristZ = 0.10;
    } else if (mode === 'drag') {
      // 3. DRAG (picked up by collar/head!):
      // Arms hang softly close to body with gently bent elbows & drooping wrists (NOT A-pose!)
      rootY = 0;
      hipX = 0;
      spineFwd = 0.05;
      spineRoll = -this.hangAngle * 0.35;
      lShoulderUp = 0.04;
      rShoulderUp = 0.04;
      lArmDown = 1.38 + Math.sin(t * 3.4) * 0.03;
      rArmDown = 1.38 - Math.sin(t * 3.4) * 0.03;
      lArmFwd = 0.28 + Math.sin(t * 3.8) * 0.05;
      rArmFwd = 0.28 - Math.sin(t * 3.8) * 0.05;
      lArmHoriz = 0.08;
      rArmHoriz = 0.08;
      lElbowIn = 0.72 + Math.sin(t * 3.4) * 0.06;
      rElbowIn = 0.72 - Math.sin(t * 3.4) * 0.06;
      lElbowUp = 0.0;
      rElbowUp = 0.0;
      lWristZ = 0.22;
      rWristZ = 0.22;
      // Legs hang softly down with relaxed knees & playful gentle dangle kick
      lThighFwd = 0.12 + Math.sin(t * 3.8) * 0.12;
      rThighFwd = 0.12 - Math.sin(t * 3.8) * 0.12;
      lThighOut = 0.02;
      rThighOut = 0.02;
      lKneeBack = 0.34 + Math.max(0, Math.sin(t * 3.8 - 0.5)) * 0.22;
      rKneeBack = 0.34 + Math.max(0, -Math.sin(t * 3.8 - 0.5)) * 0.22;
      lFootDown = 0.34;
      rFootDown = 0.34;
      headRoll = -this.hangAngle * 0.35;
    } else if (mode === 'fall') {
      // 4. FALL: natural mid-air balance pose (not T-pose!)
      bodyTiltZ = clamp((st.vx || 0) * 0.0002, -0.15, 0.15);
      lShoulderUp = 0.10;
      rShoulderUp = 0.10;
      lArmDown = 0.88;
      rArmDown = 0.88;
      lArmFwd = 0.28;
      rArmFwd = 0.28;
      lArmHoriz = 0.18;
      rArmHoriz = 0.18;
      lElbowIn = 0.62;
      rElbowIn = 0.62;
      lElbowUp = 0.22;
      rElbowUp = 0.22;
      lThighFwd = 0.24;
      rThighFwd = 0.12;
      lKneeBack = 0.48;
      rKneeBack = 0.32;
      lFootDown = 0.30;
      rFootDown = 0.30;
    } else if (mode === 'sit') {
      // 5. SIT: cute graceful 3/4 seated pose with hands resting softly in lap
      facingYaw = 0.28;
      hipX = 0;
      hipY = -0.26;
      spineFwd = 0.06;
      lThighFwd = 1.10;
      rThighFwd = 1.10;
      lThighOut = 0.06;
      rThighOut = 0.06;
      lKneeBack = 1.18 + Math.sin(t * 2.2) * 0.08;
      rKneeBack = 1.18 - Math.sin(t * 2.2) * 0.08;
      lFootDown = 0.20;
      rFootDown = 0.20;
      lShoulderUp = -0.06;
      rShoulderUp = -0.06;
      lArmDown = 1.28;
      rArmDown = 1.28;
      lArmFwd = 0.40;
      rArmFwd = 0.40;
      lArmHoriz = 0.14;
      rArmHoriz = 0.14;
      lElbowIn = 0.56;
      rElbowIn = 0.56;
      lWristZ = 0.14;
      rWristZ = 0.14;
    } else if (mode === 'sleep') {
      facingYaw = 0.22;
      hipX = 0;
      hipY = -0.25 + Math.sin(t * 1.1) * 0.01;
      spineFwd = 0.10;
      headPitch = 0.26 + Math.sin(t * 1.1) * 0.04;
      headRoll = 0.14;
      lThighFwd = 1.06;
      rThighFwd = 1.06;
      lThighOut = 0.05;
      rThighOut = 0.05;
      lKneeBack = 1.14;
      rKneeBack = 1.14;
      lShoulderUp = -0.07;
      rShoulderUp = -0.07;
      lArmDown = 1.28;
      rArmDown = 1.28;
      lArmFwd = 0.36;
      rArmFwd = 0.36;
      lArmHoriz = 0.14;
      rArmHoriz = 0.14;
      lElbowIn = 0.58;
      rElbowIn = 0.58;
    } else if (mode === 'eat') {
      // 6. EAT / FEED: right hand brings 3D food neatly up to mouth + happy nibbling!
      const nibble = Math.sin(t * 7.2);
      rShoulderUp = 0.06;
      rArmDown = 1.16;
      rArmFwd = 0.78 + nibble * 0.05;
      rArmHoriz = 0.48;
      rElbowIn = 1.58 + nibble * 0.08;
      rElbowUp = 0.42;
      rWristY = 0.25;
      lShoulderUp = -0.05;
      lArmDown = 1.34;
      lArmFwd = 0.22;
      lElbowIn = 0.48;
      mouthOpen = Math.max(0, Math.sin(t * 9.5)) * 0.58;
      headPitch = 0.08 + Math.sin(t * 4.8) * 0.05;
      headRoll = Math.sin(t * 2.8) * 0.06;
    } else if (mode === 'rage') {
      hipY = Math.abs(Math.sin(t * 11.0)) * 0.032;
      spineFwd = 0.08;
      headYaw = Math.sin(t * 13.0) * 0.14;
      lShoulderUp = 0.08;
      rShoulderUp = 0.08;
      lArmDown = 1.08;
      rArmDown = 1.08;
      lArmFwd = 0.42 + Math.sin(t * 11.0) * 0.22;
      rArmFwd = 0.42 - Math.sin(t * 11.0) * 0.22;
      lArmHoriz = 0.18;
      rArmHoriz = 0.18;
      lElbowIn = 1.15;
      rElbowIn = 1.15;
      lElbowUp = 0.35;
      rElbowUp = 0.35;
    }

    // Real knee-bend landing crouch (instead of flat rubber squash!)
    const landSquash = clamp(st.landSquash || 0, 0, 0.2);
    if (landSquash > 0.005 && mode === 'idle') {
      const k = clamp(landSquash * 5.0, 0, 1);
      hipY -= k * 0.12;
      spineFwd += k * 0.14;
      lThighFwd += k * 0.42;
      rThighFwd += k * 0.42;
      lKneeBack += k * 0.72;
      rKneeBack += k * 0.72;
      lArmDown -= k * 0.18;
      rArmDown -= k * 0.18;
      lArmFwd += k * 0.22;
      rArmFwd += k * 0.22;
    }

    if (this.smooth.patIntensity > 0.05) {
      const p = this.smooth.patIntensity;
      headRoll += Math.sin(t * 5.0) * 0.13 * p;
      headPitch += -0.07 * p;
      hipY += Math.abs(Math.sin(t * 5.0)) * 0.015 * p;
    }

    // Active full-body 3D performance actions (triggered from right-click menu or auto!)
    let performing = false;
    let performExpr = '';
    if (this.performName) {
      this.performTime += dt;
      if (this.performTime >= this.performDuration) {
        this.performName = '';
        this.performTime = 0;
        this.performDuration = 0;
      } else {
        performing = true;
        const p = this.performTime / this.performDuration;
        const env = Math.sin(Math.min(1, p / 0.14) * Math.PI * 0.5) *
                    Math.sin(Math.min(1, (1 - p) / 0.18) * Math.PI * 0.5);
        const pt = this.performTime;

        if (this.performName === 'wave') {
          // Cute, natural anime greeting wave: elbow tucked softly, forearm waving near cheek!
          const wv = Math.sin(pt * 11.5);
          rShoulderUp = THREE.MathUtils.lerp(-0.06, 0.10, env);
          rArmDown = THREE.MathUtils.lerp(1.34, 0.68, env);
          rArmFwd = 0.22 * env;
          rArmHoriz = 0.30 * env;
          rElbowIn = 0.36 * env;
          rElbowUp = (1.92 + wv * 0.26) * env;
          rWristZ = (-0.16 - wv * 0.22) * env;
          rWristY = 0.16 * env;
          // Relaxed left arm & natural hip contrapposto
          lShoulderUp = -0.07;
          lArmDown = 1.34;
          lArmFwd = 0.08;
          lElbowIn = 0.32;
          hipX = -0.022 * env;
          spineRoll = -0.07 * env;
          headRoll = (0.09 + Math.sin(pt * 4.2) * 0.06) * env;
          lThighOut = 0.04;
          rThighOut = 0.03;
          lKneeBack = 0.06;
          performExpr = 'happy';
        } else if (this.performName === 'dance') {
          // Joyful rhythmic anime idol bounce & arm groove!
          const beat = pt * 8.5;
          const bs = Math.sin(beat);
          const bc = Math.cos(beat);
          facingYaw = Math.sin(pt * 2.2) * 0.38 * env;
          hipX = bs * 0.042 * env;
          hipY = (Math.abs(bc) * 0.055 - 0.02) * env;
          spineRoll = -bs * 0.10 * env;
          spineYaw = bs * 0.14 * env;
          lShoulderUp = (0.06 + bs * 0.08) * env;
          rShoulderUp = (0.06 - bs * 0.08) * env;
          lArmDown = THREE.MathUtils.lerp(1.34, 0.62 - bs * 0.32, env);
          rArmDown = THREE.MathUtils.lerp(1.34, 0.62 + bs * 0.32, env);
          lArmFwd = 0.32 * env;
          rArmFwd = 0.32 * env;
          lArmHoriz = 0.25 * env;
          rArmHoriz = 0.25 * env;
          lElbowIn = 0.65 * env;
          rElbowIn = 0.65 * env;
          lElbowUp = (1.15 + bs * 0.35) * env;
          rElbowUp = (1.15 - bs * 0.35) * env;
          lThighFwd = Math.max(0, bs) * 0.26 * env;
          rThighFwd = Math.max(0, -bs) * 0.26 * env;
          lKneeBack = (0.10 + Math.max(0, bs) * 0.45) * env;
          rKneeBack = (0.10 + Math.max(0, -bs) * 0.45) * env;
          headRoll = bs * 0.14 * env;
          performExpr = 'happy';
        } else if (this.performName === 'stretch') {
          // Big refreshing overhead anime stretch with lifted shoulders & soft elbows!
          lShoulderUp = 0.22 * env;
          rShoulderUp = 0.22 * env;
          lArmDown = THREE.MathUtils.lerp(1.34, -0.92, env);
          rArmDown = THREE.MathUtils.lerp(1.34, -0.92, env);
          lArmHoriz = 0.24 * env;
          rArmHoriz = 0.24 * env;
          lElbowIn = 0.32 * env;
          rElbowIn = 0.32 * env;
          lElbowUp = 0.36 * env;
          rElbowUp = 0.36 * env;
          spineFwd = -0.14 * env;
          headPitch = -0.18 * env;
          hipY = 0.03 * env;
          mouthOpen = 0.45 * env;
          performExpr = 'sleep';
        } else if (this.performName === 'jump') {
          // Energetic crouch -> high joyful jump -> soft landing!
          if (p < 0.22) {
            const c = p / 0.22;
            hipY = -0.14 * c;
            spineFwd = 0.16 * c;
            lThighFwd = 0.45 * c;
            rThighFwd = 0.45 * c;
            lKneeBack = 0.78 * c;
            rKneeBack = 0.78 * c;
            lArmFwd = -0.35 * c;
            rArmFwd = -0.35 * c;
            lElbowIn = 0.45 * c;
            rElbowIn = 0.45 * c;
          } else if (p < 0.78) {
            const jp = (p - 0.22) / 0.56;
            const arc = Math.sin(jp * Math.PI);
            rootY = arc * 0.34;
            lShoulderUp = 0.18 * arc;
            rShoulderUp = 0.18 * arc;
            lArmDown = THREE.MathUtils.lerp(1.34, -0.45, arc);
            rArmDown = THREE.MathUtils.lerp(1.34, -0.45, arc);
            lElbowUp = 0.45 * arc;
            rElbowUp = 0.45 * arc;
            lKneeBack = 0.72 * arc;
            rKneeBack = 0.72 * arc;
            lFootDown = 0.48 * arc;
            rFootDown = 0.48 * arc;
            performExpr = 'happy';
          } else {
            const lp = 1 - (p - 0.78) / 0.22;
            hipY = -0.10 * lp;
            lThighFwd = 0.32 * lp;
            rThighFwd = 0.32 * lp;
            lKneeBack = 0.55 * lp;
            rKneeBack = 0.55 * lp;
          }
        } else if (this.performName === 'shy') {
          // Cute shy anime pose: hands folded neatly inward in front of chest/chin, gentle sway!
          const sw = Math.sin(pt * 3.4);
          lShoulderUp = 0.04 * env;
          rShoulderUp = 0.04 * env;
          lArmDown = THREE.MathUtils.lerp(1.34, 1.18, env);
          rArmDown = THREE.MathUtils.lerp(1.34, 1.18, env);
          lArmFwd = 0.72 * env;
          rArmFwd = 0.72 * env;
          lArmHoriz = 0.58 * env;
          rArmHoriz = 0.58 * env;
          lElbowIn = 1.65 * env;
          rElbowIn = 1.65 * env;
          lElbowUp = 0.22 * env;
          rElbowUp = 0.22 * env;
          lWristY = 0.30 * env;
          rWristY = 0.30 * env;
          hipX = sw * 0.02 * env;
          headRoll = sw * 0.15 * env;
          headPitch = 0.12 * env;
          spineYaw = sw * 0.14 * env;
          lThighOut = -0.04 * env;
          rThighOut = -0.04 * env;
          lKneeBack = 0.08 * env;
          rKneeBack = 0.08 * env;
          performExpr = 'happy';
        } else if (this.performName === 'bow') {
          // Polite anime 40-degree forward bow!
          spineFwd = 0.65 * env;
          headPitch = 0.24 * env;
          lArmDown = 1.34;
          rArmDown = 1.34;
          lArmFwd = 0.20 * env;
          rArmFwd = 0.20 * env;
          lElbowIn = 0.28;
          rElbowIn = 0.28;
          performExpr = 'happy';
        }
      }
    }

    // Damped pendulum spring around the collar/head pivot (y = 1.38)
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

    const sm = this.smooth;
    sm.facingYaw = damp(sm.facingYaw, facingYaw, 9, dt);
    sm.bodyTiltZ = damp(sm.bodyTiltZ, bodyTiltZ, 12, dt);
    sm.hipX = damp(sm.hipX, hipX, 11, dt);
    sm.hipY = damp(sm.hipY, hipY, 12, dt);
    sm.rootY = damp(sm.rootY, rootY, 12, dt);
    sm.spineFwd = damp(sm.spineFwd, spineFwd, 10, dt);
    sm.spineYaw = damp(sm.spineYaw, spineYaw, 10, dt);
    sm.spineRoll = damp(sm.spineRoll, spineRoll, 10, dt);
    sm.headYaw = damp(sm.headYaw, headYaw, 12, dt);
    sm.headPitch = damp(sm.headPitch, headPitch, 12, dt);
    sm.headRoll = damp(sm.headRoll, headRoll, 12, dt);
    sm.lShoulderUp = damp(sm.lShoulderUp, lShoulderUp, 11, dt);
    sm.rShoulderUp = damp(sm.rShoulderUp, rShoulderUp, 11, dt);
    sm.lArmDown = damp(sm.lArmDown, lArmDown, 11, dt);
    sm.rArmDown = damp(sm.rArmDown, rArmDown, 11, dt);
    sm.lArmFwd = damp(sm.lArmFwd, lArmFwd, 11, dt);
    sm.rArmFwd = damp(sm.rArmFwd, rArmFwd, 11, dt);
    sm.lArmHoriz = damp(sm.lArmHoriz, lArmHoriz, 11, dt);
    sm.rArmHoriz = damp(sm.rArmHoriz, rArmHoriz, 11, dt);
    sm.lElbowIn = damp(sm.lElbowIn, lElbowIn, 11, dt);
    sm.rElbowIn = damp(sm.rElbowIn, rElbowIn, 11, dt);
    sm.lElbowUp = damp(sm.lElbowUp, lElbowUp, 11, dt);
    sm.rElbowUp = damp(sm.rElbowUp, rElbowUp, 11, dt);
    sm.lWristZ = damp(sm.lWristZ, lWristZ, 12, dt);
    sm.rWristZ = damp(sm.rWristZ, rWristZ, 12, dt);
    sm.lWristY = damp(sm.lWristY, lWristY, 12, dt);
    sm.rWristY = damp(sm.rWristY, rWristY, 12, dt);
    sm.lThighFwd = damp(sm.lThighFwd, lThighFwd, 12, dt);
    sm.rThighFwd = damp(sm.rThighFwd, rThighFwd, 12, dt);
    sm.lThighOut = damp(sm.lThighOut, lThighOut, 12, dt);
    sm.rThighOut = damp(sm.rThighOut, rThighOut, 12, dt);
    sm.lKneeBack = damp(sm.lKneeBack, lKneeBack, 12, dt);
    sm.rKneeBack = damp(sm.rKneeBack, rKneeBack, 12, dt);
    sm.lFootDown = damp(sm.lFootDown, lFootDown, 12, dt);
    sm.rFootDown = damp(sm.rFootDown, rFootDown, 12, dt);

    const anim = {
      time: t,
      mode,
      performing,
      expression: performExpr || (this.smooth.patIntensity > 0.25 ? 'pat' : (st.expression || 'normal')),
      blink: this._computeBlink(dt),
      mouthOpen,
      lookX: sm.lookX,
      lookY: sm.lookY,
      vx: st.vx || 0,
      vy: st.vy || 0,
      facingYaw: sm.facingYaw,
      bodyTiltZ: sm.bodyTiltZ,
      hangAngle: this.hangAngle,
      hipX: sm.hipX,
      hipY: sm.hipY,
      rootY: sm.rootY,
      spineFwd: sm.spineFwd,
      spineYaw: sm.spineYaw,
      spineRoll: sm.spineRoll,
      headYaw: sm.headYaw,
      headPitch: sm.headPitch,
      headRoll: sm.headRoll,
      lShoulderUp: sm.lShoulderUp,
      rShoulderUp: sm.rShoulderUp,
      lArmDown: sm.lArmDown,
      rArmDown: sm.rArmDown,
      lArmFwd: sm.lArmFwd,
      rArmFwd: sm.rArmFwd,
      lArmHoriz: sm.lArmHoriz,
      rArmHoriz: sm.rArmHoriz,
      lElbowIn: sm.lElbowIn,
      rElbowIn: sm.rElbowIn,
      lElbowUp: sm.lElbowUp,
      rElbowUp: sm.rElbowUp,
      lWristZ: sm.lWristZ,
      rWristZ: sm.rWristZ,
      lWristY: sm.lWristY,
      rWristY: sm.rWristY,
      lThighFwd: sm.lThighFwd,
      rThighFwd: sm.rThighFwd,
      lThighOut: sm.lThighOut,
      rThighOut: sm.rThighOut,
      lKneeBack: sm.lKneeBack,
      rKneeBack: sm.rKneeBack,
      lFootDown: sm.lFootDown,
      rFootDown: sm.rFootDown,
      scaleX: clamp(st.tapScaleX || 1, 0.85, 1.15),
      scaleY: clamp(st.tapScaleY || 1, 0.85, 1.15),
    };

    // Dynamic soft contact shadow (fades away cleanly when lifted or falling!)
    const targetShadow = (mode === 'drag' || mode === 'fall') ? 0.0 : (mode === 'sit' || mode === 'sleep' ? 0.24 : 0.34);
    this.shadowOpacity = damp(this.shadowOpacity, targetShadow, 10, dt);
    this.shadowMesh.material.opacity = this.shadowOpacity;
    const shadowPulse = 1.0 + Math.sin(t * 2.0) * 0.03;
    this.shadowMesh.scale.set(shadowPulse, shadowPulse, 1);

    if (this.vrm) {
      this._updateVRM(dt, anim);
    } else if (this.glbRoot) {
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
      if (this.mixer) this.mixer.update(dt);
      this.hangPivot.rotation.z = anim.hangAngle;
      this.modelRoot.rotation.y = anim.facingYaw + anim.lookX * 0.28;
      this.modelRoot.rotation.x = -anim.lookY * 0.12 + (anim.mode === 'walk' ? 0.06 : 0);
      this.modelRoot.position.y = -1.38 + anim.rootY + anim.hipY;
      const b = 1.0 + Math.sin(t * 2.2) * 0.015;
      this.modelRoot.scale.set(anim.scaleX, anim.scaleY * b, anim.scaleX);
    } else if (this.anime25d) {
      this.lFootShadow.visible = false;
      this.rFootShadow.visible = false;
      // Soften rigid pivot tilt so the 2.5D mesh's own S-curve spring physics leads!
      this.hangPivot.rotation.z = anim.hangAngle * 0.45;
      this.modelRoot.position.y = -1.38;
      this.anime25d.update(dt, anim);
    }

    this.renderer.render(this.scene, this.camera);
  }
}

const stage = new DesklingStage3D();

window.deskling3d = {
  loadVRM: (url) => stage.loadVRM(url),
  loadGLB: (url) => stage.loadGLB(url),
  loadAnime25D: (url) => stage.loadAnime25D(url),
  setIdleVRMA: (url) => stage.setIdleVRMA(url),
  setVRMALibrary: (map) => stage.setVRMALibrary(map),
  playVRMA: (url, loop = false) => stage.playVRMA(url, loop),
  triggerAction: (name, duration = 2.6) => stage.triggerAction(name, duration),
  update: (patch) => stage.updateState(patch),
  debug: () => ({
    signs: stage.signs,
    vrmaWeight: stage.vrmaWeight,
    oneshotName: stage.oneshotName,
    oneshotWeight: stage.oneshotWeight,
    foodVisible: stage.foodSprite.visible,
    mode: stage.state.mode,
    performName: stage.performName,
  }),
  ready: true,
};
