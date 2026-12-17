import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';

/**
 * 生成中性冷调环境贴图, 赋给 scene.environment, 让金属/家具表面有正确反射。
 * 一次性开销(PMREM), 之后每帧只是采样。
 * @param renderer 场景唯一 renderer
 * @param intensity IBL 强度(建议 0.2~0.45, 太强会冲淡冷峻的直射光)
 */
export function createClassroomEnvironment(renderer: THREE.WebGLRenderer, intensity = 0.32): THREE.Texture {
	const pmrem = new THREE.PMREMGenerator(renderer);
	const envScene = new RoomEnvironment();
	const target = pmrem.fromScene(envScene, 0.02);
	envScene.dispose();
	pmrem.dispose();
	const texture = target.texture;
	texture.userData.classroomEnvIntensity = intensity;
	return texture;
}
