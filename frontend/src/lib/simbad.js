/** "Red Supergiant (s*r)", or the code alone when it has no description. */
export function simbadTypeLabel(code, description) {
  return description ? `${description} (${code})` : code;
}
