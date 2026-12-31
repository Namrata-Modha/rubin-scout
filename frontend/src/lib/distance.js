const MILLION_LIGHT_YEARS_PER_MPC = 3.26156;

// "130 million light-years" or "9.1 billion light-years", to two significant figures
function lightYears(mpc) {
  // Rounded before the unit is chosen, so 999.7 million reads "1.0 billion"
  const millions = Number((mpc * MILLION_LIGHT_YEARS_PER_MPC).toPrecision(2));
  const [value, unit] = millions < 1000 ? [millions, "million"] : [millions / 1000, "billion"];
  return `${value < 100 ? value.toPrecision(2) : value} ${unit} light-years`;
}

/**
 * A luminosity distance given in megaparsecs, in light-years, with its error if
 * there is one. Null when there is no distance. It is not how long the light
 * travelled: at these distances the two differ.
 */
export function formatLuminosityDistance(mpc, errMpc) {
  if (!mpc) return null;
  const error = errMpc ? ` (±${lightYears(errMpc)})` : "";
  return `about ${lightYears(mpc)}${error}`;
}
