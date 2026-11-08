/**
 * Critically damped spring (no overshoot), the default motion in Apple's fluid-interface guidance.
 * `response` is roughly how long it takes to get there, in seconds.
 */
export interface Spring {
  value: number;
  velocity: number;
}

export function springStep(s: Spring, target: number, dt: number, response = 0.35): Spring {
  const omega = (2 * Math.PI) / response;
  const step = Math.min(dt, 1 / 30); // stay stable when a frame is late
  const accel = omega * omega * (target - s.value) - 2 * omega * s.velocity;
  const velocity = s.velocity + accel * step;
  return { value: s.value + velocity * step, velocity };
}

export const settled = (s: Spring, target: number, eps = 1e-4) =>
  Math.abs(s.value - target) < eps && Math.abs(s.velocity) < eps;
