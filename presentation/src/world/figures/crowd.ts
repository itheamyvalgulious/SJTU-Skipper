// createCrowd: N figures sharing one skinned geometry + material per LOD.
//
// The returned figures are independent instances (own skeleton + animator); the
// caller positions them. `createCrowd` picks the cheap 'crowd' LOD by default and
// spreads seeds so no two figures move in lockstep.

import type * as THREE from 'three';
import { createFigure, type Figure, type FigureOptions } from './figure';

export interface CrowdOptions {
	/** geometry LOD for the whole crowd (default 'crowd') */
	lod?: FigureOptions['lod'];
	/** default animation state */
	state?: FigureOptions['state'];
	/** uniform scale multiplier (e.g. matching the tier layout) */
	scale?: number;
}

export function createCrowd(n: number, seed = 1, opts: CrowdOptions = {}): Figure[] {
	const figures: Figure[] = [];
	const base = seed >>> 0;
	for (let i = 0; i < n; i++) {
		// well-separated seeds (golden-ratio stride) keep phases distinct
		const s = (base + Math.floor(i * 0x9e3779b1)) >>> 0;
		figures.push(
			createFigure({
				seed: s,
				lod: opts.lod ?? 'crowd',
				state: opts.state ?? 'sit',
				scale: opts.scale,
			}),
		);
	}
	return figures;
}

export type { Figure };
