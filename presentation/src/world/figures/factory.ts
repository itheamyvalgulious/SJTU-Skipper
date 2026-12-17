// Factory helpers for integrating the figures into other modules.
//
// `classroom.populate(factory)` calls `createFigure({ state, seed })` once per seat,
// i.e. in bulk — so this factory defaults to the cheap 'crowd' LOD and lets the caller
// upgrade individual figures afterwards (`figure.setLod('hero')`), which is the right
// assignment for a lecture hall: only the hero seat / the teacher ever sit close to
// the camera.

import { createFigure, type FigureOptions, type Figure } from './figure';
import type { FigureLod } from './assets';

export interface ClassroomFactoryOptions extends FigureOptions {
	/** LOD handed to every created figure (default 'crowd') */
	lod?: FigureLod;
}

export function createClassroomFigureFactory(
	defaults: ClassroomFactoryOptions = {},
): (opts?: FigureOptions) => Figure {
	const merged = { lod: 'crowd' as FigureLod, ...defaults };
	return (opts?: FigureOptions) => createFigure({ ...merged, ...opts });
}
