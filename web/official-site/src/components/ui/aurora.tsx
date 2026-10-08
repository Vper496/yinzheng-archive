// components/ui/aurora.tsx —— WebGL2 极光/荧光团背景（铺满容器的单三角形 fragment shader）
// 原生 WebGL2 实现（不引 three/ogl）：2D simplex 噪声曲线 + exp 指数化 + 横向三色标渐变
// premultiplied alpha 透明叠加；pointer-events none；卸载时 cancel rAF + loseContext。
"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

interface AuroraProps {
  /** 起伏幅度，默认 1.0 */
  amplitude?: number;
  /** 边缘柔和度（smoothstep 宽度），默认 0.5 */
  blend?: number;
  /** 流动速度，uTime = elapsed * speed，默认 1.0 */
  speed?: number;
  /** 三个横向色标，默认紫-绿-紫 */
  colorStops?: string[];
  /** 仅暗色模式渲染（亮色主题和后台标签页暂停 rAF），默认 true */
  darkOnly?: boolean;
  className?: string;
}

const VERT_SRC = `#version 300 es
layout(location = 0) in vec2 aPos;
out vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}`;

const FRAG_SRC = `#version 300 es
precision highp float;
in vec2 vUv;
uniform float uTime;
uniform float uAmplitude;
uniform float uBlend;
uniform vec3 uColorA;
uniform vec3 uColorB;
uniform vec3 uColorC;
out vec4 fragColor;

// ---- 2D Simplex noise（Ashima 经典实现）----
vec3 permute(vec3 x) { return mod(((x * 34.0) + 1.0) * x, 289.0); }
float snoise(vec2 v) {
  const vec4 C = vec4(0.211324865405187, 0.366025403784439, -0.577350269189626, 0.024390243902439);
  vec2 i  = floor(v + dot(v, C.yy));
  vec2 x0 = v - i + dot(i, C.xx);
  vec2 i1 = (x0.x > x0.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
  vec4 x12 = x0.xyxy + C.xxzz;
  x12.xy -= i1;
  i = mod(i, 289.0);
  vec3 p = permute(permute(i.y + vec3(0.0, i1.y, 1.0)) + i.x + vec3(0.0, i1.x, 1.0));
  vec3 m = max(0.5 - vec3(dot(x0, x0), dot(x12.xy, x12.xy), dot(x12.zw, x12.zw)), 0.0);
  m = m * m; m = m * m;
  vec3 x = 2.0 * fract(p * C.www) - 1.0;
  vec3 h = abs(x) - 0.5;
  vec3 ox = floor(x + 0.5);
  vec3 a0 = x - ox;
  m *= 1.79284291400159 - 0.85373472095314 * (a0 * a0 + h * h);
  vec3 g;
  g.x = a0.x * x0.x + h.x * x0.y;
  g.yz = a0.yz * x12.xz + h.yz * x12.yw;
  return 130.0 * dot(m, g);
}

// 三色标横向插值
vec3 gradient(float t) {
  return t < 0.5 ? mix(uColorA, uColorB, t * 2.0) : mix(uColorB, uColorC, t * 2.0 - 1.0);
}

void main() {
  vec2 uv = vUv;
  // 噪声曲线（与 ReactBits 原版对齐：x 密度 2.0）
  float height = snoise(vec2(uv.x * 2.0 + uTime * 0.1, uTime * 0.25)) * 0.5 * uAmplitude;
  // exp 指数化：光亮集中上部、向下快速衰减（上亮下散）
  height = exp(height);
  height = (uv.y * 2.0 - height + 0.2);
  float intensity = 0.6 * height;

  // 柔和发光边界（原版 midPoint = 0.20）
  float midPoint = 0.20;
  float auroraAlpha = smoothstep(midPoint - uBlend * 0.5, midPoint + uBlend * 0.5, intensity);

  // 颜色亮度随强度走：顶部更亮、边缘自然变暗（原版 intensity * ramp）
  vec3 auroraColor = intensity * gradient(clamp(uv.x, 0.0, 1.0));
  // premultiplied alpha 输出
  fragColor = vec4(auroraColor * auroraAlpha, auroraAlpha);
}`;

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
  const n = parseInt(full, 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

export function Aurora({
  amplitude = 1.0,
  blend = 0.5,
  speed = 1.0,
  colorStops = ["#5227FF", "#7cff67", "#5227FF"],
  darkOnly = true,
  className,
}: AuroraProps) {
  const canvasRef = React.useRef<HTMLCanvasElement>(null);

  React.useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const gl = canvas.getContext("webgl2", {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      powerPreference: "low-power",
    });
    if (!gl) return;   // WebGL2 不可用：静默降级为无背景

    const compile = (type: number, src: string) => {
      const sh = gl.createShader(type)!;
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        console.error("[aurora]", gl.getShaderInfoLog(sh));
        return null;
      }
      return sh;
    };
    const vs = compile(gl.VERTEX_SHADER, VERT_SRC);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG_SRC);
    if (!vs || !fs) return;

    const prog = gl.createProgram()!;
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      console.error("[aurora]", gl.getProgramInfoLog(prog));
      return;
    }
    gl.useProgram(prog);

    // 铺满视口的单三角形（-1,-1 → 3,-1 → -1,3）
    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    const u = {
      time: gl.getUniformLocation(prog, "uTime"),
      amp: gl.getUniformLocation(prog, "uAmplitude"),
      blend: gl.getUniformLocation(prog, "uBlend"),
      a: gl.getUniformLocation(prog, "uColorA"),
      b: gl.getUniformLocation(prog, "uColorB"),
      c: gl.getUniformLocation(prog, "uColorC"),
    };
    const [ra, ga, ba] = hexToRgb(colorStops[0] ?? "#5227FF");
    const [rb, gb, bb] = hexToRgb(colorStops[1] ?? "#7cff67");
    const [rc, gc, bc] = hexToRgb(colorStops[2] ?? "#5227FF");
    gl.uniform3f(u.a, ra, ga, ba);
    gl.uniform3f(u.b, rb, gb, bb);
    gl.uniform3f(u.c, rc, gc, bc);
    gl.uniform1f(u.amp, amplitude);
    gl.uniform1f(u.blend, blend);

    const root = document.documentElement;
    const isDark = () => !darkOnly || root.classList.contains("dark");
    const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
    const t0 = performance.now();
    let raf = 0;

    const draw = (time: number) => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, (canvas.clientWidth * dpr) | 0);
      const h = Math.max(1, (canvas.clientHeight * dpr) | 0);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      gl.viewport(0, 0, w, h);
      if (!isDark()) return;
      gl.uniform1f(u.time, time);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    const loop = () => {
      raf = 0;
      if (motionPreference.matches || document.visibilityState !== "visible" || !isDark()) return;
      draw(((performance.now() - t0) / 1000) * speed);
      raf = requestAnimationFrame(loop);
    };

    const stop = () => {
      if (!raf) return;
      cancelAnimationFrame(raf);
      raf = 0;
    };

    const sync = () => {
      stop();
      if (!isDark()) return;
      // Aurora sits below the route curtain, so keep it ready while the page is covered.
      if (motionPreference.matches) {
        draw(20.0);
        return;
      }
      if (document.visibilityState === "visible") raf = requestAnimationFrame(loop);
    };

    const resizeObserver = new ResizeObserver(() => {
      if (motionPreference.matches && isDark()) draw(20.0);
    });
    const themeObserver = new MutationObserver(sync);
    resizeObserver.observe(canvas);
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    motionPreference.addEventListener("change", sync);
    document.addEventListener("visibilitychange", sync);
    sync();

    return () => {
      stop();
      resizeObserver.disconnect();
      themeObserver.disconnect();
      motionPreference.removeEventListener("change", sync);
      document.removeEventListener("visibilitychange", sync);
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    };
  }, [amplitude, blend, speed, colorStops.join(), darkOnly]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden
      className={cn("aurora-canvas pointer-events-none absolute inset-0 h-full w-full", darkOnly && "aurora-dark-only", className)}
    />
  );
}
