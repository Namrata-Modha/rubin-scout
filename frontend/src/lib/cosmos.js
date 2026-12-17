/**
 * Translates astronomy jargon into language that curious humans can enjoy.
 * This is what makes Rubin Scout different from ALeRCE.
 */

export const CLASS_INFO = {
  SNIa: {
    name: "Type Ia Supernova",
    emoji: "💥",
    tooltip: "White dwarf exploding — used to measure cosmic distances",
    short: "Exploding white dwarf",
    description:
      "A white dwarf star stole too much matter from a companion and detonated in a thermonuclear explosion. These all explode with nearly the same brightness, which is how we measure the expansion of the universe.",
    color: "#ff6b6b",
    danger: "The explosion would sterilize everything within 50 light-years.",
  },
  SNII: {
    name: "Type II Supernova",
    emoji: "🌟",
    tooltip: "Massive star collapsing in under a second",
    short: "Massive star collapse",
    description:
      "A massive star (8+ times our Sun) ran out of fuel and its core collapsed in under a second. The outer layers rebounded in an explosion visible across the universe. This is how heavy elements like gold and iron are forged.",
    color: "#ffa94d",
    danger: "The star lived fast and died young — typically under 20 million years old.",
  },
  SNIbc: {
    name: "Type Ib/c Supernova",
    emoji: "⚡",
    short: "Stripped star explosion",
    description:
      "A massive star that had its outer hydrogen layers stripped away (by a companion star or stellar winds) before it exploded. The explosion reveals the star's bare helium or carbon core.",
    color: "#ff8787",
  },
  SLSN: {
    name: "Superluminous Supernova",
    emoji: "✨",
    short: "Ultra-bright explosion",
    description:
      "An extraordinarily powerful explosion, 10 to 100 times brighter than a normal supernova. These are among the most energetic events in the universe and are still not fully understood.",
    color: "#e599f7",
    danger: "So bright it can outshine its entire host galaxy for weeks.",
  },
  TDE: {
    name: "Tidal Disruption Event",
    emoji: "🕳️",
    tooltip: "A star being torn apart and consumed",
    short: "Star shredded by black hole",
    description:
      "A star wandered too close to a supermassive black hole and was torn apart by tidal forces. The stellar debris forms a glowing accretion disk as it spirals into the black hole, producing a bright flare.",
    color: "#66d9e8",
    danger: "The star gets stretched into a stream of gas millions of kilometers long.",
  },
  AGN: {
    name: "Active Galactic Nucleus",
    emoji: "🌀",
    tooltip: "Galaxy core with an active feeding black hole",
    short: "Feeding supermassive black hole",
    description:
      "A supermassive black hole at the center of a galaxy, actively swallowing surrounding gas and dust. The material heats up to millions of degrees as it spirals in, creating a beacon of light visible across billions of light-years.",
    color: "#74c0fc",
  },
  Blazar: {
    name: "Blazar",
    emoji: "🔦",
    tooltip: "Jet of energy pointed directly at Earth",
    short: "Black hole jet aimed at Earth",
    description:
      "An active galactic nucleus with a relativistic jet of particles pointed directly at us. We're staring down the barrel of a beam of matter moving at near the speed of light.",
    color: "#748ffc",
  },
  QSO: {
    name: "Quasar",
    emoji: "💎",
    short: "Ancient cosmic lighthouse",
    description:
      "An extremely luminous active galactic nucleus, often billions of light-years away. Some quasars outshine their entire galaxy by a factor of 100. The light we see left when the universe was young.",
    color: "#91a7ff",
  },
  KN: {
    name: "Kilonova",
    emoji: "🔔",
    tooltip: "Two neutron stars colliding — where gold is made",
    short: "Neutron star collision",
    description:
      "Two neutron stars spiraled together and merged in a cataclysmic collision. This is the primary source of heavy elements like gold and platinum, and produces both gravitational waves and electromagnetic radiation.",
    color: "#ffd43b",
    danger: "A single kilonova produces several Earth-masses worth of gold.",
  },
  "CV/Nova": {
    name: "Nova",
    emoji: "🔥",
    tooltip: "White dwarf stealing gas from a companion star",
    short: "Recurring stellar eruption",
    description:
      "A white dwarf star in a binary system that periodically erupts when hydrogen from its companion accumulates on its surface and ignites in a thermonuclear flash. Unlike a supernova, the star survives.",
    color: "#69db7c",
  },
  FRB: {
    name: "Fast Radio Burst",
    emoji: "📡",
    tooltip: "Millisecond cosmic flash, origin still unknown",
    short: "Millisecond cosmic radio flash",
    description:
      "An extremely brief but intensely bright burst of radio waves from across the cosmos, lasting only milliseconds. Most are one-off events with unknown origins; a few repeat. Detected by CHIME at DRAO Penticton, Canada.",
    color: "#e599f7",
  },
  // Fink/ZTF broker classification labels (exact strings returned by the API)
  "SN candidate": {
    name: "SN Candidate",
    emoji: "💥",
    short: "Supernova candidate (Fink/ZTF)",
    description:
      "A transient flagged by the Fink broker's SuperNNova classifier as a likely supernova based on ZTF light curve evolution. Awaiting spectroscopic confirmation.",
    color: "#ff6b6b",
  },
  "Kilonova candidate": {
    name: "Kilonova Candidate",
    emoji: "🔔",
    short: "Neutron star merger candidate",
    description:
      "A transient identified by the Fink random-forest classifier as a potential kilonova — the optical afterglow of two neutron stars merging. Associated with gravitational wave sources.",
    color: "#ffd43b",
  },
  "Early SN Ia candidate": {
    name: "Early SN Ia",
    emoji: "💥",
    short: "Early-phase Type Ia candidate",
    description:
      "A Type Ia supernova candidate caught within days of explosion. Early observations constrain the progenitor system and explosion physics before the light curve peaks.",
    color: "#ff8787",
  },
  "SLSN candidate": {
    name: "SLSN Candidate",
    emoji: "✨",
    short: "Superluminous SN candidate",
    description:
      "A candidate superluminous supernova — 10–100× brighter than a normal supernova. Flagged by Fink based on ZTF photometry and slow-evolving light curves.",
    color: "#e599f7",
  },
  // Fink/LSST (Rubin) tag names — LSST has no single classification field
  // like ZTF's v:classification; discovery instead happens via named tags
  // (see backend/app/ingestion/lsst_service.py's module docstring for the
  // full nine-tag breakdown). These keys are the raw tag strings stored
  // straight into alerts_live.classification for LSST rows.
  "most_likely_sn": {
    name: "Likely Supernova",
    emoji: "💥",
    short: "Supernova candidate (Fink/LSST)",
    description:
      "A Rubin/LSST alert that Fink's SuperNNova and CATS classifiers rate as likely to be a supernova.",
    color: "#ff6b6b",
  },
  "sn_near_galaxy_candidate": {
    name: "Supernova Near Galaxy",
    emoji: "🌌",
    short: "SN candidate matching a galaxy in catalogs (Fink/LSST)",
    description:
      "A Rubin/LSST alert whose position matches a galaxy in astronomical catalogs, with properties consistent with a supernova. Selected by Fink's LSST tag system.",
    color: "#ff8787",
  },
  "in_tns": {
    name: "Known TNS Counterpart",
    emoji: "🏷️",
    short: "Already listed in TNS when the alert was sent (Fink/LSST)",
    description:
      "The IAU Transient Name Server (TNS) already listed a counterpart for this alert, either as an unclassified transient (an AT) or a confirmed one, at the time Rubin sent the alert.",
    color: "#63e6be",
  },
  "extragalactic_new_candidate": {
    name: "New Extragalactic Candidate",
    emoji: "🌠",
    short: "New, potentially extragalactic transient (Fink/LSST)",
    description:
      "A Rubin/LSST alert for a transient that first appeared less than 5 days before the alert, is brighter than magnitude 24, and is potentially extragalactic, with a fading or rising rate that passes Fink's cuts.",
    color: "#4dabf7",
  },
  "extragalactic_lt20mag_candidate": {
    name: "Bright Extragalactic Candidate",
    emoji: "🔆",
    short: "Bright (mag < 20), rising extragalactic candidate (Fink/LSST)",
    description:
      "A Rubin/LSST alert that is rising, brighter than magnitude 20, and an extragalactic candidate. Selected by Fink's LSST tag system.",
    color: "#ffc078",
  },
  "Unknown": {
    name: "Unknown",
    emoji: "🔭",
    short: "Unclassified transient",
    description: "Fink could not assign this alert to any known class. Multi-band follow-up observations are needed.",
    color: "#adb5bd",
  },
  "Ambiguous": {
    name: "Ambiguous", 
    emoji: "❓",
    short: "Unclear classification",
    description: "Multiple Fink classifiers disagree on the nature of this transient. Additional observations needed to resolve the classification.",
    color: "#868e96",
  },
  "Microlensing candidate": {
    name: "Microlensing Candidate",
    emoji: "🔍",
    short: "Gravitational microlensing event",
    description: "A background star temporarily brightened by the gravitational lens effect of a foreground object passing in front of it.",
    color: "#74c0fc",
  },
};

export function getClassInfo(classification) {
  return (
    CLASS_INFO[classification] || {
      name: classification || "New Transient",
      emoji: "🔭",
      short: "Awaiting classification",
      description: "This transient was recently discovered and reported to the IAU Transient Name Server. It hasn't been spectroscopically classified yet, which means we don't know what type of event it is. Follow-up observations are needed.",
      color: "#adb5bd",
    }
  );
}

/**
 * Format a date into a human-friendly relative string.
 */
export function formatTimeSince(isoString) {
  if (!isoString) return "unknown";
  const date = new Date(isoString);
  const now = new Date();
  const diffMs = now - date;
  // A time in the future (clock skew) is not a negative age.
  if (diffMs < 0) return "just now";
  const mins = Math.floor(diffMs / 60000);
  const hours = Math.floor(mins / 60);
  const days = Math.floor(hours / 24);
  const months = Math.floor(days / 30);
  const years = Math.floor(days / 365);

  const ago = (n, unit) => `${n} ${unit}${n === 1 ? "" : "s"} ago`;

  if (mins < 60) return ago(mins, "minute");
  if (hours < 24) return ago(hours, "hour");
  if (days < 30) return ago(days, "day");
  if (months < 12) return ago(months, "month");
  return ago(years, "year");
}

/**
 * An absolute time in UTC, always labelled, e.g. "Dec 17, 07:39 UTC". The year
 * is added only when it is not the current UTC year.
 */
export function formatUtcTimestamp(isoString) {
  const date = new Date(isoString);
  if (!isoString || Number.isNaN(date.getTime())) return "unknown time";
  const sameYear = date.getUTCFullYear() === new Date().getUTCFullYear();
  const text = date.toLocaleString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  return `${text} UTC`;
}

/**
 * Relative age with correct singular/plural ("1 hour ago"). A time in the
 * future (clock skew) reads as "just now". formatTimeSince is left as it is
 * because other pages show its output.
 */
export function formatAge(isoString) {
  const date = new Date(isoString);
  if (!isoString || Number.isNaN(date.getTime())) return "unknown";
  const mins = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
  if (mins < 1) return "just now";
  const unit = (n, word) => `${n} ${word}${n === 1 ? "" : "s"} ago`;
  if (mins < 60) return unit(mins, "minute");
  const hours = Math.floor(mins / 60);
  if (hours < 24) return unit(hours, "hour");
  return unit(Math.floor(hours / 24), "day");
}

export function formatFirstSeen(isoString) {
  if (!isoString) return "";
  const date = new Date(isoString);
  return date.toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
  });
}

/**
 * Format an ISO timestamp as "HH:MM UTC".
 * Returns "—" for falsy input.
 */
export function formatUTC(isoStr) {
  if (!isoStr) return "—";
  try {
    return new Date(isoStr).toUTCString().slice(17, 22) + " UTC";
  } catch {
    return isoStr;
  }
}

/**
 * Format an ISO timestamp as a short calendar date, e.g. "May 19, 2026".
 * Returns "—" for falsy input.
 */
export function formatDate(isoStr) {
  if (!isoStr) return "—";
  try {
    return new Date(isoStr).toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  } catch {
    return isoStr;
  }
}

/**
 * Generate a one-line human summary for an alert.
 *
 * The constellation is the server's (`alert.constellation`, worked out from RA/Dec
 * with the official IAU boundaries). When it is null or missing the sentence just
 * leaves the place out.
 */
export function getAlertSummary(alert) {
  const info = getClassInfo(alert.classification);
  const where = alert.constellation ? ` in ${alert.constellation}` : "";
  const firstSeen = formatFirstSeen(alert.first_detection);
  const source = alert.broker_source === "tns" ? "Reported to IAU" : "Detected";

  if (!alert.classification) {
    return `${info.emoji} New transient discovered${where}${firstSeen ? ` on ${firstSeen}` : ""}. Awaiting spectroscopic classification.`;
  }
  if (alert.classification?.startsWith("SN")) {
    return `${info.emoji} ${info.short} spotted${where}${firstSeen ? `, first detected ${firstSeen}` : ""}. ${source} with ${alert.n_detections} observation${alert.n_detections !== 1 ? "s" : ""}.`;
  }
  if (alert.classification === "TDE") {
    return `${info.emoji} A star being torn apart by a black hole${where}. ${source} with ${alert.n_detections} observation${alert.n_detections !== 1 ? "s" : ""}.`;
  }
  if (alert.classification === "AGN" || alert.classification === "Blazar") {
    return `${info.emoji} A supermassive black hole actively feeding${where}. Monitored ${alert.n_detections} times since ${firstSeen || "discovery"}.`;
  }
  return `${info.emoji} ${info.short} detected${where}. ${alert.n_detections} observation${alert.n_detections !== 1 ? "s" : ""}.`;
}
