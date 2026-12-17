// Minimal three-free vector / quaternion math used by the pure (headless-testable)
// parts of the figure pipeline: SDF meshing, decimation, pose authoring.

export type Vec3 = [number, number, number];
/** Quaternion as [x, y, z, w]. */
export type Quat = [number, number, number, number];

export const vec3 = {
  add(a: Vec3, b: Vec3): Vec3 {
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  },
  sub(a: Vec3, b: Vec3): Vec3 {
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  },
  scale(a: Vec3, s: number): Vec3 {
    return [a[0] * s, a[1] * s, a[2] * s];
  },
  dot(a: Vec3, b: Vec3): number {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  },
  cross(a: Vec3, b: Vec3): Vec3 {
    return [
      a[1] * b[2] - a[2] * b[1],
      a[2] * b[0] - a[0] * b[2],
      a[0] * b[1] - a[1] * b[0],
    ];
  },
  length(a: Vec3): number {
    return Math.hypot(a[0], a[1], a[2]);
  },
  distance(a: Vec3, b: Vec3): number {
    return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
  },
  normalize(a: Vec3): Vec3 {
    const l = Math.hypot(a[0], a[1], a[2]);
    return l > 1e-12 ? [a[0] / l, a[1] / l, a[2] / l] : [0, 0, 0];
  },
  lerp(a: Vec3, b: Vec3, t: number): Vec3 {
    return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
  },
  /** Squared distance from point p to segment [a, b]. */
  distSqToSegment(p: Vec3, a: Vec3, b: Vec3): number {
    const abx = b[0] - a[0];
    const aby = b[1] - a[1];
    const abz = b[2] - a[2];
    const apx = p[0] - a[0];
    const apy = p[1] - a[1];
    const apz = p[2] - a[2];
    const l2 = abx * abx + aby * aby + abz * abz;
    let t = l2 > 1e-12 ? (apx * abx + apy * aby + apz * abz) / l2 : 0;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const dx = apx - abx * t;
    const dy = apy - aby * t;
    const dz = apz - abz * t;
    return dx * dx + dy * dy + dz * dz;
  },
};

export const quat = {
  identity(): Quat {
    return [0, 0, 0, 1];
  },
  fromAxisAngle(axis: Vec3, angle: number): Quat {
    const [x, y, z] = vec3.normalize(axis);
    const h = angle * 0.5;
    const s = Math.sin(h);
    return [x * s, y * s, z * s, Math.cos(h)];
  },
  /** Rotation taking unit vector a to unit vector b along the shortest arc. */
  fromUnitVectors(a: Vec3, b: Vec3): Quat {
    const d = vec3.dot(a, b);
    if (d > 1 - 1e-9) return quat.identity();
    if (d < -1 + 1e-9) {
      // 180 degrees: any perpendicular axis
      let axis = vec3.cross(a, [1, 0, 0]);
      if (vec3.length(axis) < 1e-6) axis = vec3.cross(a, [0, 1, 0]);
      return quat.fromAxisAngle(vec3.normalize(axis), Math.PI);
    }
    const c = vec3.cross(a, b);
    const q: Quat = [c[0], c[1], c[2], 1 + d];
    return quat.normalize(q);
  },
  /** q = a * b (b applied first, then a). */
  mul(a: Quat, b: Quat): Quat {
    const [ax, ay, az, aw] = a;
    const [bx, by, bz, bw] = b;
    return [
      aw * bx + ax * bw + ay * bz - az * by,
      aw * by - ax * bz + ay * bw + az * bx,
      aw * bz + ax * by - ay * bx + az * bw,
      aw * bw - ax * bx - ay * by - az * bz,
    ];
  },
  conj(a: Quat): Quat {
    return [-a[0], -a[1], -a[2], a[3]];
  },
  normalize(a: Quat): Quat {
    const l = Math.hypot(a[0], a[1], a[2], a[3]);
    return l > 1e-12 ? [a[0] / l, a[1] / l, a[2] / l, a[3] / l] : quat.identity();
  },
  rotate(q: Quat, v: Vec3): Vec3 {
    const [x, y, z, w] = q;
    // t = 2 * (q_vec x v); v' = v + w * t + q_vec x t
    const tx = 2 * (y * v[2] - z * v[1]);
    const ty = 2 * (z * v[0] - x * v[2]);
    const tz = 2 * (x * v[1] - y * v[0]);
    return [
      v[0] + w * tx + (y * tz - z * ty),
      v[1] + w * ty + (z * tx - x * tz),
      v[2] + w * tz + (x * ty - y * tx),
    ];
  },
  slerp(a: Quat, b: Quat, t: number): Quat {
    let [bx, by, bz, bw] = b;
    let cos = a[0] * bx + a[1] * by + a[2] * bz + a[3] * bw;
    if (cos < 0) {
      cos = -cos;
      bx = -bx;
      by = -by;
      bz = -bz;
      bw = -bw;
    }
    if (cos > 1 - 1e-7) {
      return quat.normalize([
        a[0] + (bx - a[0]) * t,
        a[1] + (by - a[1]) * t,
        a[2] + (bz - a[2]) * t,
        a[3] + (bw - a[3]) * t,
      ]);
    }
    const theta = Math.acos(cos);
    const sinTheta = Math.sin(theta);
    const wa = Math.sin((1 - t) * theta) / sinTheta;
    const wb = Math.sin(t * theta) / sinTheta;
    return quat.normalize([
      a[0] * wa + bx * wb,
      a[1] * wa + by * wb,
      a[2] * wa + bz * wb,
      a[3] * wa + bw * wb,
    ]);
  },
};

/** Smoothstep in [0,1]. */
export function smoothstep(t: number): number {
  const c = t < 0 ? 0 : t > 1 ? 1 : t;
  return c * c * (3 - 2 * c);
}

/** Deterministic 32-bit PRNG (mulberry32) so crowds are reproducible per seed. */
export function makeRng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}
