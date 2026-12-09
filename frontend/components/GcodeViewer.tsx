"use client";

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { useEffect, useRef, useState } from "react";

const MAX_SEGMENTS = 150_000;

type Position = { x: number; y: number; z: number };
type Segment = { start: Position; end: Position; extruding: boolean };
type Toolpath = { positions: Float32Array; colors: Float32Array; moves: number; truncated: boolean };

function parseToolpath(gcode: string): Toolpath {
  const segments: Segment[] = [];
  const position: Position = { x: 0, y: 0, z: 0 };
  let extrusion = 0;
  let absolutePosition = true;
  let absoluteExtrusion = true;
  let unitScale = 1;
  let hasExtrusionAxis = false;
  let truncated = false;

  for (const rawLine of gcode.split(/\r?\n/)) {
    const line = rawLine.split(";", 1)[0].trim();
    const command = line.match(/[GMT]\d+/i)?.[0].toUpperCase();
    if (!command) continue;

    if (command === "G20") {
      unitScale = 25.4;
      continue;
    }
    if (command === "G21") {
      unitScale = 1;
      continue;
    }
    if (command === "G90") {
      absolutePosition = true;
      continue;
    }
    if (command === "G91") {
      absolutePosition = false;
      continue;
    }
    if (command === "M82") {
      absoluteExtrusion = true;
      continue;
    }
    if (command === "M83") {
      absoluteExtrusion = false;
      continue;
    }

    const values = new Map<string, number>();
    for (const match of line.matchAll(/([XYZEF])\s*([+-]?(?:\d+\.?\d*|\.\d+))/gi)) {
      values.set(match[1].toUpperCase(), Number(match[2]));
    }

    if (command === "G92") {
      for (const axis of ["X", "Y", "Z"] as const) {
        const value = values.get(axis);
        if (value !== undefined) position[axis.toLowerCase() as "x" | "y" | "z"] = value * unitScale;
      }
      if (values.has("E")) extrusion = (values.get("E") ?? 0) * unitScale;
      continue;
    }
    if (command !== "G0" && command !== "G00" && command !== "G1" && command !== "G01") continue;

    const start = { ...position };
    for (const axis of ["X", "Y", "Z"] as const) {
      const value = values.get(axis);
      if (value === undefined) continue;
      const key = axis.toLowerCase() as "x" | "y" | "z";
      position[key] = absolutePosition ? value * unitScale : position[key] + value * unitScale;
    }

    let extruding = false;
    const e = values.get("E");
    if (e !== undefined) {
      hasExtrusionAxis = true;
      const next = absoluteExtrusion ? e * unitScale : extrusion + e * unitScale;
      extruding = next > extrusion + 0.0001;
      extrusion = next;
    }

    const moved = start.x !== position.x || start.y !== position.y || start.z !== position.z;
    if (!moved) continue;
    segments.push({ start, end: { ...position }, extruding });
    if (segments.length >= MAX_SEGMENTS) {
      truncated = true;
      break;
    }
  }

  const visible = hasExtrusionAxis ? segments.filter((segment) => segment.extruding) : segments;
  if (!visible.length) throw new Error("Não encontrei movimentos de impressão neste arquivo G-code.");

  let minZ = Number.POSITIVE_INFINITY;
  let maxZ = Number.NEGATIVE_INFINITY;
  for (const segment of visible) {
    minZ = Math.min(minZ, segment.start.z, segment.end.z);
    maxZ = Math.max(maxZ, segment.start.z, segment.end.z);
  }
  const height = maxZ - minZ || 1;
  const positions: number[] = [];
  const colors: number[] = [];

  for (const segment of visible) {
    const t = (segment.start.z + segment.end.z) / 2;
    const color = new THREE.Color().setHSL(0.62 - ((t - minZ) / height) * 0.58, 0.9, 0.55);
    for (const point of [segment.start, segment.end]) {
      positions.push(point.x, point.z, point.y);
      colors.push(color.r, color.g, color.b);
    }
  }

  return { positions: new Float32Array(positions), colors: new Float32Array(colors), moves: visible.length, truncated };
}

export function GcodeViewer({ file, fileName }: { file: Blob; fileName: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState("");

  useEffect(() => {
    let cancelled = false;
    let frame = 0;
    let renderer: THREE.WebGLRenderer | null = null;
    let controls: OrbitControls | null = null;
    let geometry: THREE.BufferGeometry | null = null;
    let material: THREE.LineBasicMaterial | null = null;
    let grid: THREE.GridHelper | null = null;
    let resizeObserver: ResizeObserver | null = null;

    setLoading(true);
    setError(null);
    setSummary("");

    async function renderFile() {
      try {
        const gcode = await file.text();
        const toolpath = parseToolpath(gcode);
        if (cancelled) return;

        const canvas = canvasRef.current;
        if (!canvas) return;

        const scene = new THREE.Scene();
        scene.background = new THREE.Color(0x0f172a);
        geometry = new THREE.BufferGeometry();
        geometry.setAttribute("position", new THREE.BufferAttribute(toolpath.positions, 3));
        geometry.setAttribute("color", new THREE.BufferAttribute(toolpath.colors, 3));
        geometry.computeBoundingBox();

        const bounds = geometry.boundingBox;
        if (!bounds) throw new Error("Não foi possível calcular os limites do caminho G-code.");
        const center = bounds.getCenter(new THREE.Vector3());
        const size = bounds.getSize(new THREE.Vector3());
        const extent = Math.max(size.x, size.y, size.z, 1);
        material = new THREE.LineBasicMaterial({ vertexColors: true });
        const path = new THREE.LineSegments(geometry, material);
        scene.add(path);

        grid = new THREE.GridHelper(extent * 1.5, 15, 0x64748b, 0x334155);
        grid.position.set(center.x, bounds.min.y, center.z);
        scene.add(grid);

        const camera = new THREE.PerspectiveCamera(45, 1, 0.1, extent * 100);
        camera.position.set(center.x + extent * 1.5, center.y + extent * 1.5, center.z + extent * 1.5);
        camera.lookAt(center);

        renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
        controls = new OrbitControls(camera, renderer.domElement);
        controls.target.copy(center);
        controls.enableDamping = true;

        const resize = () => {
          if (!renderer || !canvas.parentElement) return;
          const { width, height } = canvas.parentElement.getBoundingClientRect();
          if (width <= 0 || height <= 0) return;
          renderer.setSize(width, height, false);
          camera.aspect = width / height;
          camera.updateProjectionMatrix();
        };
        resizeObserver = new ResizeObserver(resize);
        if (canvas.parentElement) resizeObserver.observe(canvas.parentElement);
        resize();

        const animate = () => {
          if (cancelled || !renderer || !controls) return;
          controls.update();
          renderer.render(scene, camera);
          frame = window.requestAnimationFrame(animate);
        };
        animate();
        setSummary(`${toolpath.moves.toLocaleString("pt-BR")} movimentos${toolpath.truncated ? " · prévia limitada" : ""}`);
        setLoading(false);
      } catch (reason) {
        if (cancelled) return;
        setError(reason instanceof Error ? reason.message : "Não foi possível visualizar este G-code.");
        setLoading(false);
      }
    }

    void renderFile();
    return () => {
      cancelled = true;
      window.cancelAnimationFrame(frame);
      resizeObserver?.disconnect();
      controls?.dispose();
      geometry?.dispose();
      material?.dispose();
      grid?.geometry.dispose();
      if (Array.isArray(grid?.material)) grid.material.forEach((item) => item.dispose());
      else grid?.material.dispose();
      renderer?.dispose();
    };
  }, [file]);

  return (
    <section className="overflow-hidden rounded-lg border border-slate-200 bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-700 px-4 py-3 text-sm text-white">
        <span className="truncate font-medium">Prévia 3D · {fileName}</span>
        {summary && <span className="text-xs text-slate-300">{summary}</span>}
      </div>
      <div className="relative h-72 sm:h-96">
        <canvas ref={canvasRef} aria-label={`Visualizador 3D do arquivo ${fileName}`} className="h-full w-full" />
        {(loading || error) && (
          <div className="absolute inset-0 flex items-center justify-center bg-slate-900/90 px-5 text-center text-sm text-white">
            {loading ? "Preparando visualização 3D…" : error}
          </div>
        )}
      </div>
      <p className="border-t border-slate-700 px-4 py-2 text-xs text-slate-300">
        Arraste para girar · role para aproximar · arraste com o botão direito para mover. As cores indicam a altura do percurso.
      </p>
    </section>
  );
}
