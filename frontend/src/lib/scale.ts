/** Clean axis ticks from 0 to at least `max`. Steps are 1, 2 or 5 times a power of ten. */
export function niceTicks(max: number, integers: boolean): number[] {
  if (max <= 0) return [0];
  const rough = max / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const factor = [1, 2, 5, 10].find((f) => f * power >= rough * (1 - 1e-9)) ?? 10;
  const step = integers ? Math.max(1, factor * power) : factor * power;
  const count = Math.ceil(max / step - 1e-9);
  return Array.from({ length: count + 1 }, (_, i) => Number((i * step).toPrecision(12)));
}
