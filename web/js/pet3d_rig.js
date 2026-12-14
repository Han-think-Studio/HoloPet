// HoloPet 3D 뼈대 애니메이션 (CPU 스키닝, WebGL 없이 캔버스 2D로 그림)
// - tools/autorig_glb.py 가 만든 model_pet_rigged.glb 의 뼈대·가중치를 읽어
//   몸 상태(꼬리·귀·호흡) + 감정 + 행동 지문 + 마우스 시선으로 뼈를 움직인다.
// - 브라우저와 node(점검용) 양쪽에서 돌아가도록 순수 함수로만 작성.
(function (root) {
  "use strict";

  // 회전 순서: z → x → y (기존 소프트웨어 렌더러와 같은 규칙)
  function rotMat(rx, ry, rz) {
    const cx = Math.cos(rx), sx = Math.sin(rx), cy = Math.cos(ry), sy = Math.sin(ry), cz = Math.cos(rz), sz = Math.sin(rz);
    // R = Ry * Rx * Rz
    const a00 = cz, a01 = -sz, a02 = 0;
    const a10 = cx * sz, a11 = cx * cz, a12 = -sx;
    const a20 = sx * sz, a21 = sx * cz, a22 = cx;
    return [
      cy * a00 + sy * a20, cy * a01 + sy * a21, cy * a02 + sy * a22,
      a10, a11, a12,
      -sy * a00 + cy * a20, -sy * a01 + cy * a21, -sy * a02 + cy * a22,
    ];
  }

  // 3x4 행렬 [r00 r01 r02 tx | r10 r11 r12 ty | r20 r21 r22 tz]
  function mul34(A, B) {
    const o = new Float64Array(12);
    for (let r = 0; r < 3; r++) {
      const a0 = A[r * 4], a1 = A[r * 4 + 1], a2 = A[r * 4 + 2], at = A[r * 4 + 3];
      o[r * 4] = a0 * B[0] + a1 * B[4] + a2 * B[8];
      o[r * 4 + 1] = a0 * B[1] + a1 * B[5] + a2 * B[9];
      o[r * 4 + 2] = a0 * B[2] + a1 * B[6] + a2 * B[10];
      o[r * 4 + 3] = a0 * B[3] + a1 * B[7] + a2 * B[11] + at;
    }
    return o;
  }

  // 피벗 p 기준 회전(+균일 아닌 크기) 행렬: T(p) * R * S * T(-p)
  function pivotMat(p, e, s) {
    const R = rotMat(e[0], e[1], e[2]);
    const sx = s ? s[0] : 1, sy = s ? s[1] : 1, sz = s ? s[2] : 1;
    const m = new Float64Array(12);
    for (let r = 0; r < 3; r++) {
      m[r * 4] = R[r * 3] * sx; m[r * 4 + 1] = R[r * 3 + 1] * sy; m[r * 4 + 2] = R[r * 3 + 2] * sz;
      m[r * 4 + 3] = p[r] - (m[r * 4] * p[0] + m[r * 4 + 1] * p[1] + m[r * 4 + 2] * p[2]);
    }
    return m;
  }

  /**
   * 모델 준비. src: { positions(Float32Array n*3), joints(n*4), weights(n*4),
   *   bones:[{name, parent, pos:[x,y,z]}], facing:"+z"|"-z" }
   * 화면 기준(캐릭터가 +z, 카메라 쪽을 봄)으로 돌려 둔다.
   */
  function prepare(src) {
    const flip = src.facing === "-z";
    const n = src.positions.length / 3;
    const rest = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const x = src.positions[i * 3], y = src.positions[i * 3 + 1], z = src.positions[i * 3 + 2];
      rest[i * 3] = flip ? -x : x; rest[i * 3 + 1] = y; rest[i * 3 + 2] = flip ? -z : z;
    }
    const bones = src.bones.map(b => ({ name: b.name, parent: b.parent,
      pos: [flip ? -b.pos[0] : b.pos[0], b.pos[1], flip ? -b.pos[2] : b.pos[2]] }));
    const byName = {};
    bones.forEach((b, i) => { byName[b.name] = i; });
    // 부모가 먼저 오도록 순서 확인 (glTF 순서가 달라도 안전하게)
    const order = [];
    const seen = new Uint8Array(bones.length);
    const visit = i => { if (seen[i]) return; if (bones[i].parent >= 0) visit(bones[i].parent); seen[i] = 1; order.push(i); };
    bones.forEach((_, i) => visit(i));
    let minY = Infinity, maxY = -Infinity;
    for (let i = 0; i < n; i++) { const y = rest[i * 3 + 1]; if (y < minY) minY = y; if (y > maxY) maxY = y; }
    const head = byName.head != null ? bones[byName.head].pos : [0, minY + (maxY - minY) * 0.85, 0];
    return {
      n, rest, joints: src.joints, weights: src.weights, bones, byName, order,
      minY, h: Math.max(0.1, maxY - minY), headX: head[0],
      out: new Float32Array(n * 3), mats: bones.map(() => null),
      tailBones: bones.map((b, i) => (/^tail_\d+$/.test(b.name) ? i : -1)).filter(i => i >= 0),
    };
  }

  /**
   * 애니메이션 값 → 뼈별 회전.
   * a: { t, spine:[x,y,z], head:[x,y,z], body:{tail_wag_speed, ear_perk, breathing_rate_bpm},
   *      speaking, action:{kind, dt} }
   */
  function poseFor(m, a) {
    const P = {};
    const set = (name, e, s) => { if (m.byName[name] != null) P[name] = { e, s }; };
    const t = a.t || 0;
    const body = a.body || {};
    const sp = a.spine || [0, 0, 0], hd = a.head || [0, 0, 0];
    const wag = Math.max(0, Math.min(1, body.tail_wag_speed == null ? 0.2 : body.tail_wag_speed));
    const perk = Math.max(0, Math.min(1, body.ear_perk == null ? 0.5 : body.ear_perk));
    const bpm = Math.max(8, Math.min(30, body.breathing_rate_bpm || 14));
    const breath = Math.sin(t * 6.2832 * bpm / 60);

    set("hips", [sp[0] * 0.3, sp[1] * 0.3, sp[2] * 0.3]);
    set("spine", [sp[0] * 0.35 + breath * 0.008, sp[1] * 0.35, sp[2] * 0.35]);
    const bs = 1 + breath * 0.012;
    set("chest", [sp[0] * 0.35 - breath * 0.012, sp[1] * 0.35, sp[2] * 0.35], [bs, 1 + breath * 0.004, bs]);
    set("neck", [hd[0] * 0.35, hd[1] * 0.35, hd[2] * 0.35]);
    set("head", [hd[0] * 0.65, hd[1] * 0.65, hd[2] * 0.65]);

    // 귀: 세움(perk 1) ~ 처짐(0). 바깥쪽으로 눕히고, 가끔 쫑긋
    const twitch = Math.pow(Math.max(0, Math.sin(t * 0.9) * Math.sin(t * 2.3 + 1)), 6) * 0.25;
    for (const nm of ["ear_L", "ear_R"]) {
      const bi = m.byName[nm];
      if (bi == null) continue;
      const out = Math.sign(m.bones[bi].pos[0] - m.headX) || (nm === "ear_L" ? 1 : -1);
      const droop = (1 - perk) * 0.45;
      const tw = (nm === "ear_L" ? twitch : Math.pow(Math.max(0, Math.sin(t * 1.1 + 2) * Math.sin(t * 2.9)), 6) * 0.25);
      set(nm, [-(1 - perk) * 0.18 + tw * 0.2, 0, -out * (droop + tw * 0.6)]);
    }

    // 꼬리: 흔들림 속도에 따라 진폭·빈도, 뿌리에서 끝으로 갈수록 늦게 따라옴
    const nT = m.tailBones.length;
    if (nT) {
      const freq = 0.5 + wag * 2.6;              // 초당 흔들기 횟수
      const amp = 0.06 + wag * 0.32;             // 마디당 최대 각도
      for (let k = 0; k < nT; k++) {
        const ph = t * 6.2832 * freq - k * 0.7;
        const grow = 0.6 + 0.4 * (k / Math.max(1, nT - 1));
        set(m.bones[m.tailBones[k]].name, [Math.sin(ph * 0.5) * 0.03, Math.sin(ph) * amp * grow, Math.sin(ph + 0.8) * amp * 0.35 * grow]);
      }
    }

    // 팔: 숨쉬기에 맞춰 살짝, 행동 지문에 따라 조금 더
    let armOut = 0.03 + breath * 0.015, armFwd = 0;
    const act = a.action || {};
    if (act.kind === "hop" || act.kind === "wiggle") armOut += Math.abs(Math.sin((act.dt || 0) * 7.5)) * 0.18;
    else if (act.kind === "lean_in") armFwd += 0.25;
    else if (act.kind === "bow") armFwd += 0.2;
    if (a.speaking) armOut += Math.sin(t * 5.3) * 0.03;
    for (const side of ["L", "R"]) {
      const bi = m.byName["upperarm_" + side];
      if (bi == null) continue;
      const out = Math.sign(m.bones[bi].pos[0] - m.headX) || (side === "L" ? 1 : -1);
      set("upperarm_" + side, [armFwd, 0, -out * armOut]);
      set("lowerarm_" + side, [armFwd * 0.6, 0, 0]);
    }
    return P;
  }

  // 뼈 행렬 계산 + 꼭짓점 스키닝. 결과는 m.out (x,y,z 반복)
  function skin(m, pose) {
    const mats = m.mats;
    for (const bi of m.order) {
      const b = m.bones[bi];
      const p = pose[b.name];
      const local = p ? pivotMat(b.pos, p.e, p.s) : null;
      const par = b.parent >= 0 ? mats[b.parent] : null;
      mats[bi] = par ? (local ? mul34(par, local) : par) : (local || IDENT);
    }
    const r = m.rest, j = m.joints, w = m.weights, o = m.out;
    for (let i = 0; i < m.n; i++) {
      const x = r[i * 3], y = r[i * 3 + 1], z = r[i * 3 + 2];
      let ox = 0, oy = 0, oz = 0;
      for (let k = 0; k < 4; k++) {
        const wk = w[i * 4 + k];
        if (wk <= 0) continue;
        const M = mats[j[i * 4 + k]];
        ox += wk * (M[0] * x + M[1] * y + M[2] * z + M[3]);
        oy += wk * (M[4] * x + M[5] * y + M[6] * z + M[7]);
        oz += wk * (M[8] * x + M[9] * y + M[10] * z + M[11]);
      }
      o[i * 3] = ox; o[i * 3 + 1] = oy; o[i * 3 + 2] = oz;
    }
    return o;
  }
  const IDENT = new Float64Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]);

  /** three.js GLTF 결과(gltf)에서 뼈대 정보 뽑기. 뼈대가 없으면 null */
  function fromGltf(gltf) {
    let sm = null;
    gltf.scene.traverse(o => { if (!sm && o.isSkinnedMesh) sm = o; });
    if (!sm) return null;
    gltf.scene.updateMatrixWorld(true);
    const g = sm.geometry;
    const pos = g.attributes.position, si = g.attributes.skinIndex, sw = g.attributes.skinWeight;
    if (!pos || !si || !sw) return null;
    const n = pos.count;
    const positions = new Float32Array(n * 3), joints = new Uint16Array(n * 4), weights = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) {
      positions[i * 3] = pos.getX(i); positions[i * 3 + 1] = pos.getY(i); positions[i * 3 + 2] = pos.getZ(i);
      joints[i * 4] = si.getX(i); joints[i * 4 + 1] = si.getY(i); joints[i * 4 + 2] = si.getZ(i); joints[i * 4 + 3] = si.getW(i);
      weights[i * 4] = sw.getX(i); weights[i * 4 + 1] = sw.getY(i); weights[i * 4 + 2] = sw.getZ(i); weights[i * 4 + 3] = sw.getW(i);
    }
    const bonesArr = sm.skeleton.bones;
    const bones = bonesArr.map(b => {
      const wp = b.getWorldPosition(new b.position.constructor());
      return { name: b.name, parent: bonesArr.indexOf(b.parent), pos: [wp.x, wp.y, wp.z] };
    });
    let facing = "-z";
    try { facing = gltf.parser.json.skins[0].extras.holopet_rig.facing || "-z"; } catch (e) { /* 기본값 */ }
    const col = g.attributes.color;
    const colors = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      colors[i * 3] = col ? col.getX(i) : 0.85; colors[i * 3 + 1] = col ? col.getY(i) : 0.85; colors[i * 3 + 2] = col ? col.getZ(i) : 0.88;
    }
    const idx = g.index;
    const tris = idx ? Uint32Array.from(idx.array) : Uint32Array.from({ length: n }, (_, i) => i);
    return { positions, joints, weights, bones, facing, colors, tris };
  }

  const api = { rotMat, pivotMat, mul34, prepare, poseFor, skin, fromGltf };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HoloRig = api;
})(typeof window !== "undefined" ? window : globalThis);
