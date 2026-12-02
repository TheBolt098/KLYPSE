"use client";
import { Edges } from "@react-three/drei";
import { Canvas, useFrame } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import { MathUtils, type Group } from "three";

const frames = [
  { position: [-0.4, 0.08, -0.65], angle: -0.36, color: "#c9b48d", opacity: 0.29 },
  { position: [-0.03, 0.04, -0.28], angle: -0.30, color: "#e6d7b0", opacity: 0.46 },
  { position: [0.38, 0, 0.05], angle: -0.24, color: "#e5f79d", opacity: 0.78 },
] as const;

function Aperture({ active }: { active: boolean }) {
  const assembly = useRef<Group>(null);
  const pointer = useRef({ x: 0, y: 0 });
  const phase = useRef(0);
  useEffect(() => {
    if (!active) return;
    function onPointer(event: PointerEvent) {
      pointer.current.x = event.clientX / window.innerWidth - 0.5;
      pointer.current.y = event.clientY / window.innerHeight - 0.5;
    }
    window.addEventListener("pointermove", onPointer, { passive: true });
    return () => window.removeEventListener("pointermove", onPointer);
  }, [active]);
  useFrame((_, delta) => {
    const group = assembly.current;
    if (!group) return;
    const elapsed = Math.min(delta, 0.04);
    phase.current += elapsed;
    group.rotation.x = MathUtils.damp(group.rotation.x, pointer.current.y * 0.13, 7, elapsed);
    group.rotation.y = MathUtils.damp(group.rotation.y, pointer.current.x * 0.18, 7, elapsed);
    group.position.y = Math.sin(phase.current * 0.65) * 0.07;
  });
  return (
    <group ref={assembly} rotation={[0.07, 0, -0.05]}>
      {frames.map(({ position, angle, color, opacity }) => (
        <mesh key={color} position={position} rotation={[0, angle, 0]}>
          <boxGeometry args={[1.55, 2.76, 0.04]} />
          <meshPhysicalMaterial color={color} metalness={0.35} roughness={0.24} clearcoat={0.7} transparent opacity={0.07} depthWrite={false} />
          <Edges threshold={18}><lineBasicMaterial color={color} transparent opacity={opacity} /></Edges>
        </mesh>
      ))}
    </group>
  );
}

export default function ApertureScene({ active }: { active: boolean }) {
  return (
    <Canvas camera={{ position: [0, 0, 6.8], fov: 35 }} dpr={1} frameloop={active ? "always" : "never"} gl={{ alpha: true, antialias: true, powerPreference: "low-power" }} fallback={null}>
      <ambientLight intensity={0.7} /><directionalLight position={[3, 4, 5]} intensity={1.3} color="#ffe3bd" /><Aperture active={active} />
    </Canvas>
  );
}
