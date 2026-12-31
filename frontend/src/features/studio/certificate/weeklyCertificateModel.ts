// Original PDF aspect ratio; A4-width export without stretching the design.
export const weeklyCertificatePageMm: [number, number] = [297, 297 * 794 / 1123];

/** Remove the scheduling prefix only; retain the canonical authored week title. */
export function weeklyCertificateTitle(value: string): string {
  const canonical = value.match(/^.+ · Week (\d+) — (.+)$/s);
  if (!canonical) return value;
  return /^\s*week\s+\d+\b/i.test(canonical[2]) ? canonical[2] : `Week ${canonical[1]} — ${canonical[2]}`;
}
