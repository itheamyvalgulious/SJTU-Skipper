// Shared, lazily generated figure assets: one skinned body mesh per LOD (hero /
// crowd), one skeleton layout and the shared matte-white material. Every figure
// instance references these; only bone hierarchies and animation state are per
// figure.

import * as THREE from 'three';
import { buildBodyLods, getBodyLods, type BodyBuildOptions, type BodyBuildStats, type BodyLodData } from './internal/buildBody';
import { buildSkeletonLayout, type SkeletonLayout } from './internal/animator';

export type FigureLod = 'hero' | 'crowd';

/** default matte white of the mannequin */
export const FIGURE_COLOR = 0xe8ebee;

export interface LodAsset {
	geometry: THREE.BufferGeometry;
	data: BodyLodData;
	layout: SkeletonLayout;
}

export interface FigureAssets {
	lods: { hero: LodAsset; crowd: LodAsset };
	material: THREE.MeshStandardMaterial;
	stats: BodyBuildStats;
}

let assets: FigureAssets | null = null;

function createLodAsset(data: BodyLodData): LodAsset {
	const geometry = new THREE.BufferGeometry();
	geometry.setAttribute('position', new THREE.BufferAttribute(data.positions, 3));
	geometry.setAttribute('normal', new THREE.BufferAttribute(data.normals, 3));
	geometry.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(data.skinIndex, 4));
	geometry.setAttribute('skinWeight', new THREE.Float32BufferAttribute(data.skinWeight, 4));
	geometry.setIndex(new THREE.BufferAttribute(data.indices, 1));
	geometry.computeBoundingBox();
	geometry.computeBoundingSphere();
	geometry.name = 'figureBody';
	const layout = buildSkeletonLayout(
		data.boneA.map((a, i) => ({
			name: data.boneNames[i],
			parent: data.boneParent[i] < 0 ? null : data.boneNames[data.boneParent[i]],
			a,
			b: data.boneB[i],
		})),
	);
	return { geometry, data, layout };
}

/** Very subtle fresnel rim light so the matte-white silhouette reads softer. */
function applyRimLight(material: THREE.MeshStandardMaterial): void {
	const rimColor = new THREE.Color(0xd7e2f2);
	// tuned down on purpose: it should only lift the grazing angles, never glow
	const rimStrength = 0.16;
	const rimPower = 3.0;
	material.onBeforeCompile = (shader) => {
		shader.uniforms.uRimColor = { value: rimColor };
		shader.uniforms.uRimStrength = { value: rimStrength };
		shader.uniforms.uRimPower = { value: rimPower };
		shader.fragmentShader = shader.fragmentShader
			.replace(
				'#include <common>',
				`#include <common>
				uniform vec3 uRimColor;
				uniform float uRimStrength;
				uniform float uRimPower;`,
			)
			.replace(
				'#include <opaque_fragment>',
				`#include <opaque_fragment>
				{
					float rim = 1.0 - saturate( dot( normalize( normal ), normalize( vViewPosition ) ) );
					gl_FragColor.rgb += uRimColor * pow( rim, uRimPower ) * uRimStrength;
				}`,
			);
	};
	material.customProgramCacheKey = () => 'figure-rim-1';
	material.needsUpdate = true;
}

/** Build (and cache) the shared assets. Takes ~1-3 s on the first call. */
export function prewarmFigures(opts?: BodyBuildOptions): FigureAssets {
	if (!assets) {
		const lods = getBodyLods(opts);
		const material = new THREE.MeshStandardMaterial({
			color: FIGURE_COLOR,
			roughness: 0.82,
			metalness: 0,
		});
		applyRimLight(material);
		assets = {
			lods: { hero: createLodAsset(lods.hero), crowd: createLodAsset(lods.crowd) },
			material,
			stats: lods.stats,
		};
		assets.material.name = 'figureBodyMaterial';
	}
	return assets;
}

export function getFigureAssets(): FigureAssets {
	return prewarmFigures();
}

/** Geometry stats for the debug overlay / verification. */
export function getFigureStats(): {
	heroTris: number;
	crowdTris: number;
	baseTris: number;
	generationMs: number;
	generationTiming: BodyBuildStats;
} {
	const a = getFigureAssets();
	return {
		heroTris: a.stats.heroTris,
		crowdTris: a.stats.crowdTris,
		baseTris: a.stats.baseTris,
		generationMs: a.stats.totalMs,
		generationTiming: a.stats,
	};
}

export function disposeFigureAssets(): void {
	if (!assets) return;
	assets.lods.hero.geometry.dispose();
	assets.lods.crowd.geometry.dispose();
	assets.material.dispose();
	assets = null;
}

/** exposed for headless tests */
export { buildBodyLods };
