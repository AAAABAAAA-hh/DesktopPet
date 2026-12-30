/**
 * Procedural 3D Companion Props:
 *  - HeadphonePropController: wireless studio headphones that pop onto the pet's
 *    head when system music rhythm is active, with beat-reactive LED accents.
 *  - CoffeePropController: warm steaming ceramic mug that floats gently beside
 *    the pet during late-night hours (22:00-04:30) or health-break nudges.
 *
 * Zero external assets required; full GPU resource disposal on teardown.
 */

import {
  CylinderGeometry,
  Group,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Quaternion,
  SphereGeometry,
  TorusGeometry,
  Vector3,
} from 'three';
import { clamp, damp } from './pose_engine.js';
import { isLateNightHour } from './stage_helpers.js';

const _headWorldPos = new Vector3();
const _headWorldQuat = new Quaternion();
const _offsetVec = new Vector3();
const _rootWorldPos = new Vector3();

function disposeGroup(group) {
  if (!group) return;
  group.traverse((obj) => {
    if (obj.geometry && typeof obj.geometry.dispose === 'function') {
      obj.geometry.dispose();
    }
    if (obj.material) {
      if (Array.isArray(obj.material)) {
        for (const m of obj.material) {
          if (m && typeof m.dispose === 'function') m.dispose();
        }
      } else if (typeof obj.material.dispose === 'function') {
        obj.material.dispose();
      }
    }
  });
}

export class HeadphonePropController {
  constructor(scene) {
    this.scene = scene;
    this.group = new Group();
    this.group.visible = false;
    this.scaleAlpha = 0.0;
    this._ledMats = [];
    this._buildMesh();
    if (scene) {
      scene.add(this.group);
    }
  }

  get visible() {
    return this.group.visible;
  }

  _buildMesh() {
    const bandMat = new MeshStandardMaterial({
      color: 0x3b354a,
      roughness: 0.42,
      metalness: 0.25,
    });
    const cupMat = new MeshStandardMaterial({
      color: 0xf7effc,
      roughness: 0.35,
      metalness: 0.15,
    });
    const padMat = new MeshStandardMaterial({
      color: 0x2a2535,
      roughness: 0.82,
      metalness: 0.05,
    });

    // Overhead headband arch
    const bandGeo = new TorusGeometry(0.118, 0.014, 10, 28, Math.PI * 1.06);
    const band = new Mesh(bandGeo, bandMat);
    band.rotation.z = -Math.PI * 0.03;
    band.position.set(0, 0.035, 0.005);
    this.group.add(band);

    // Left & right ear cups with glowing beat LED ring
    for (const side of [-1, 1]) {
      const cupGroup = new Group();
      cupGroup.position.set(side * 0.118, 0.025, 0.006);

      const shellGeo = new CylinderGeometry(0.044, 0.048, 0.036, 18);
      shellGeo.rotateZ(Math.PI * 0.5);
      const shell = new Mesh(shellGeo, cupMat);
      cupGroup.add(shell);

      const padGeo = new CylinderGeometry(0.043, 0.043, 0.018, 18);
      padGeo.rotateZ(Math.PI * 0.5);
      const pad = new Mesh(padGeo, padMat);
      pad.position.x = -side * 0.018;
      cupGroup.add(pad);

      const ledMat = new MeshBasicMaterial({ color: 0xff7cc8 });
      this._ledMats.push(ledMat);
      const ledGeo = new TorusGeometry(0.031, 0.0045, 8, 20);
      ledGeo.rotateY(Math.PI * 0.5);
      const led = new Mesh(ledGeo, ledMat);
      led.position.x = side * 0.019;
      cupGroup.add(led);

      this.group.add(cupGroup);
    }
  }

  update(dt, anim, vrm = null, anime25d = null, modelRoot = null) {
    const active =
      Boolean(anim && anim.musicActive) &&
      anim.mode !== 'sleep' &&
      anim.mode !== 'drag' &&
      anim.mode !== 'fall';

    this.scaleAlpha = damp(this.scaleAlpha, active ? 1.0 : 0.0, active ? 10.0 : 12.0, dt);
    if (this.scaleAlpha < 0.02) {
      this.group.visible = false;
      return;
    }
    this.group.visible = true;

    const beat = clamp(anim?.musicBeat || 0, 0, 1);
    const energy = clamp(anim?.musicEnergy || 0, 0, 1);
    const pulse = 1.0 + beat * 0.075;

    // Beat-reactive LED accent cycling softly between sakura pink and sky cyan
    const t = anim?.time || 0;
    for (const mat of this._ledMats) {
      const hue = (0.86 + Math.sin(t * 1.4) * 0.14 + beat * 0.06) % 1.0;
      mat.color.setHSL(hue, 0.85, 0.62 + energy * 0.22);
    }

    const headNode = vrm?.humanoid?.getNormalizedBoneNode?.('head');
    if (headNode) {
      headNode.getWorldPosition(_headWorldPos);
      headNode.getWorldQuaternion(_headWorldQuat);
      _offsetVec.set(0, 0.075, 0.008).applyQuaternion(_headWorldQuat);
      this.group.position.copy(_headWorldPos).add(_offsetVec);
      this.group.quaternion.copy(_headWorldQuat);
      const s = this.scaleAlpha * 1.04 * pulse;
      this.group.scale.set(s, s, s);
      return;
    }

    if (anime25d && modelRoot) {
      modelRoot.getWorldPosition(_rootWorldPos);
      const swayX = Math.sin(t * 4.2) * 0.035 * (0.4 + energy);
      this.group.position.set(
        _rootWorldPos.x + swayX,
        _rootWorldPos.y + 1.24,
        _rootWorldPos.z + 0.14
      );
      this.group.rotation.set(0, 0, Math.sin(t * 3.1) * 0.08 * (0.4 + beat));
      const s = this.scaleAlpha * 1.18 * pulse;
      this.group.scale.set(s, s, s);
      return;
    }

    if (modelRoot) {
      modelRoot.getWorldPosition(_rootWorldPos);
      this.group.position.set(_rootWorldPos.x, _rootWorldPos.y + 1.32, _rootWorldPos.z + 0.02);
      this.group.rotation.set(0, anim?.facingYaw || 0, 0);
      const s = this.scaleAlpha * 1.05 * pulse;
      this.group.scale.set(s, s, s);
    }
  }

  dispose() {
    if (this.scene && this.group) {
      this.scene.remove(this.group);
    }
    disposeGroup(this.group);
    this._ledMats = [];
  }
}

export class CoffeePropController {
  constructor(scene) {
    this.scene = scene;
    this.group = new Group();
    this.group.visible = false;
    this.scaleAlpha = 0.0;
    this._steamPuffs = [];
    this._buildMesh();
    if (scene) {
      scene.add(this.group);
    }
  }

  get visible() {
    return this.group.visible;
  }

  _buildMesh() {
    const mugMat = new MeshStandardMaterial({
      color: 0xf7efe4,
      roughness: 0.58,
      metalness: 0.04,
    });
    const rimMat = new MeshStandardMaterial({
      color: 0xc98a70,
      roughness: 0.52,
      metalness: 0.06,
    });
    const coffeeMat = new MeshStandardMaterial({
      color: 0x5c3624,
      roughness: 0.25,
      metalness: 0.1,
    });

    const bodyGeo = new CylinderGeometry(0.055, 0.048, 0.115, 18);
    const body = new Mesh(bodyGeo, mugMat);
    this.group.add(body);

    const stripeGeo = new CylinderGeometry(0.0565, 0.055, 0.022, 18);
    const stripe = new Mesh(stripeGeo, rimMat);
    stripe.position.y = 0.032;
    this.group.add(stripe);

    const liquidGeo = new CylinderGeometry(0.049, 0.049, 0.008, 16);
    const liquid = new Mesh(liquidGeo, coffeeMat);
    liquid.position.y = 0.052;
    this.group.add(liquid);

    const handleGeo = new TorusGeometry(0.031, 0.008, 8, 16, Math.PI * 1.25);
    const handle = new Mesh(handleGeo, mugMat);
    handle.position.set(0.052, 0.0, 0);
    handle.rotation.z = -Math.PI * 0.62;
    this.group.add(handle);

    // Three gentle animated steam puffs
    const steamGeo = new SphereGeometry(0.016, 10, 8);
    for (let i = 0; i < 3; i++) {
      const mat = new MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: 0.42,
        depthWrite: false,
      });
      const puff = new Mesh(steamGeo, mat);
      puff.position.set((i - 1) * 0.016, 0.08 + i * 0.035, 0);
      this.group.add(puff);
      this._steamPuffs.push({ mesh: puff, mat, phase: i * 2.1 });
    }
  }

  update(dt, anim, hourFloat, modelRoot = null) {
    const mode = anim?.mode || 'idle';
    const lateNight = isLateNightHour(hourFloat);
    const shouldShow =
      lateNight &&
      (mode === 'idle' || mode === 'sit' || mode === 'study') &&
      !anim?.musicActive &&
      !anim?.foodId;

    this.scaleAlpha = damp(this.scaleAlpha, shouldShow ? 1.0 : 0.0, shouldShow ? 5.0 : 9.0, dt);
    if (this.scaleAlpha < 0.02) {
      this.group.visible = false;
      return;
    }
    this.group.visible = true;

    const t = anim?.time || 0;
    const bob = Math.sin(t * 2.1) * 0.018;
    if (modelRoot) {
      modelRoot.getWorldPosition(_rootWorldPos);
    } else {
      _rootWorldPos.set(0, -1.38, 0);
    }
    const side = (anim?.facingYaw || 0) >= 0 ? 1 : -1;
    // Rest cleanly near the ground plane beside the figurine instead of floating mid-air!
    this.group.position.set(
      _rootWorldPos.x + side * 0.44,
      _rootWorldPos.y + 0.062 + bob * 0.15,
      _rootWorldPos.z + 0.18
    );
    this.group.rotation.set(0.0, -side * 0.38, 0);
    const s = this.scaleAlpha;
    this.group.scale.set(s, s, s);

    for (const puff of this._steamPuffs) {
      const cyc = ((t * 0.65 + puff.phase) % 1.0 + 1.0) % 1.0;
      puff.mesh.position.y = 0.075 + cyc * 0.11;
      puff.mesh.position.x = Math.sin(t * 2.4 + puff.phase) * 0.018;
      const ps = 0.65 + cyc * 0.75;
      puff.mesh.scale.set(ps, ps * 1.15, ps);
      puff.mat.opacity = Math.sin(cyc * Math.PI) * 0.46 * this.scaleAlpha;
    }
  }

  dispose() {
    if (this.scene && this.group) {
      this.scene.remove(this.group);
    }
    disposeGroup(this.group);
    this._steamPuffs = [];
  }
}
