import * as THREE from 'three';
export type Intrinsics={width:number;height:number;fx:number;fy:number;cx:number;cy:number;near?:number;far?:number};
/** Blender-compatible ARKit pixel intrinsics projection (sensor fit horizontal, camera looks down -Z). */
export function projectionFromIntrinsics(k:Intrinsics,near=k.near??0.02,far=k.far??1000){const {width:w,height:h,fx,fy,cx,cy}=k;const m=new THREE.Matrix4();m.set(2*fx/w,0,1-2*cx/w,0,0,2*fy/h,2*cy/h-1,0,0,0,-(far+near)/(far-near),-2*far*near/(far-near),0,0,-1,0);return m;}
/** Capture JSON camera-to-world 4x4 row-major pose with +X right, +Y up, -Z forward. */
export function cameraFromPose(pose:number[],k:Intrinsics){if(pose.length!==16)throw Error('pose must contain 16 row-major values');const c=new THREE.PerspectiveCamera();c.projectionMatrix.copy(projectionFromIntrinsics(k));c.projectionMatrixInverse.copy(c.projectionMatrix).invert();c.matrixAutoUpdate=false;c.matrix.set(pose[0],pose[1],pose[2],pose[3],pose[4],pose[5],pose[6],pose[7],pose[8],pose[9],pose[10],pose[11],pose[12],pose[13],pose[14],pose[15]);c.matrixWorld.copy(c.matrix);c.matrixWorldInverse.copy(c.matrixWorld).invert();return c;}
