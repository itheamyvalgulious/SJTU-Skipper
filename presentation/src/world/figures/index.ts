// world/figures — procedurally generated, smoothly skinned mannequin figures with a
// procedural animation state machine (see README.md in this folder for the full API,
// coordinate conventions and performance notes).
//
// Quick start:
//   const fig = createFigure({ state: 'sitType' });
//   scene.add(fig.object3D);
//   fig.setState('sitListen');
//   fig.update(dt, t, { audioLevel: mic.level });
//
// All figures share one generated geometry per LOD + one material; call
// prewarmFigures() during a loading step to pay the ~1-2 s mesh generation up front.

export {
	prewarmFigures,
	getFigureAssets,
	getFigureStats,
	disposeFigureAssets,
	FIGURE_COLOR,
	type FigureAssets,
	type FigureLod,
	type LodAsset,
} from './assets';
export { createFigure, type Figure, type FigureOptions, type FigureState, type FigureUpdateParams } from './figure';
export { createCrowd, type CrowdOptions } from './crowd';
export { createClassroomFigureFactory } from './factory';
export { BONE_NAMES, type BoneName } from './internal/proportions';
