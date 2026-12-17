import * as THREE from 'three';
import { mulberry32 } from './layout';
import type { LaptopMaterials } from './materials';

/** 空中漂浮的极细尘埃(体积感); 位置在 shader 里缓慢漂移 */
export function buildDust(mats: LaptopMaterials, count = 170): THREE.Points {
	const rng = mulberry32(0xd057);
	const positions = new Float32Array(count * 3);
	const seeds = new Float32Array(count);
	for (let i = 0; i < count; i++) {
		positions[i * 3] = -30 + rng() * 60;
		positions[i * 3 + 1] = 0.15 + Math.pow(rng(), 1.4) * 8.6;
		positions[i * 3 + 2] = -18 + rng() * 36;
		seeds[i] = rng();
	}
	const geo = new THREE.BufferGeometry();
	geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
	geo.setAttribute('aSeed', new THREE.BufferAttribute(seeds, 1));
	geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 4, 0), 45);
	const points = new THREE.Points(geo, mats.dust);
	points.name = 'dust';
	points.frustumCulled = false;
	return points;
}
