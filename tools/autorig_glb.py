"""자동 뼈대 붙이기: 이미지→3D로 만든 뼈대 없는 GLB에 펫용 뼈대와 피부 가중치를 붙인다.

  python tools/autorig_glb.py luna_fox          # 하나
  python tools/autorig_glb.py --all              # images/*/model.glb 전부
  python tools/autorig_glb.py luna_fox --preview # 가중치 미리보기 그림도 저장

입력:  images/<키>/model.glb      (고해상도, 뼈대 없음)
       images/<키>/model_pet.glb  (가벼운 버전, 있으면 같이)
출력:  images/<키>/model_rigged.glb, model_pet_rigged.glb, rig.json
       (--preview 면 rig_preview.png)

뼈대: root ─ hips ─ spine ─ chest ─ neck ─ head ─ ear_L / ear_R
                 └ tail_1 ─ tail_2 ─ tail_3 ─ tail_4      (꼬리를 찾았을 때)
                         chest ─ upperarm_X ─ lowerarm_X  (팔을 찾았을 때)
다리는 서 있는 펫이라 움직이지 않음(root).

방법 (작은 PC에서 몇 초):
 1) 같은 위치 꼭짓점을 합쳐 표면 그래프를 만들고, 바닥판(받침)은 잘라낸다.
 2) 골반에서 표면을 따라 가장 먼 끝점들(머리·귀·손·꼬리 끝)을 찾는다.
 3) 끝점에서 골반까지의 표면 경로로 꼬리·팔을 구분한다.
    - 팔: 경로가 어깨 높이까지 올라갔다 내려옴
    - 꼬리: 경로가 허리 아래에만 있고 끝이 바닥보다 위
 4) 몸통·목·머리는 높이로, 꼬리·팔은 경로를 따라 표면 거리로 가중치를 나눈다.
 5) 결과는 표준 glTF 스킨이라 Blender 등에서도 열린다.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

try:
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.csgraph import connected_components, dijkstra
    from scipy.spatial import cKDTree
except ImportError:  # pragma: no cover
    print("scipy가 필요합니다:  pip install scipy")
    sys.exit(2)

ROOT = Path(__file__).resolve().parents[1]
CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


# ---------------- GLB 읽기/쓰기 ----------------
def read_glb_raw(path: Path):
    """GLB → (json, 바이너리 청크)"""
    b = Path(path).read_bytes()
    jl = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + jl])
    off = 20 + jl
    bl = struct.unpack("<I", b[off:off + 4])[0]
    return j, b[off + 8:off + 8 + bl]


def accessor(j, binb, i):
    """accessor 번호 → numpy 배열 (count, n). byteStride 도 처리"""
    a = j["accessors"][i]
    bv = j["bufferViews"][a["bufferView"]]
    st = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    dt = np.dtype(CT[a["componentType"]])
    n = NC[a["type"]]
    stride = bv.get("byteStride")
    if stride and stride != dt.itemsize * n:
        raw = np.frombuffer(binb, dtype=np.uint8, count=stride * a["count"], offset=st).reshape(a["count"], stride)
        return raw[:, :dt.itemsize * n].copy().view(dt).reshape(a["count"], n)
    return np.frombuffer(binb, dtype=dt, count=a["count"] * n, offset=st).reshape(a["count"], n)


def read_glb(path: Path):
    j, binb = read_glb_raw(path)

    def acc(i):
        return accessor(j, binb, i), j["accessors"][i]

    if len(j.get("meshes", [])) != 1 or len(j["meshes"][0]["primitives"]) != 1:
        raise ValueError("메시 1개·프리미티브 1개짜리 GLB만 지원합니다")
    p = j["meshes"][0]["primitives"][0]
    pos, _ = acc(p["attributes"]["POSITION"])
    col = None
    if "COLOR_0" in p["attributes"]:
        c, ca = acc(p["attributes"]["COLOR_0"])
        c = c.astype(np.float32)
        if ca["componentType"] != 5126:
            c = c / float(np.iinfo(CT[ca["componentType"]]).max)
        if c.shape[1] == 3:
            c = np.hstack([c, np.ones((len(c), 1), np.float32)])
        col = c
    if "indices" in p:
        idx, _ = acc(p["indices"])
        idx = idx.reshape(-1).astype(np.uint32)
    else:
        idx = np.arange(len(pos), dtype=np.uint32)
    node_m = None
    for n in j.get("nodes", []):
        if n.get("mesh") == 0 and "matrix" in n:
            node_m = np.array(n["matrix"], np.float64).reshape(4, 4).T
    pos = pos.astype(np.float64)
    if node_m is not None:
        pos = (np.hstack([pos, np.ones((len(pos), 1))]) @ node_m.T)[:, :3]
    return pos.astype(np.float32), col, idx


def vertex_normals(pos, idx):
    t = idx.reshape(-1, 3)
    fn = np.cross(pos[t[:, 1]] - pos[t[:, 0]], pos[t[:, 2]] - pos[t[:, 0]])
    vn = np.zeros_like(pos)
    for k in range(3):
        np.add.at(vn, t[:, k], fn)
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    ln[ln == 0] = 1
    return (vn / ln).astype(np.float32)


def write_glb(path: Path, pos, col, idx, joints, weights, bones, extras):
    """bones: [(name, parent_index or -1, world_pos)]"""
    buf = bytearray()
    views, accs = [], []

    def add(arr: np.ndarray, ctype, typ, target=None, minmax=False, normalized=False):
        while len(buf) % 4:
            buf.append(0)
        off = len(buf)
        data = np.ascontiguousarray(arr).tobytes()
        buf.extend(data)
        v = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target:
            v["target"] = target
        views.append(v)
        a = {"bufferView": len(views) - 1, "componentType": ctype, "count": int(arr.shape[0]), "type": typ}
        if normalized:
            a["normalized"] = True
        if minmax:
            a["min"] = [float(x) for x in arr.min(axis=0)]
            a["max"] = [float(x) for x in arr.max(axis=0)]
        accs.append(a)
        return len(accs) - 1

    nrm = vertex_normals(pos, idx)
    attrs = {
        "POSITION": add(pos.astype(np.float32), 5126, "VEC3", 34962, minmax=True),
        "NORMAL": add(nrm, 5126, "VEC3", 34962),
        "JOINTS_0": add(joints.astype(np.uint8), 5121, "VEC4", 34962),
        "WEIGHTS_0": add(weights.astype(np.float32), 5126, "VEC4", 34962),
    }
    if col is not None:
        attrs["COLOR_0"] = add((np.clip(col, 0, 1) * 255).round().astype(np.uint8), 5121, "VEC4", 34962, normalized=True)
    big = idx.max() > 65535
    ind = add(idx.astype(np.uint32 if big else np.uint16).reshape(-1, 1), 5125 if big else 5123, "SCALAR", 34963)

    ibm = []
    for _, _, wp in bones:
        m = np.eye(4, dtype=np.float32)
        m[:3, 3] = -np.asarray(wp, np.float32)
        ibm.append(m.T.reshape(-1))  # 열 우선
    ibm_acc = add(np.array(ibm, np.float32), 5126, "MAT4")

    nodes = [{"name": "pet_mesh", "mesh": 0, "skin": 0}]
    for bi, (name, parent, wp) in enumerate(bones):
        local = np.asarray(wp) - (np.asarray(bones[parent][2]) if parent >= 0 else 0)
        nodes.append({"name": name, "translation": [float(x) for x in local]})
    for bi, (name, parent, wp) in enumerate(bones):
        kids = [ci + 1 for ci, b in enumerate(bones) if b[1] == bi]
        if kids:
            nodes[bi + 1]["children"] = kids
    gl = {
        "asset": {"version": "2.0", "generator": "HoloPet autorig_glb.py"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": nodes,
        "meshes": [{"primitives": [{"attributes": attrs, "indices": ind, "mode": 4}]}],
        "skins": [{"joints": list(range(1, len(bones) + 1)), "skeleton": 1,
                   "inverseBindMatrices": ibm_acc, "extras": {"holopet_rig": extras}}],
        "accessors": accs,
        "bufferViews": views,
        "buffers": [{"byteLength": len(buf)}],
    }
    js = json.dumps(gl, separators=(",", ":")).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    while len(buf) % 4:
        buf.append(0)
    out = bytearray(b"glTF")
    out += struct.pack("<II", 2, 12 + 8 + len(js) + 8 + len(buf))
    out += struct.pack("<I", len(js)) + b"JSON" + js
    out += struct.pack("<I", len(buf)) + b"BIN\x00" + bytes(buf)
    path.write_bytes(bytes(out))


# ---------------- 분석 ----------------
def smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def path_to(pred, i):
    p = [int(i)]
    while pred[p[-1]] >= 0:
        p.append(int(pred[p[-1]]))
    return p  # 끝점 → 시작점(골반)


def rig(pos, idx, log=print, facing_opt="-z"):
    # 1) 꼭짓점 합치기 + 표면 그래프
    q = np.round(pos / 1e-5).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    P = pos[first].astype(np.float64)
    n = len(P)
    t = inv[idx].reshape(-1, 3)
    e = np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    e = e[e[:, 0] != e[:, 1]]
    w = np.linalg.norm(P[e[:, 0]] - P[e[:, 1]], axis=1) + 1e-9
    G = coo_matrix((w, (e[:, 0], e[:, 1])), shape=(n, n)).tocsr()
    G = G.maximum(G.T)
    _, lab = connected_components(G, directed=False)
    main = np.argmax(np.bincount(lab))
    y0 = P[:, 1].min()
    H = P[:, 1].max() - y0
    ny = (P[:, 1] - y0) / H
    ground = ny < 0.035
    keep = (~ground) & (lab == main)
    D = diags(keep.astype(float))
    Gc = (D @ G @ D).tocsr()
    Gc.eliminate_zeros()

    def slice_center(lo, hi, band=None):
        m = (ny >= lo) & (ny < hi) & keep
        if band is not None:
            m &= np.abs(P[:, 0] - band) < 0.22 * H
        if m.sum() < 5:
            m = (ny >= lo) & (ny < hi)
        return np.median(P[m], axis=0)

    # 목 높이: 0.74~0.87 사이에서 가장 좁은 곳 (퍼리 캐릭터는 머리가 커서 키의 13~20%)
    best, neck_ny = 9, 0.82
    for s in np.arange(0.74, 0.86, 0.01):
        m = (ny >= s) & (ny < s + 0.03) & keep
        if m.sum() < 20:
            continue
        wdt = np.percentile(P[m, 0], 90) - np.percentile(P[m, 0], 10)
        if wdt < best:
            best, neck_ny = wdt, s + 0.015
    head_c = slice_center(neck_ny + 0.05, 1.01)
    band = head_c[0]

    # 2) 골반 시작점 + 끝점들
    pel = slice_center(0.48, 0.55, band)
    seed = int(np.argmin(np.linalg.norm(P - pel, axis=1) + (~keep) * 99))
    dseed, pred = dijkstra(Gc, indices=seed, return_predecessors=True)
    fin = np.isfinite(dseed)
    tree = cKDTree(P)
    order = np.argsort(-np.where(fin, dseed, -1))
    ext = []
    for i in order[:30000]:
        if not fin[i]:
            break
        if all(np.linalg.norm(P[i] - P[p]) > 0.067 * H for p in ext):
            nb = tree.query_ball_point(P[i], 0.067 * H)
            if dseed[i] >= np.max(np.where(fin[nb], dseed[nb], 0)) - 1e-9:
                ext.append(int(i))
        if len(ext) >= 14:
            break

    tail = None
    arms = {}
    for i in ext:
        p = path_to(pred, i)
        pmax = ny[p].max()
        tip = ny[i]
        if tip < 0.62 and pmax > 0.64:  # 팔: 어깨까지 올라감
            side = "a" if P[i, 0] < band else "b"  # 좌우 이름은 앞뒤 판정 뒤에 붙임
            if side not in arms or dseed[i] > dseed[arms[side][0]]:
                arms[side] = (i, p)
        elif pmax <= 0.62 and tip > 0.07 and dseed[i] > 0.19 * H:
            if tail is None or dseed[i] > dseed[tail[0]]:
                tail = (i, p)

    # 앞뒤 판정. tools/img2glb_intel.py 로 만든 모델은 실제로 모두 -z 쪽을 본다
    # (4종을 렌더링해 확인). 다른 도구로 만든 모델은 --facing 으로 지정하거나 auto 로 추정.
    facing = -1.0  # -1: -z를 봄, +1: +z를 봄
    hip_c = slice_center(0.45, 0.55, band)
    if facing_opt in ("+z", "-z"):
        facing = 1.0 if facing_opt == "+z" else -1.0
    elif tail is not None:  # auto: 꼬리 뿌리가 있는 쪽이 등 (꼬리가 옆으로 말리면 틀릴 수 있음)
        tp = [v for v in tail[1] if 0.08 * H < dseed[v] < 0.30 * H] or tail[1]
        facing = -1.0 if np.mean(P[tp, 2]) > hip_c[2] else 1.0
    else:
        hm = keep & (ny > neck_ny + 0.03) & (ny < neck_ny + 0.10)
        if hm.any():
            zz = P[hm, 2] - head_c[2]
            facing = 1.0 if abs(zz.max()) > abs(zz.min()) else -1.0

    def side_of(x):  # 캐릭터 기준 왼쪽/오른쪽
        return "L" if (x - band) * facing > 0 else "R"

    arms = {side_of(P[v[0], 0]): v for v in arms.values()}

    # 귀: 머리 위쪽에서 높이 국소 최대점
    ears = []
    top = ny.max()
    cand = np.where((ny > max(0.9, top - 0.06)) & keep)[0]
    cand = cand[np.argsort(-P[cand, 1])]
    for i in cand:
        if all(np.linalg.norm(P[i, [0, 2]] - P[j, [0, 2]]) > 0.045 * H for j in ears):
            nb = tree.query_ball_point(P[i], 0.04 * H)
            if P[i, 1] >= P[nb, 1].max() - 1e-9:
                ears.append(int(i))
        if len(ears) >= 4:
            break
    ears = [i for i in ears if ny[i] > top - 0.05]
    if len(ears) >= 2:
        # 가장 멀리 떨어진 두 점
        bestp, bd = None, 0
        for a in range(len(ears)):
            for b in range(a + 1, len(ears)):
                dd = abs(P[ears[a], 0] - P[ears[b], 0])
                if dd > bd:
                    bd, bestp = dd, (ears[a], ears[b])
        ears = list(bestp) if bd > 0.05 * H else []
    elif len(ears) == 1 and abs(P[ears[0], 0] - band) < 0.03 * H:
        ears = []  # 정수리 한 점뿐이면 귀가 아님
    ears = sorted(ears, key=lambda i: P[i, 0] * facing)

    # 3) 뼈대 위치
    bones = []

    def add_bone(name, parent, wp):
        bones.append((name, parent, [float(x) for x in wp]))
        return len(bones) - 1

    rc = slice_center(0.0, 0.08, band)
    b_root = add_bone("root", -1, [rc[0], y0, rc[2]])
    lv = {"hips": 0.50, "spine": 0.60, "chest": 0.70, "neck": neck_ny, "head": neck_ny + 0.035}
    prev = b_root
    chain = {}
    for name in ("hips", "spine", "chest", "neck", "head"):
        c = slice_center(lv[name] - 0.02, lv[name] + 0.02, band)
        c[1] = y0 + lv[name] * H
        chain[name] = prev = add_bone(name, prev, c)

    ear_bones = []
    for k, i in enumerate(ears):
        side = side_of(P[i, 0])
        base_y = P[i, 1] - 0.055 * H  # 귀 밑동 (머리 정수리를 덜 끌고 가도록 짧게)
        bp = [P[i, 0] * 0.7 + head_c[0] * 0.3, base_y, P[i, 2] * 0.7 + head_c[2] * 0.3]
        ear_bones.append((add_bone(f"ear_{side}", chain["head"], bp), i, base_y))

    tail_bones, tail_src, tail_s = [], [], []
    if tail is not None:
        i, p = tail
        # 골반에서 표면 거리 0.10H 이상 떨어진 부분만 꼬리
        p = [v for v in p if dseed[v] > 0.10 * H]
        seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P[p[::-1]], axis=0), axis=1))]
        L = seg[-1] if seg[-1] > 0 else 1
        rev = p[::-1]  # 뿌리 → 끝
        parent = chain["hips"]
        for bi in range(4):
            target = L * bi / 4
            j = int(np.searchsorted(seg, target).clip(0, len(rev) - 1))
            parent = add_bone(f"tail_{bi + 1}", parent, P[rev[j]])
            tail_bones.append(parent)
        tail_src = rev
        tail_s = seg / L

    arm_info = {}
    for side, (i, p) in sorted(arms.items()):
        k = int(np.argmax(ny[p]))
        ap = p[:k + 1][::-1]  # 어깨 → 손
        seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P[ap], axis=0), axis=1))]
        L = seg[-1] if seg[-1] > 0 else 1
        sh = P[ap[0]].copy()
        sh[0] = sh[0] * 0.75 + band * 0.25  # 어깨 관절은 몸 안쪽으로 조금
        ub = add_bone(f"upperarm_{side}", chain["chest"], sh)
        el = P[ap[int(np.searchsorted(seg, L * 0.5).clip(0, len(ap) - 1))]]
        lb = add_bone(f"lowerarm_{side}", ub, el)
        arm_info[side] = (ub, lb, ap, seg / L)

    # 4) 가중치
    nb_ = len(bones)
    W = np.zeros((n, nb_))
    # 몸통: 높이 사슬
    levels = [(0.40, b_root), (0.50, chain["hips"]), (0.60, chain["spine"]), (0.70, chain["chest"]),
              (neck_ny, chain["neck"]), (neck_ny + 0.05, chain["head"])]
    yb = ny.copy()
    body = np.zeros((n, nb_))
    body[yb <= levels[0][0], levels[0][1]] = 1
    body[yb >= levels[-1][0], levels[-1][1]] = 1
    for (a, ba), (b, bb) in zip(levels[:-1], levels[1:]):
        m = (yb > a) & (yb < b)
        s = smooth(a, b, yb[m])
        body[m, ba] += 1 - s
        body[m, bb] += s
    W[:] = body

    # 팔·꼬리: 표면 거리 보로노이 (팔·꼬리 경로 vs 나머지 모든 경로)
    srcs, kinds = [], []
    for v, s in zip(tail_src, tail_s):
        srcs.append(v); kinds.append(("tail", s))
    for side, (_, _, ap, s_) in arm_info.items():
        for v, s in zip(ap, s_):
            srcs.append(v); kinds.append((f"arm_{side}", s))
    limb_n = len(srcs)
    if limb_n:
        # 몸 쪽 기준점: 다른 끝점 경로 전부 + 다리(양발에서 골반까지) + 몸통 중심선 근처 표면
        others = set()
        used = {tail[0]} if tail else set()
        used |= {a[0] for a in arms.values()}
        for i in ext:
            if i not in used:
                others.update(path_to(pred, i))
        for side_sign in (-1, 1):
            m = keep & (ny < 0.10) & (side_sign * (P[:, 0] - band) > 0.01 * H)
            if m.any():
                f = np.where(m)[0][np.argmin(ny[m])]
                others.update(path_to(pred, f))
        if tail:
            others.update(v for v in tail[1] if dseed[v] <= 0.10 * H)
        for side, (i, p) in arms.items():
            k = int(np.argmax(ny[p]))
            others.update(p[k:])
        for v in others:
            srcs.append(v); kinds.append(("body", 0))
        dist, _, src = dijkstra(Gc, indices=np.array(srcs), min_only=True, return_predecessors=True)
        pos_of = {v: k for k, v in enumerate(srcs)}
        for vi in np.where(np.isfinite(dist))[0]:
            k = pos_of.get(int(src[vi]))
            if k is None or k >= limb_n or dist[vi] > 0.11 * H:
                continue
            kind, s = kinds[k]
            if kind == "tail":
                f = s * 4
                b0 = int(min(3, np.floor(f)))
                fr = f - b0
                wv = np.zeros(nb_)
                wv[tail_bones[b0]] = 1 - fr if b0 < 3 else 1
                if b0 < 3:
                    wv[tail_bones[b0 + 1]] = fr
                root_blend = smooth(0.0, 0.10, s)
            else:
                ub, lb, _, _ = arm_info[kind[-1]]
                wv = np.zeros(nb_)
                e2 = smooth(0.40, 0.60, s)
                wv[ub], wv[lb] = 1 - e2, e2
                root_blend = smooth(0.05, 0.22, s)
            W[vi] = W[vi] * (1 - root_blend) + wv * root_blend

    # 귀
    for b, i, base_y in ear_bones:
        d_tip = dijkstra(Gc, indices=int(i), limit=0.09 * H)
        m = np.isfinite(d_tip) & (P[:, 1] > base_y)
        e = smooth(base_y, base_y + 0.03 * H, P[m, 1])
        W[m] = W[m] * (1 - e[:, None])
        W[m, b] += e

    W[~keep & ground] = 0
    W[ground, b_root] = 1
    W[W.sum(1) == 0, b_root] = 1
    W /= W.sum(1, keepdims=True)

    info = {
        "version": 1, "height": float(H), "neck_ny": round(float(neck_ny), 3), "facing": "+z" if facing > 0 else "-z",
        "bones": [b[0] for b in bones],
        "tail": bool(tail_bones), "ears": len(ear_bones), "arms": sorted(arm_info.keys()),
    }
    log(f"  앞쪽 {info['facing']} · 뼈 {len(bones)}개 · 꼬리 {'있음' if tail_bones else '없음'} · 귀 {len(ear_bones)} · 팔 {','.join(info['arms']) or '없음'} · 목 높이 {neck_ny:.2f}")
    return P, W, bones, info, inv


def top4(W):
    o = np.argsort(-W, axis=1)[:, :4]
    w = np.take_along_axis(W, o, axis=1)
    w[w < 1e-3] = 0
    s = w.sum(1, keepdims=True)
    s[s == 0] = 1
    w = w / s
    o[w == 0] = 0
    return o.astype(np.uint8), w.astype(np.float32)


def preview(path: Path, P, W, bones, title=""):
    from PIL import Image, ImageDraw
    pal = np.array([[90, 90, 90], [230, 80, 80], [230, 160, 60], [220, 220, 70], [80, 200, 90], [80, 180, 230],
                    [150, 110, 240], [240, 110, 200], [120, 240, 220], [255, 255, 255], [200, 120, 60],
                    [120, 200, 60], [60, 120, 200], [200, 60, 120], [160, 160, 255], [255, 160, 160]], float)
    c = (W[:, :, None] * pal[np.arange(W.shape[1]) % len(pal)][None]).sum(1)
    S = 420
    img = Image.new("RGB", (S * 2, S), (28, 28, 28))
    dr = ImageDraw.Draw(img)
    y0, H = P[:, 1].min(), P[:, 1].max() - P[:, 1].min()
    for view, (ax, fl) in enumerate([(0, -1), (2, -1)]):
        u = ((P[:, ax] * fl) / H * 0.9 + 0.5) * S + view * S
        v = (1 - (P[:, 1] - y0) / H * 0.92 - 0.04) * S
        o = np.argsort(P[:, 2 if view == 0 else 0] * (-1 if view == 0 else 1))
        for k in o[::2]:
            dr.point((u[k], v[k]), tuple(int(x) for x in c[k]))
        for bi, (name, par, wp) in enumerate(bones):
            x = (wp[ax] * fl / H * 0.9 + 0.5) * S + view * S
            yv = (1 - (wp[1] - y0) / H * 0.92 - 0.04) * S
            if par >= 0:
                pw = bones[par][2]
                px = (pw[ax] * fl / H * 0.9 + 0.5) * S + view * S
                py = (1 - (pw[1] - y0) / H * 0.92 - 0.04) * S
                dr.line((px, py, x, yv), fill=(255, 255, 255), width=1)
            dr.ellipse((x - 3, yv - 3, x + 3, yv + 3), outline=(255, 255, 255))
    dr.text((6, 6), title, fill=(255, 255, 255))
    img.save(path)


def process(key: str, want_preview: bool, facing: str = "-z") -> bool:
    d = ROOT / "images" / key
    src = d / "model.glb"
    if not src.is_file():
        src = d / "model_pet.glb"
    if not src.is_file():
        print(f"■ {key}: model.glb 없음 → 건너뜀")
        return False
    print(f"■ {key}")
    pos, col, idx = read_glb(src)
    P, W, bones, info, inv = rig(pos, idx, facing_opt=facing)
    j, w = top4(W[inv])
    write_glb(d / "model_rigged.glb", pos, col, idx, j, w, bones, info)
    pet = d / "model_pet.glb"
    if pet.is_file() and pet != src:
        ppos, pcol, pidx = read_glb(pet)
        dd, nn = cKDTree(P).query(ppos.astype(np.float64), k=4)
        iw = 1.0 / np.maximum(dd, 1e-6)
        Wp = (W[nn] * iw[:, :, None]).sum(1) / iw.sum(1, keepdims=True)
        pj, pw = top4(Wp)
        write_glb(d / "model_pet_rigged.glb", ppos, pcol, pidx, pj, pw, bones, info)
    (d / "rig.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if want_preview:
        preview(d / "rig_preview.png", P, W, bones, key)
    print(f"  → {', '.join(p.name for p in (d / 'model_rigged.glb', d / 'model_pet_rigged.glb') if p.exists())}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="뼈대 없는 GLB에 펫 뼈대 붙이기")
    ap.add_argument("keys", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--preview", action="store_true", help="rig_preview.png 저장")
    ap.add_argument("--facing", choices=["-z", "+z", "auto"], default="-z",
                    help="모델 얼굴 방향. img2glb_intel.py 결과는 -z (기본값)")
    a = ap.parse_args()
    keys = a.keys or ([p.name for p in sorted((ROOT / "images").iterdir()) if (p / "model.glb").is_file()] if a.all else [])
    if not keys:
        ap.print_help()
        return 2
    ok = all([process(k, a.preview, a.facing) for k in keys])
    print("RIG OK" if ok else "RIG FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
